#!/usr/bin/env bash
# =============================================================================
# Idempotent Host Bootstrap (Debian / Ubuntu Server)
# =============================================================================
# Installs and configures host-level prerequisites:
#   - Base CLI packages (curl, ca-certificates, gnupg, sqlite3, restic, jq)
#   - Docker Engine + Docker Compose v2 plugin
#   - Tailscale (host-native for SSH & Vaultwarden HTTPS via Tailscale Serve)
#   - Port 53 fix (disables systemd-resolved stub listener for Pi-hole)
#   - Samba NAS shares (optional via ENABLE_SAMBA=true)
#   - Laptop lid-close ignore (auto-detected via battery or LAPTOP_MODE=true)
#   - Linux kernel RuntimeWatchdogSec=60s
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

load_env
require_root

if ! command_exists apt-get && [[ "${DRY_RUN}" != "true" ]]; then
  log_warn "Non-Debian/Ubuntu host detected (no apt-get). Skipping OS package installation."
  log_warn "Ensure Docker + Compose plugin, Tailscale, restic, and sqlite3 are installed manually, or use --docker-only."
  exit 0
fi

install_base_packages() {
  log_info "Ensuring base packages (curl, ca-certificates, gnupg, sqlite3, restic, jq)..."
  run_cmd env DEBIAN_FRONTEND=noninteractive apt-get update -qq
  run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    curl ca-certificates gnupg lsb-release sqlite3 restic jq
}

install_docker() {
  if command_exists docker && docker compose version >/dev/null 2>&1; then
    log_ok "Docker Engine and Compose plugin already installed."
  else
    log_info "Installing Docker Engine + Compose plugin from official Docker repository..."
    run_cmd install -m 0755 -d /etc/apt/keyrings
    if [[ "${DRY_RUN}" == "true" ]]; then
      log_info "[DRY-RUN] Would add Docker APT key and repository, then install docker-ce & docker-compose-plugin."
    else
      # shellcheck disable=SC1091
      source /etc/os-release
      local distro_id="${ID}"
      local codename="${VERSION_CODENAME}"
      curl -fsSL "https://download.docker.com/linux/${distro_id}/gpg" | gpg --dearmor --yes -o /etc/apt/keyrings/docker.gpg
      chmod a+r /etc/apt/keyrings/docker.gpg
      printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/%s %s stable\n' \
        "$(dpkg --print-architecture)" "${distro_id}" "${codename}" \
        > /etc/apt/sources.list.d/docker.list
      DEBIAN_FRONTEND=noninteractive apt-get update -qq
      DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
        docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
    fi
  fi

  if command_exists systemctl; then
    run_cmd systemctl enable --now docker
  fi

  if id "${SERVER_USER}" >/dev/null 2>&1; then
    run_cmd usermod -aG docker "${SERVER_USER}" || true
  fi
}

install_tailscale() {
  if command_exists tailscale; then
    log_ok "Tailscale already installed."
  else
    log_info "Installing Tailscale (host-native)..."
    if [[ "${DRY_RUN}" == "true" ]]; then
      log_info "[DRY-RUN] Would run https://tailscale.com/install.sh"
    else
      curl -fsSL https://tailscale.com/install.sh | sh
    fi
  fi

  if command_exists systemctl; then
    run_cmd systemctl enable --now tailscaled
  fi
}

fix_port_53() {
  if [[ "${FIX_PORT_53:-true}" != "true" ]]; then
    log_info "Skipping port 53 stub-listener fix (FIX_PORT_53=false)."
    return 0
  fi

  if ! command_exists systemctl || ! systemctl is-active --quiet systemd-resolved 2>/dev/null; then
    log_ok "systemd-resolved not active; port 53 is clear."
    return 0
  fi

  local dropin_dir="/etc/systemd/resolved.conf.d"
  local dropin_file="${dropin_dir}/99-homelab-no-stub.conf"
  if [[ -f "${dropin_file}" ]] && grep -q "DNSStubListener=no" "${dropin_file}"; then
    log_ok "systemd-resolved stub listener already disabled."
    return 0
  fi

  log_info "Disabling systemd-resolved port 53 stub listener so Pi-hole can bind port 53..."
  run_cmd mkdir -p "${dropin_dir}"
  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] Would write ${dropin_file} and configure /etc/resolv.conf fallback DNS."
  else
    cat <<'EOF' > "${dropin_file}"
[Resolve]
DNS=1.1.1.1 9.9.9.9
DNSStubListener=no
EOF
    if [[ -L /etc/resolv.conf ]] && [[ "$(readlink -f /etc/resolv.conf)" == *stub-resolv.conf ]]; then
      ln -sf /run/systemd/resolve/resolv.conf /etc/resolv.conf
    fi
    systemctl restart systemd-resolved
  fi
  log_ok "Port 53 freed for Pi-hole."
}

configure_samba() {
  if [[ "${ENABLE_SAMBA:-true}" != "true" ]]; then
    log_info "Skipping Samba NAS setup (ENABLE_SAMBA=false)."
    return 0
  fi

  if ! command_exists smbd; then
    log_info "Installing Samba NAS server..."
    run_cmd env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq samba
  fi

  local template="${REPO_DIR}/configs/samba/smb.conf.template"
  local target="/etc/samba/homelab-shares.conf"
  local main_conf="/etc/samba/smb.conf"

  log_info "Configuring Samba NAS shares at ${target}..."
  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] Would render ${template} -> ${target} and include in ${main_conf}."
  else
    sed \
      -e "s|__DATA_ROOT__|${DATA_ROOT}|g" \
      -e "s|__SERVER_USER__|${SERVER_USER}|g" \
      "${template}" > "${target}"

    if ! grep -q "include = ${target}" "${main_conf}"; then
      printf '\n# Homelab managed NAS shares\ninclude = %s\n' "${target}" >> "${main_conf}"
    fi

    systemctl enable --now smbd
    systemctl reload smbd || systemctl restart smbd
    log_ok "Samba configured. Set your SMB password once with: sudo smbpasswd -a ${SERVER_USER}"
  fi
}

configure_laptop_mode() {
  local mode="${LAPTOP_MODE:-auto}"
  local is_laptop="false"

  if [[ "${mode}" == "true" ]]; then
    is_laptop="true"
  elif [[ "${mode}" == "auto" ]]; then
    if compgen -G "/sys/class/power_supply/BAT*" >/dev/null 2>&1; then
      is_laptop="true"
    fi
  fi

  if [[ "${is_laptop}" != "true" ]]; then
    return 0
  fi

  local dropin_dir="/etc/systemd/logind.conf.d"
  local dropin_file="${dropin_dir}/99-homelab-lid.conf"
  if [[ -f "${dropin_file}" ]]; then
    log_ok "Laptop lid-close ignore already configured."
    return 0
  fi

  log_info "Laptop detected (or LAPTOP_MODE=true): disabling suspend on lid close..."
  run_cmd mkdir -p "${dropin_dir}"
  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] Would write ${dropin_file} and reload systemd-logind."
  else
    cat <<'EOF' > "${dropin_file}"
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
EOF
    systemctl reload systemd-logind || true
  fi
  log_ok "Laptop lid-close ignore configured."
}

configure_kernel_watchdog() {
  if ! command_exists systemctl; then
    return 0
  fi

  local dropin_dir="/etc/systemd/system.conf.d"
  local dropin_file="${dropin_dir}/99-homelab-watchdog.conf"
  if [[ -f "${dropin_file}" ]]; then
    log_ok "Systemd kernel watchdog already configured."
    return 0
  fi

  log_info "Enabling systemd RuntimeWatchdogSec=60s..."
  run_cmd mkdir -p "${dropin_dir}"
  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] Would write ${dropin_file}."
  else
    cat <<'EOF' > "${dropin_file}"
[Manager]
RuntimeWatchdogSec=60s
ShutdownWatchdogSec=5min
EOF
    systemctl daemon-reexec || true
  fi
}

install_base_packages
install_docker
install_tailscale
fix_port_53
configure_samba
configure_laptop_mode
configure_kernel_watchdog

log_ok "Host bootstrap complete."
