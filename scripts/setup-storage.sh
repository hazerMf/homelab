#!/usr/bin/env bash
# =============================================================================
# Storage Directory & Permission Provisioner
# =============================================================================
# Creates the /srv/appdata and /srv/data layout with consistent PUID:PGID
# ownership so Samba NAS, Syncthing, Slskd, and Navidrome share files cleanly.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

load_env

APPDATA_DIRS=(
  "${APPDATA_ROOT}/pihole/etc-pihole"
  "${APPDATA_ROOT}/caddy/data"
  "${APPDATA_ROOT}/caddy/config"
  "${APPDATA_ROOT}/vaultwarden"
  "${APPDATA_ROOT}/actual"
  "${APPDATA_ROOT}/navidrome"
  "${APPDATA_ROOT}/slskd"
  "${APPDATA_ROOT}/cratedrop/data"
  "${APPDATA_ROOT}/cratedrop/config"
  "${APPDATA_ROOT}/syncthing"
  "${APPDATA_ROOT}/beszel/data"
  "${APPDATA_ROOT}/beszel/socket"
  "${APPDATA_ROOT}/uptime-kuma"
  "${APPDATA_ROOT}/dockge"
  "${APPDATA_ROOT}/watchdog"
  "${APPDATA_ROOT}/diun"
)

DATA_DIRS=(
  "${DATA_ROOT}/nas"
  "${DATA_ROOT}/sync"
  "${DATA_ROOT}/music/inbox"
  "${DATA_ROOT}/music/incomplete"
  "${DATA_ROOT}/music/staging"
  "${DATA_ROOT}/music/library"
)

log_info "Ensuring storage directories under ${APPDATA_ROOT} and ${DATA_ROOT}..."

for dir in "${APPDATA_DIRS[@]}" "${DATA_DIRS[@]}"; do
  run_cmd mkdir -p "${dir}"
done

# If RESTIC_REPOSITORY is a local filesystem path, create its parent directory
if [[ "${RESTIC_REPOSITORY:-}" == /* ]]; then
  run_cmd mkdir -p "${RESTIC_REPOSITORY}"
fi

# Apply shared ownership on data & app directories when running as root
if [[ "$(id -u)" -eq 0 ]]; then
  run_cmd chown -R "${PUID}:${PGID}" \
    "${DATA_ROOT}/nas" \
    "${DATA_ROOT}/sync" \
    "${DATA_ROOT}/music" \
    "${APPDATA_ROOT}/navidrome" \
    "${APPDATA_ROOT}/slskd" \
    "${APPDATA_ROOT}/cratedrop" \
    "${APPDATA_ROOT}/syncthing"
  run_cmd chmod -R g+rwX "${DATA_ROOT}/nas" "${DATA_ROOT}/sync" "${DATA_ROOT}/music"
else
  log_warn "Not running as root; skipping chown to ${PUID}:${PGID}."
fi

log_ok "Storage layout ready."
