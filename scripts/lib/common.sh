#!/usr/bin/env bash
# =============================================================================
# Shared Shell Helpers for Homelab Scripts
# =============================================================================
set -euo pipefail

# Resolve repository root reliably regardless of working directory
COMMON_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export REPO_DIR="${REPO_DIR:-$(cd "${COMMON_LIB_DIR}/../.." && pwd)}"
export ENV_FILE="${ENV_FILE:-${REPO_DIR}/.env}"
export DRY_RUN="${DRY_RUN:-false}"

# Logging helpers (ANSI colors only when attached to a TTY)
if [[ -t 1 ]]; then
  _C_BLUE='\033[0;34m'
  _C_GREEN='\033[0;32m'
  _C_YELLOW='\033[1;33m'
  _C_RED='\033[0;31m'
  _C_RESET='\033[0m'
else
  _C_BLUE=''
  _C_GREEN=''
  _C_YELLOW=''
  _C_RED=''
  _C_RESET=''
fi

log_info()  { printf '%b[INFO]%b  %s\n' "${_C_BLUE}"   "${_C_RESET}" "$*"; }
log_ok()    { printf '%b[OK]%b    %s\n' "${_C_GREEN}"  "${_C_RESET}" "$*"; }
log_warn()  { printf '%b[WARN]%b  %s\n' "${_C_YELLOW}" "${_C_RESET}" "$*" >&2; }
log_error() { printf '%b[ERROR]%b %s\n' "${_C_RED}"    "${_C_RESET}" "$*" >&2; }

# Execute or print a command depending on DRY_RUN
run_cmd() {
  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] $*"
    return 0
  fi
  "$@"
}

# Load .env safely if present (strips CR in case .env was edited on Windows)
load_env() {
  if [[ -f "${ENV_FILE}" ]]; then
    set -a
    # shellcheck disable=SC1090
    source <(tr -d '\r' < "${ENV_FILE}")
    set +a
  fi

  export SERVER_IP="${SERVER_IP:-192.168.1.50}"
  export LOCAL_DOMAIN="${LOCAL_DOMAIN:-home.arpa}"
  export TZ="${TZ:-UTC}"
  export PUID="${PUID:-1000}"
  export PGID="${PGID:-1000}"
  export SERVER_USER="${SERVER_USER:-server}"
  export APPDATA_ROOT="${APPDATA_ROOT:-/srv/appdata}"
  export DATA_ROOT="${DATA_ROOT:-/srv/data}"
  export STACKS_DIR="${STACKS_DIR:-${REPO_DIR}/stacks}"
  export VAULTWARDEN_PORT="${VAULTWARDEN_PORT:-8080}"
  export ACTUAL_PORT="${ACTUAL_PORT:-5006}"
  export WATCHDOG_MAX_RETRIES="${WATCHDOG_MAX_RETRIES:-3}"
  export WATCHDOG_COOLDOWN_SECONDS="${WATCHDOG_COOLDOWN_SECONDS:-1800}"
  export WATCHDOG_DISABLED_CONTAINERS="${WATCHDOG_DISABLED_CONTAINERS:-}"
  export WATCHDOG_RESPECT_MANUAL_STOP="${WATCHDOG_RESPECT_MANUAL_STOP:-true}"
  export BACKUP_KEEP_DAILY="${BACKUP_KEEP_DAILY:-7}"
  export BACKUP_KEEP_WEEKLY="${BACKUP_KEEP_WEEKLY:-4}"
  export BACKUP_KEEP_MONTHLY="${BACKUP_KEEP_MONTHLY:-6}"
  export BACKUP_INCLUDE_DATA="${BACKUP_INCLUDE_DATA:-false}"
}

# Generate a cryptographically strong random hex secret
generate_secret() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 24
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import secrets; print(secrets.token_hex(24))'
  else
    LC_ALL=C tr -dc 'a-f0-9' </dev/urandom | head -c 48
    printf '\n'
  fi
}

# Detect primary LAN IPv4 address (best-effort)
detect_lan_ip() {
  local ip=""
  if command -v ip >/dev/null 2>&1; then
    ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") {print $(i+1); exit}}')"
  fi
  if [[ -z "${ip}" ]] && command -v hostname >/dev/null 2>&1; then
    ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
  fi
  printf '%s\n' "${ip:-192.168.1.50}"
}

# Detect host IANA timezone (best-effort)
detect_tz() {
  if [[ -f /etc/timezone ]]; then
    tr -d '[:space:]' </etc/timezone
    printf '\n'
  elif command -v timedatectl >/dev/null 2>&1; then
    timedatectl show --property=Timezone --value 2>/dev/null || printf 'UTC\n'
  else
    printf 'UTC\n'
  fi
}

require_root() {
  if [[ "${DRY_RUN}" == "true" ]]; then
    return 0
  fi
  if [[ "$(id -u)" -ne 0 ]]; then
    log_error "This operation requires root privileges. Run with sudo."
    exit 1
  fi
}

command_exists() {
  command -v "$1" >/dev/null 2>&1
}

resolve_watchdog_state_dir() {
  if [[ -n "${WATCHDOG_STATE_DIR:-}" ]]; then
    printf '%s\n' "${WATCHDOG_STATE_DIR}"
  elif [[ -n "${APPDATA_ROOT:-}" ]]; then
    printf '%s/watchdog\n' "${APPDATA_ROOT}"
  elif [[ "$(id -u)" -eq 0 ]]; then
    printf '/var/lib/homelab-watchdog\n'
  else
    printf '/tmp/homelab-watchdog\n'
  fi
}
