#!/usr/bin/env bash
# =============================================================================
# Install & Enable Systemd Timers (Watchdog + Automated Backups)
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

load_env
require_root

if [[ "${INSTALL_SYSTEMD:-true}" != "true" ]]; then
  log_info "Skipping systemd timer installation (INSTALL_SYSTEMD=false)."
  exit 0
fi

if ! command_exists systemctl && [[ "${DRY_RUN}" != "true" ]]; then
  log_warn "systemctl not found; skipping systemd timer installation."
  exit 0
fi

UNITS=(
  "homelab-watchdog.service"
  "homelab-watchdog.timer"
  "homelab-backup.service"
  "homelab-backup.timer"
)

log_info "Installing systemd units from ${REPO_DIR}/systemd/..."
for unit in "${UNITS[@]}"; do
  src="${REPO_DIR}/systemd/${unit}"
  dst="/etc/systemd/system/${unit}"
  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] Would install ${src} -> ${dst} (REPO_DIR=${REPO_DIR})"
  else
    sed "s|__REPO_DIR__|${REPO_DIR}|g" "${src}" > "${dst}"
    chmod 644 "${dst}"
  fi
done

run_cmd systemctl daemon-reload
run_cmd systemctl enable --now homelab-watchdog.timer
run_cmd systemctl enable --now homelab-backup.timer

log_ok "Systemd timers enabled (homelab-watchdog.timer every 5 min, homelab-backup.timer daily at 03:30)."
