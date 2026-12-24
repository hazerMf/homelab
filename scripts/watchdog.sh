#!/usr/bin/env bash
# =============================================================================
# Homelab Crash-Recovery Watchdog
# =============================================================================
# Run automatically every 5 minutes by homelab-watchdog.timer (or manually via
# `./homelab.sh watchdog`).
#
# Responsibilities:
#   1. Verify Docker daemon (and Tailscale if installed) are active; restart if dead.
#   2. Inspect all containers labeled `homelab.stack`.
#   3. Detect exited, dead, crash-looping, or unhealthy containers.
#   4. Capture tail logs and restart them, with retry-cap / cooldown protection
#      so broken configs do not infinite-loop forever.
#   5. Send alerts via configured channels (Discord, ntfy, Telegram).
#   6. Ping Healthchecks.io dead-man's switch ONLY when critical services are healthy.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
# shellcheck source=./lib/notify.sh
source "${SCRIPT_DIR}/lib/notify.sh"

load_env

# Configurable paths (easily overridden in tests or non-root runs)
WATCHDOG_STATE_DIR="$(resolve_watchdog_state_dir)"

if [[ -z "${WATCHDOG_LOG_FILE:-}" ]]; then
  if [[ "$(id -u)" -eq 0 ]]; then
    WATCHDOG_LOG_FILE="/var/log/homelab-watchdog.log"
  else
    WATCHDOG_LOG_FILE="${WATCHDOG_STATE_DIR}/watchdog.log"
  fi
fi

CRITICAL_CONTAINERS="${WATCHDOG_CRITICAL_CONTAINERS:-pihole caddy vaultwarden}"
MAX_RETRIES="${WATCHDOG_MAX_RETRIES:-3}"
COOLDOWN_SECONDS="${WATCHDOG_COOLDOWN_SECONDS:-1800}"
RESPECT_MANUAL_STOP="${WATCHDOG_RESPECT_MANUAL_STOP:-true}"

mkdir -p "${WATCHDOG_STATE_DIR}" "$(dirname "${WATCHDOG_LOG_FILE}")"

is_critical_container() {
  local target="$1"
  local crit
  for crit in ${CRITICAL_CONTAINERS}; do
    [[ "${crit}" == "${target}" ]] && return 0
  done
  return 1
}

is_container_disabled() {
  local target="$1"
  # 1. Disabled via `./homelab.sh disable <app>` state file
  if [[ -f "${WATCHDOG_STATE_DIR}/${target}.disabled" ]]; then
    return 0
  fi
  # 2. Disabled via WATCHDOG_DISABLED_CONTAINERS in .env (comma or space separated)
  if [[ -n "${WATCHDOG_DISABLED_CONTAINERS:-}" ]]; then
    local normalized entry
    normalized="${WATCHDOG_DISABLED_CONTAINERS//,/ }"
    for entry in ${normalized}; do
      [[ "${entry}" == "${target}" ]] && return 0
    done
  fi
  return 1
}

is_clean_manual_stop() {
  local name="$1"
  local state="$2"
  [[ "${RESPECT_MANUAL_STOP}" == "true" ]] || return 1
  [[ "${state}" == "exited" ]] || return 1
  # Critical core services are only skipped if explicitly disabled
  if is_critical_container "${name}"; then
    return 1
  fi

  local inspect_out exit_code oom_killed
  inspect_out="$(docker inspect --format '{{.State.ExitCode}}|{{.State.OOMKilled}}' "${name}" 2>/dev/null || true)"
  [[ -n "${inspect_out}" ]] || return 1
  IFS='|' read -r exit_code oom_killed <<< "${inspect_out}"
  [[ "${exit_code}" == "0" && "${oom_killed}" == "false" ]]
}

record_log() {
  local line
  line="$(date -u '+%Y-%m-%dT%H:%M:%SZ') $*"
  printf '%s\n' "${line}" >> "${WATCHDOG_LOG_FILE}"
  log_info "$*"
}

check_host_service() {
  local svc="$1"
  local required="${2:-false}"

  if [[ "${WATCHDOG_SKIP_SYSTEMCTL:-false}" == "true" ]] || ! command_exists systemctl; then
    return 0
  fi

  if ! systemctl list-unit-files "${svc}.service" >/dev/null 2>&1; then
    [[ "${required}" == "true" ]] || return 0
  fi

  if systemctl is-active --quiet "${svc}"; then
    return 0
  fi

  record_log "Host service '${svc}' is inactive; attempting restart..."
  if run_cmd systemctl restart "${svc}"; then
    record_log "Host service '${svc}' restarted successfully."
    send_notification "Host Service Recovered" "Restarted inactive host service: ${svc}" "warn"
    return 0
  else
    record_log "CRITICAL: Failed to restart host service '${svc}'."
    send_notification "Host Service Down" "Failed to restart host service: ${svc}. Manual intervention required." "critical"
    return 1
  fi
}

handle_unhealthy_container() {
  local name="$1"
  local state="$2"
  local status="$3"
  local now
  now="$(date +%s)"

  local retry_file="${WATCHDOG_STATE_DIR}/${name}.retries"
  local alerted_file="${WATCHDOG_STATE_DIR}/${name}.alerted"
  local count=0
  local first_ts="${now}"

  if [[ -f "${retry_file}" ]]; then
    read -r count first_ts < "${retry_file}" || { count=0; first_ts="${now}"; }
    if (( now - first_ts > COOLDOWN_SECONDS )); then
      count=0
      first_ts="${now}"
      rm -f "${alerted_file}"
    fi
  fi

  if (( count >= MAX_RETRIES )); then
    record_log "CRITICAL: Container '${name}' (${state} / ${status}) exceeded max retries (${MAX_RETRIES}) within ${COOLDOWN_SECONDS}s cooldown. Skipping restart."
    if [[ ! -f "${alerted_file}" ]]; then
      send_notification \
        "Container Crash-Loop: ${name}" \
        "Container '${name}' failed ${count}/${MAX_RETRIES} restart attempts (state=${state}, status=${status}). Auto-restart paused until cooldown expires. Check ${WATCHDOG_LOG_FILE}." \
        "critical"
      touch "${alerted_file}"
    fi
    return 1
  fi

  count=$((count + 1))
  printf '%s %s\n' "${count}" "${first_ts}" > "${retry_file}"

  record_log "Container '${name}' is unhealthy/down (state=${state}, status=${status}). Capturing logs and restarting (attempt ${count}/${MAX_RETRIES})..."
  {
    printf '=== [%s] Last 30 log lines for %s ===\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "${name}"
    docker logs --tail 30 "${name}" 2>&1 || true
    printf '=== End logs for %s ===\n' "${name}"
  } >> "${WATCHDOG_LOG_FILE}"

  if run_cmd docker restart "${name}" >/dev/null; then
    record_log "Restarted container '${name}' (attempt ${count}/${MAX_RETRIES})."
    send_notification \
      "Container Restarted: ${name}" \
      "Watchdog restarted '${name}' (was state=${state}, status=${status}). Attempt ${count}/${MAX_RETRIES}." \
      "warn"
  else
    record_log "ERROR: 'docker restart ${name}' failed."
    send_notification \
      "Container Restart Failed: ${name}" \
      "Watchdog failed to restart '${name}' (attempt ${count}/${MAX_RETRIES})." \
      "critical"
    return 1
  fi
}

main() {
  local overall_healthy="true"

  # 1. Host services
  if ! check_host_service "docker" "true"; then
    exit 1
  fi
  check_host_service "tailscaled" "false" || true

  if ! command_exists docker; then
    record_log "ERROR: docker CLI not found in PATH."
    exit 1
  fi

  # 2. Inspect all homelab containers
  local container_lines
  container_lines="$(docker ps -a --filter "label=homelab.stack" --format '{{.Names}}|{{.State}}|{{.Status}}' 2>/dev/null || true)"

  declare -A seen_healthy=()

  if [[ -z "${container_lines}" ]]; then
    record_log "WARN: No containers found with label homelab.stack."
    overall_healthy="false"
  else
    while IFS='|' read -r name state status; do
      [[ -z "${name}" ]] && continue

      if is_container_disabled "${name}"; then
        log_info "Skipping disabled container '${name}' (intentionally turned off)."
        rm -f "${WATCHDOG_STATE_DIR}/${name}.retries" "${WATCHDOG_STATE_DIR}/${name}.alerted"
        continue
      fi

      if [[ "${state}" == "running" && "${status,,}" != *"unhealthy"* ]]; then
        seen_healthy["${name}"]="true"
        # Clear any stale retry state once container is healthy again
        rm -f "${WATCHDOG_STATE_DIR}/${name}.retries" "${WATCHDOG_STATE_DIR}/${name}.alerted"
      elif is_clean_manual_stop "${name}" "${state}"; then
        log_info "Skipping cleanly stopped container '${name}' (ExitCode=0; stopped manually via Dockge/docker)."
        rm -f "${WATCHDOG_STATE_DIR}/${name}.retries" "${WATCHDOG_STATE_DIR}/${name}.alerted"
      else
        overall_healthy="false"
        handle_unhealthy_container "${name}" "${state}" "${status}" || true
      fi
    done <<< "${container_lines}"
  fi

  # 3. Verify all critical containers (unless explicitly disabled) are present and healthy
  for crit in ${CRITICAL_CONTAINERS}; do
    if is_container_disabled "${crit}"; then
      continue
    fi
    if [[ "${seen_healthy[${crit}]:-false}" != "true" ]]; then
      record_log "WARN: Critical container '${crit}' is not currently healthy."
      overall_healthy="false"
    fi
  done

  # 4. Dead-man's switch heartbeat (Healthchecks.io)
  if [[ "${overall_healthy}" == "true" ]]; then
    log_ok "Watchdog pass complete: all homelab services healthy."
    if [[ -n "${HEALTHCHECKS_PING_URL:-}" ]] && command_exists curl; then
      if [[ "${DRY_RUN}" == "true" ]]; then
        log_info "[DRY-RUN] Would ping Healthchecks URL."
      else
        curl -fsS -m 10 --retry 3 "${HEALTHCHECKS_PING_URL}" >/dev/null 2>&1 \
          || log_warn "Healthchecks ping failed."
      fi
    fi
  else
    log_warn "Watchdog pass completed with degraded/restarted service(s); skipping external healthy heartbeat."
  fi
}

main "$@"
