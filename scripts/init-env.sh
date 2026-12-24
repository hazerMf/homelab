#!/usr/bin/env bash
# =============================================================================
# Idempotent .env Initializer
# =============================================================================
# - If .env does not exist: copies .env.example, auto-detects SERVER_IP, TZ,
#   PUID/PGID, SERVER_USER, and replaces CHANGE_ME_* placeholders with strong
#   random secrets.
# - If .env already exists: preserves ALL existing values and only appends any
#   newly added keys from .env.example.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

EXAMPLE_FILE="${REPO_DIR}/.env.example"

if [[ ! -f "${EXAMPLE_FILE}" ]]; then
  log_error "Missing template: ${EXAMPLE_FILE}"
  exit 1
fi

set_env_value() {
  local file="$1"
  local key="$2"
  local value="$3"
  local tmp_file
  tmp_file="$(mktemp)"
  awk -v k="${key}" -v v="${value}" '
    BEGIN { replaced = 0 }
    index($0, k "=") == 1 {
      print k "=" v
      replaced = 1
      next
    }
    { print }
    END {
      if (!replaced) print k "=" v
    }
  ' "${file}" > "${tmp_file}"
  mv "${tmp_file}" "${file}"
}

if [[ ! -f "${ENV_FILE}" ]]; then
  if [[ "${DRY_RUN}" == "true" ]]; then
    log_info "[DRY-RUN] Would create ${ENV_FILE} from ${EXAMPLE_FILE} with detected host settings and random secrets."
    exit 0
  fi

  log_info "Creating ${ENV_FILE} from .env.example..."
  cp "${EXAMPLE_FILE}" "${ENV_FILE}"

  detected_ip="$(detect_lan_ip)"
  detected_tz="$(detect_tz)"
  detected_user="${SUDO_USER:-$(id -un 2>/dev/null || printf 'server')}"
  if [[ "${detected_user}" == "root" ]]; then
    detected_user="server"
    detected_uid="1000"
    detected_gid="1000"
  else
    detected_uid="$(id -u "${detected_user}" 2>/dev/null || printf '1000')"
    detected_gid="$(id -g "${detected_user}" 2>/dev/null || printf '1000')"
  fi

  set_env_value "${ENV_FILE}" "SERVER_IP" "${detected_ip}"
  set_env_value "${ENV_FILE}" "TZ" "${detected_tz}"
  set_env_value "${ENV_FILE}" "SERVER_USER" "${detected_user}"
  set_env_value "${ENV_FILE}" "PUID" "${detected_uid}"
  set_env_value "${ENV_FILE}" "PGID" "${detected_gid}"
  set_env_value "${ENV_FILE}" "STACKS_DIR" "${REPO_DIR}/stacks"
  set_env_value "${ENV_FILE}" "PIHOLE_PASSWORD" "$(generate_secret)"
  set_env_value "${ENV_FILE}" "SLSKD_WEB_PASSWORD" "$(generate_secret)"
  set_env_value "${ENV_FILE}" "SLSKD_API_KEY" "$(generate_secret)"
  set_env_value "${ENV_FILE}" "RESTIC_PASSWORD" "$(generate_secret)"

  chmod 600 "${ENV_FILE}"
  log_ok "Generated ${ENV_FILE} (SERVER_IP=${detected_ip}, TZ=${detected_tz}, USER=${detected_user}, PUID=${detected_uid}, PGID=${detected_gid})."
  log_info "Generated secure random passwords/keys for PIHOLE_PASSWORD, SLSKD_WEB_PASSWORD, SLSKD_API_KEY, and RESTIC_PASSWORD."
else
  # Append any new keys added to .env.example without touching existing user values
  added_count=0
  while IFS= read -r line; do
    [[ -z "${line}" || "${line}" =~ ^[[:space:]]*# ]] && continue
    key="${line%%=*}"
    [[ -z "${key}" ]] && continue
    if ! grep -q "^${key}=" "${ENV_FILE}"; then
      if [[ "${DRY_RUN}" == "true" ]]; then
        log_info "[DRY-RUN] Would append missing key ${key} to ${ENV_FILE}"
      else
        printf '\n# Added from .env.example\n%s\n' "${line}" >> "${ENV_FILE}"
      fi
      added_count=$((added_count + 1))
    fi
  done < "${EXAMPLE_FILE}"

  if [[ "${added_count}" -gt 0 ]]; then
    log_ok "Preserved existing ${ENV_FILE} and appended ${added_count} new key(s) from .env.example."
  else
    log_ok "Using existing ${ENV_FILE} (all keys present)."
  fi
fi

# Link root .env into each stack folder so Dockge Web UI reads the exact same .env
if [[ "${DRY_RUN}" != "true" && "${ENV_FILE}" == "${REPO_DIR}/.env" ]]; then
  for stack_dir in "${REPO_DIR}"/stacks/*; do
    [[ -d "${stack_dir}" ]] || continue
    if [[ ! -e "${stack_dir}/.env" ]]; then
      ln -s "../../.env" "${stack_dir}/.env" 2>/dev/null || true
    fi
  done
fi
