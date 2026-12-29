#!/usr/bin/env bash
# =============================================================================
# Homelab One-Command Control CLI
# =============================================================================
# Run `sudo ./homelab.sh up` on a fresh Debian/Ubuntu machine to bootstrap the
# host, generate secrets, provision storage, start all stacks, configure
# Tailscale HTTPS for Vaultwarden, and enable self-healing & daily backups.
#
# Use `--docker-only` to run only the Docker stacks on any Docker host
# (e.g., testing on a laptop or non-Debian Linux).
# Use `--dry-run` to preview every step without making changes.
# =============================================================================
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export REPO_DIR
# shellcheck source=./scripts/lib/common.sh
source "${REPO_DIR}/scripts/lib/common.sh"

DOCKER_ONLY="false"
STACK_ORDER=("core" "apps" "ops")
SHARED_NETWORK="homelab_net"

usage() {
  cat <<'EOF'
Homelab Control CLI

Usage:
  ./homelab.sh [options] <command> [args]

Options:
  --dry-run        Preview actions without modifying the system
  --docker-only    Skip host OS bootstrap, Samba, Tailscale, and systemd setup
  -h, --help       Show this help message

Commands:
  up [stack]       Full 1-command setup & start (or bring up one stack: core|apps|ops)
  down [stack]     Stop and remove containers cleanly (preserves all volumes/data)
  restart [stack]  Restart all stacks or one specific stack (core|apps|ops)
  disable <app..>  Stop one or more apps and pause watchdog auto-restart for them
  enable <app..>   Start one or more apps and resume watchdog monitoring for them
  pull             Pull latest container images and recreate changed containers
  status           Show running containers, health, disabled apps, and URLs
  doctor           Run preflight diagnostics (ports, Docker, .env, storage, Tailscale)
  backup           Run an immediate encrypted Restic + Vaultwarden SQLite backup
  watchdog         Run one crash-recovery watchdog pass right now
  logs [service]   Tail logs for a container (or 'watchdog' for watchdog logs)
  test             Run the full automated validation & unit test suite
EOF
}

compose_for_stack() {
  local stack="$1"
  shift
  local file="${REPO_DIR}/stacks/${stack}/compose.yaml"
  if [[ ! -f "${file}" ]]; then
    log_error "Unknown stack '${stack}' (expected: core, apps, or ops)."
    exit 1
  fi
  run_cmd docker compose --env-file "${ENV_FILE}" -f "${file}" "$@"
}

ensure_network() {
  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] Would ensure Docker network '${SHARED_NETWORK}' exists."
    return 0
  fi
  if ! docker network inspect "${SHARED_NETWORK}" >/dev/null 2>&1; then
    log_info "Creating shared Docker network '${SHARED_NETWORK}'..."
    docker network create "${SHARED_NETWORK}" >/dev/null
  fi
}

print_summary() {
  load_env
  printf '\n'
  log_ok "Homelab is up!"
  printf '==================================================================\n'
  printf '  MAGI-OS (Command)    : http://dash.%s (or http://magi.%s)\n' "${LOCAL_DOMAIN}" "${LOCAL_DOMAIN}"
  printf '  Homepage (Classic)   : http://homepage.%s\n' "${LOCAL_DOMAIN}"
  printf '  Navidrome (Music)    : http://music.%s\n' "${LOCAL_DOMAIN}"
  printf '  CrateDrop (Fetcher)  : http://crate.%s\n' "${LOCAL_DOMAIN}"
  printf '  Slskd (Soulseek)     : http://slskd.%s\n' "${LOCAL_DOMAIN}"
  printf '  Syncthing            : http://sync.%s\n' "${LOCAL_DOMAIN}"
  printf '  Beszel (Metrics)     : http://monitor.%s\n' "${LOCAL_DOMAIN}"
  printf '  Uptime Kuma          : http://kuma.%s\n' "${LOCAL_DOMAIN}"
  printf '  Dockge (Stacks UI)   : http://dockge.%s\n' "${LOCAL_DOMAIN}"
  printf '  Pi-hole Admin        : http://pihole.%s\n' "${LOCAL_DOMAIN}"
  printf '  Vaultwarden (HTTPS)  : https://<machine>.<tailnet>.ts.net\n'
  printf '  Actual Budget (HTTPS): https://<machine>.<tailnet>.ts.net:%s\n' "${ACTUAL_PORT}"
  printf '  Secrets & Config     : %s\n' "${ENV_FILE}"
  printf '==================================================================\n'
  printf 'Tip: Run `./homelab.sh doctor` to verify DNS, Tailscale, and container health.\n\n'
}

cmd_up() {
  local target_stack="${1:-}"

  # 1. Ensure .env exists with auto-detected host values & strong secrets
  bash "${REPO_DIR}/scripts/init-env.sh"
  load_env

  # 2. Host bootstrap (unless --docker-only or single-stack start)
  if [[ "${DOCKER_ONLY}" != "true" && -z "${target_stack}" ]]; then
    bash "${REPO_DIR}/scripts/bootstrap-host.sh"
  fi

  # 3. Ensure storage layout & consistent permissions
  bash "${REPO_DIR}/scripts/setup-storage.sh"

  # 4. Ensure shared Docker network and launch stacks
  ensure_network
  if [[ -n "${target_stack}" ]]; then
    log_info "Starting stack '${target_stack}'..."
    compose_for_stack "${target_stack}" up -d --build
  else
    for stack in "${STACK_ORDER[@]}"; do
      log_info "Starting stack '${stack}'..."
      compose_for_stack "${stack}" up -d --build
    done
  fi

  # 5. Host Tailscale Serve + systemd timers (unless --docker-only or single-stack)
  if [[ "${DOCKER_ONLY}" != "true" && -z "${target_stack}" ]]; then
    bash "${REPO_DIR}/scripts/setup-tailscale.sh"
    bash "${REPO_DIR}/scripts/install-systemd.sh"
  fi

  print_summary
}

cmd_down() {
  local target_stack="${1:-}"
  load_env
  if [[ -n "${target_stack}" ]]; then
    compose_for_stack "${target_stack}" down
  else
    # Stop in reverse dependency order
    for stack in ops apps core; do
      log_info "Stopping stack '${stack}'..."
      compose_for_stack "${stack}" down
    done
  fi
  log_ok "Stopped cleanly (volumes and data preserved)."
}

cmd_restart() {
  local target_stack="${1:-}"
  load_env
  if [[ -n "${target_stack}" ]]; then
    compose_for_stack "${target_stack}" restart
  else
    for stack in "${STACK_ORDER[@]}"; do
      compose_for_stack "${stack}" restart
    done
  fi
  log_ok "Restart complete."
}

cmd_pull() {
  load_env
  ensure_network
  for stack in "${STACK_ORDER[@]}"; do
    log_info "Pulling/building and recreating stack '${stack}'..."
    compose_for_stack "${stack}" pull --ignore-buildable
    compose_for_stack "${stack}" up -d --build
  done
  log_ok "All stacks updated."
}

cmd_disable() {
  if [[ $# -eq 0 ]]; then
    log_error "Specify one or more container names to disable (e.g., ./homelab.sh disable slskd cratedrop)."
    exit 1
  fi
  load_env
  local state_dir
  state_dir="$(resolve_watchdog_state_dir)"
  run_cmd mkdir -p "${state_dir}"

  local svc
  for svc in "$@"; do
    log_info "Disabling '${svc}' (watchdog will leave it stopped)..."
    run_cmd touch "${state_dir}/${svc}.disabled"
    run_cmd rm -f "${state_dir}/${svc}.retries" "${state_dir}/${svc}.alerted"
    if command_exists docker; then
      run_cmd docker stop "${svc}" >/dev/null 2>&1 || log_warn "Container '${svc}' was not running."
    fi
    log_ok "Disabled '${svc}'. Re-enable anytime with: ./homelab.sh enable ${svc}"
  done
}

cmd_enable() {
  if [[ $# -eq 0 ]]; then
    log_error "Specify one or more container names to enable (e.g., ./homelab.sh enable slskd cratedrop)."
    exit 1
  fi
  load_env
  local state_dir
  state_dir="$(resolve_watchdog_state_dir)"

  local svc
  for svc in "$@"; do
    log_info "Enabling '${svc}' and resuming watchdog monitoring..."
    run_cmd rm -f "${state_dir}/${svc}.disabled" "${state_dir}/${svc}.retries" "${state_dir}/${svc}.alerted"
    if command_exists docker; then
      run_cmd docker start "${svc}" >/dev/null 2>&1 || log_warn "Could not start '${svc}' directly; try './homelab.sh up'."
    fi
    log_ok "Enabled '${svc}'."
  done
}

cmd_status() {
  load_env
  if command_exists docker; then
    docker ps -a --filter "label=homelab.stack" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
  else
    log_warn "Docker CLI not found."
  fi
  local state_dir
  state_dir="$(resolve_watchdog_state_dir)"
  if [[ -d "${state_dir}" ]] && compgen -G "${state_dir}/*.disabled" >/dev/null 2>&1; then
    printf '\nDisabled apps (watchdog paused):\n'
    local f
    for f in "${state_dir}"/*.disabled; do
      printf '  - %s\n' "$(basename "${f}" .disabled)"
    done
  fi
  if [[ -n "${WATCHDOG_DISABLED_CONTAINERS:-}" ]]; then
    printf '\nDisabled via .env (WATCHDOG_DISABLED_CONTAINERS): %s\n' "${WATCHDOG_DISABLED_CONTAINERS}"
  fi
  print_summary
}

cmd_doctor() {
  load_env
  local issues=0

  log_info "Running homelab preflight & health diagnostics..."

  if [[ -f "${ENV_FILE}" ]]; then
    log_ok ".env file exists (${ENV_FILE})"
    if grep -q "CHANGE_ME_" "${ENV_FILE}"; then
      log_warn "Found unreplaced CHANGE_ME_ placeholder(s) in ${ENV_FILE}"
      issues=$((issues + 1))
    fi
  else
    log_warn ".env not found yet (run ./homelab.sh up or ./scripts/init-env.sh)"
    issues=$((issues + 1))
  fi

  if command_exists docker && docker compose version >/dev/null 2>&1; then
    log_ok "Docker Compose CLI available: $(docker compose version --short 2>/dev/null || printf 'ok')"
  else
    log_error "Docker Compose plugin missing."
    issues=$((issues + 1))
  fi

  if command_exists docker && docker info >/dev/null 2>&1; then
    log_ok "Docker daemon reachable."
  else
    log_warn "Docker daemon not reachable (may be stopped or permission denied)."
    issues=$((issues + 1))
  fi

  if command_exists tailscale; then
    if tailscale status >/dev/null 2>&1; then
      log_ok "Tailscale is connected."
    else
      log_warn "Tailscale installed but not logged in (run: sudo tailscale up --advertise-routes=${SERVER_IP}/32)."
    fi
  else
    log_warn "Tailscale not installed."
  fi

  for dir in "${APPDATA_ROOT}" "${DATA_ROOT}"; do
    if [[ -d "${dir}" ]]; then
      log_ok "Storage directory exists: ${dir}"
    else
      log_warn "Storage directory missing: ${dir} (created automatically by ./homelab.sh up)"
    fi
  done

  if (( issues == 0 )); then
    log_ok "Doctor check passed with 0 critical issues."
  else
    log_warn "Doctor found ${issues} item(s) to review."
  fi
}

cmd_logs() {
  local target="${1:-}"
  if [[ "${target}" == "watchdog" ]]; then
    local lf="/var/log/homelab-watchdog.log"
    [[ -f "${lf}" ]] || lf="/tmp/homelab-watchdog/watchdog.log"
    tail -n 100 -f "${lf}"
  elif [[ -n "${target}" ]]; then
    docker logs -f --tail 100 "${target}"
  else
    log_info "Specify a container name (e.g., ./homelab.sh logs pihole) or 'watchdog'."
  fi
}

cmd_test() {
  if command_exists python3; then
    python3 "${REPO_DIR}/tests/run_tests.py"
  elif command_exists python; then
    python "${REPO_DIR}/tests/run_tests.py"
  else
    log_error "Python 3 is required to run the test suite."
    exit 1
  fi
}

# --- Parse global flags ------------------------------------------------------
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      export DRY_RUN="true"
      shift
      ;;
    --docker-only)
      DOCKER_ONLY="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      break
      ;;
  esac
done

COMMAND="${1:-help}"
shift || true

case "${COMMAND}" in
  up)       cmd_up "$@" ;;
  down)     cmd_down "$@" ;;
  restart)  cmd_restart "$@" ;;
  disable)  cmd_disable "$@" ;;
  enable)   cmd_enable "$@" ;;
  pull)     cmd_pull "$@" ;;
  status)   cmd_status "$@" ;;
  doctor)   cmd_doctor "$@" ;;
  backup)   bash "${REPO_DIR}/scripts/backup.sh" "$@" ;;
  watchdog) bash "${REPO_DIR}/scripts/watchdog.sh" "$@" ;;
  logs)     cmd_logs "$@" ;;
  test)     cmd_test "$@" ;;
  help)     usage ;;
  *)
    log_error "Unknown command: ${COMMAND}"
    usage
    exit 1
    ;;
esac
