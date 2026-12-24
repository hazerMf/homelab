#!/usr/bin/env bash
# =============================================================================
# Pluggable Alert Notification Helper (Discord, ntfy, Telegram)
# =============================================================================
# Sends notifications to whichever channels are configured in .env.
# Failures are logged as warnings and never abort the caller.
# =============================================================================
set -euo pipefail

NOTIFY_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./common.sh
source "${NOTIFY_LIB_DIR}/common.sh"

_json_escape() {
  local text="$1"
  if command_exists python3; then
    python3 -c 'import json, sys; print(json.dumps(sys.argv[1]))' "${text}"
  else
    # Fallback basic escaping for quotes and newlines
    text="${text//\\/\\\\}"
    text="${text//\"/\\\"}"
    text="${text//$'\n'/\\n}"
    printf '"%s"' "${text}"
  fi
}

send_notification() {
  local title="${1:-Homelab Alert}"
  local message="${2:-}"
  local severity="${3:-info}" # info | warn | critical
  local host_label
  host_label="$(hostname 2>/dev/null || printf 'homelab')"

  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] Notification [${severity}] ${title}: ${message}"
    return 0
  fi

  local full_text="[${severity^^}] (${host_label}) ${title}"$'\n'"${message}"

  # 1. Discord webhook
  if [[ -n "${DISCORD_WEBHOOK_URL:-}" ]] && command_exists curl; then
    local payload
    payload="{\"content\": $(_json_escape "${full_text}")}"
    curl -fsS -m 10 -H "Content-Type: application/json" -d "${payload}" "${DISCORD_WEBHOOK_URL}" >/dev/null 2>&1 \
      || log_warn "Failed to deliver Discord notification."
  fi

  # 2. ntfy topic URL
  if [[ -n "${NTFY_URL:-}" ]] && command_exists curl; then
    local ntfy_priority="default"
    case "${severity}" in
      critical) ntfy_priority="urgent" ;;
      warn)     ntfy_priority="high" ;;
      *)        ntfy_priority="default" ;;
    esac
    curl -fsS -m 10 \
      -H "Title: ${title} (${host_label})" \
      -H "Priority: ${ntfy_priority}" \
      -d "${message}" \
      "${NTFY_URL}" >/dev/null 2>&1 \
      || log_warn "Failed to deliver ntfy notification."
  fi

  # 3. Telegram Bot API
  if [[ -n "${TELEGRAM_BOT_TOKEN:-}" && -n "${TELEGRAM_CHAT_ID:-}" ]] && command_exists curl; then
    curl -fsS -m 10 \
      -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
      --data-urlencode "chat_id=${TELEGRAM_CHAT_ID}" \
      --data-urlencode "text=${full_text}" >/dev/null 2>&1 \
      || log_warn "Failed to deliver Telegram notification."
  fi
}
