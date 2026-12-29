#!/usr/bin/env bash
# =============================================================================
# Automated Encrypted Backup Script (Safe Vaultwarden SQLite + Restic)
# =============================================================================
# - Takes a crash-consistent online SQLite snapshot of Vaultwarden's database
#   before archiving (never copies a live SQLite DB mid-transaction).
# - Backs up Vaultwarden, Docker Compose configs, .env, and /srv/appdata to
#   your encrypted Restic repository (local USB, Backblaze B2, rclone, SFTP).
# - Optionally includes /srv/data/nas and /srv/data/sync (BACKUP_INCLUDE_DATA=true).
# - Applies retention pruning and notifies on failure/success.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
# shellcheck source=./lib/notify.sh
source "${SCRIPT_DIR}/lib/notify.sh"

load_env

if [[ -z "${RESTIC_REPOSITORY:-}" || -z "${RESTIC_PASSWORD:-}" ]]; then
  log_error "RESTIC_REPOSITORY and RESTIC_PASSWORD must be set in ${ENV_FILE}."
  exit 1
fi

if [[ "${RESTIC_PASSWORD}" == CHANGE_ME_* ]]; then
  log_error "RESTIC_PASSWORD is still a placeholder. Run ./scripts/init-env.sh or edit ${ENV_FILE}."
  exit 1
fi

if ! command_exists restic && [[ "${DRY_RUN}" != "true" ]]; then
  log_error "restic is not installed. Run sudo ./scripts/bootstrap-host.sh or install restic."
  exit 1
fi

STAGING_DIR="${BACKUP_STAGING_DIR:-$(mktemp -d -t homelab-backup-XXXXXX)}"
cleanup() {
  if [[ -z "${BACKUP_STAGING_DIR:-}" && -d "${STAGING_DIR}" ]]; then
    rm -rf "${STAGING_DIR}"
  fi
}
trap cleanup EXIT

backup_sqlite_safe() {
  local src_db="$1"
  local dst_db="$2"

  if [[ ! -f "${src_db}" ]]; then
    log_info "SQLite DB not found at ${src_db}; skipping online dump."
    return 0
  fi

  log_info "Taking consistent online SQLite snapshot: ${src_db} -> ${dst_db}"
  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] Would snapshot SQLite DB ${src_db}"
    return 0
  fi

  if command_exists sqlite3; then
    sqlite3 "${src_db}" ".timeout 5000" ".backup '${dst_db}'"
  elif command_exists python3; then
    python3 -c '
import sqlite3, sys
src = sqlite3.connect(sys.argv[1], timeout=5.0)
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close()
src.close()
' "${src_db}" "${dst_db}"
  else
    log_error "Neither sqlite3 nor python3 is installed; cannot safely snapshot ${src_db}."
    return 1
  fi
}

main() {
  export RESTIC_REPOSITORY
  export RESTIC_PASSWORD

  mkdir -p "${STAGING_DIR}"

  # 1. Safe online SQLite dumps for Vaultwarden, Actual Budget, and Uptime Kuma
  backup_sqlite_safe "${APPDATA_ROOT}/vaultwarden/db.sqlite3" "${STAGING_DIR}/vaultwarden-db.sqlite3"
  backup_sqlite_safe "${APPDATA_ROOT}/actual/account.sqlite" "${STAGING_DIR}/actual-account.sqlite"
  backup_sqlite_safe "${APPDATA_ROOT}/uptime-kuma/kuma.db" "${STAGING_DIR}/uptime-kuma.db"

  # 2. Initialize Restic repository if it doesn't exist yet
  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] Would verify/initialize Restic repo at ${RESTIC_REPOSITORY}"
  else
    if ! restic snapshots >/dev/null 2>&1; then
      log_info "Initializing new encrypted Restic repository at ${RESTIC_REPOSITORY}..."
      restic init
    fi
  fi

  # 3. Assemble backup paths (only include paths that actually exist)
  local backup_paths=("${STAGING_DIR}")
  for path in "${REPO_DIR}/stacks" "${ENV_FILE}" "${APPDATA_ROOT}"; do
    [[ -e "${path}" ]] && backup_paths+=("${path}")
  done

  if [[ "${BACKUP_INCLUDE_DATA:-false}" == "true" ]]; then
    for path in "${DATA_ROOT}/nas" "${DATA_ROOT}/sync"; do
      [[ -e "${path}" ]] && backup_paths+=("${path}")
    done
  fi

  # 4. Execute Restic backup (exclude raw live SQLite DBs/WALs already dumped safely)
  log_info "Starting encrypted Restic backup to ${RESTIC_REPOSITORY}..."
  if run_cmd restic backup \
    --tag homelab \
    --exclude "${APPDATA_ROOT}/vaultwarden/db.sqlite3*" \
    --exclude "${APPDATA_ROOT}/actual/account.sqlite*" \
    --exclude "${APPDATA_ROOT}/uptime-kuma/kuma.db*" \
    --exclude "${APPDATA_ROOT}/navidrome/cache" \
    --exclude "**/cache/**" \
    "${backup_paths[@]}"; then
    log_ok "Restic backup completed."
  else
    send_notification "Homelab Backup Failed" "Restic backup to ${RESTIC_REPOSITORY} failed. Check systemd journal for homelab-backup.service." "critical"
    exit 1
  fi

  # 5. Apply retention policy
  log_info "Applying retention policy (daily=${BACKUP_KEEP_DAILY}, weekly=${BACKUP_KEEP_WEEKLY}, monthly=${BACKUP_KEEP_MONTHLY})..."
  if run_cmd restic forget --prune \
    --tag homelab \
    --keep-daily "${BACKUP_KEEP_DAILY}" \
    --keep-weekly "${BACKUP_KEEP_WEEKLY}" \
    --keep-monthly "${BACKUP_KEEP_MONTHLY}"; then
    log_ok "Backup retention & prune complete."
  else
    send_notification "Homelab Backup Prune Warning" "Backup succeeded, but restic forget --prune failed." "warn"
  fi
}

main "$@"
