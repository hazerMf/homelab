#!/usr/bin/env bash
# =============================================================================
# Tailscale Route & Free HTTPS (Tailscale Serve) Configurator
# =============================================================================
# - Advertises the server's /32 host route so *.home.arpa works remotely
#   without conflicting with hotel/cafe LAN subnets.
# - Configures `tailscale serve` for Vaultwarden (:443) and Actual Budget (:5006)
#   so clients receive real, auto-renewing Let's Encrypt HTTPS with zero domain cost.
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

load_env

if ! command_exists tailscale; then
  log_warn "Tailscale is not installed. Skipping Tailscale configuration."
  exit 0
fi

if [[ "${DRY_RUN}" == "true" ]]; then
  log_info "[DRY-RUN] Would configure Tailscale route (${SERVER_IP}/32), 'tailscale serve --bg --https=443 http://127.0.0.1:${VAULTWARDEN_PORT}', and 'tailscale serve --bg --https=${ACTUAL_PORT} http://127.0.0.1:${ACTUAL_PORT}'."
  exit 0
fi

if ! tailscale status >/dev/null 2>&1; then
  log_warn "Tailscale is installed but not logged in yet."
  log_warn "Run these commands once to enable remote access & Vaultwarden HTTPS:"
  printf '  1. sudo tailscale up --advertise-routes=%s/32\n' "${SERVER_IP}"
  printf '  2. In Tailscale Admin -> Machines: approve the %s/32 subnet route\n' "${SERVER_IP}"
  printf '  3. In Tailscale Admin -> DNS: enable MagicDNS + HTTPS Certificates\n'
  printf '  4. Re-run: sudo ./scripts/setup-tailscale.sh\n'
  exit 0
fi

log_info "Configuring Tailscale /32 host route (${SERVER_IP}/32)..."
tailscale set --advertise-routes="${SERVER_IP}/32" >/dev/null 2>&1 || \
  log_warn "Could not update advertised routes automatically; run: sudo tailscale up --advertise-routes=${SERVER_IP}/32"

ts_dns="$(tailscale status --json 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("Self",{}).get("DNSName","").rstrip("."))' 2>/dev/null || true)"

log_info "Configuring Tailscale Serve HTTPS proxy for Vaultwarden (127.0.0.1:${VAULTWARDEN_PORT} -> :443)..."
if tailscale serve --bg --https=443 "http://127.0.0.1:${VAULTWARDEN_PORT}" >/dev/null 2>&1; then
  if [[ -n "${ts_dns}" ]]; then
    log_ok "Vaultwarden HTTPS ready at: https://${ts_dns}"
  else
    log_ok "Tailscale Serve configured for Vaultwarden."
  fi
else
  log_warn "Tailscale Serve failed for Vaultwarden (is HTTPS Certificates enabled in Tailscale Admin -> DNS?)."
  log_warn "Once enabled, run: sudo tailscale serve --bg --https=443 http://127.0.0.1:${VAULTWARDEN_PORT}"
fi

log_info "Configuring Tailscale Serve HTTPS proxy for Actual Budget (127.0.0.1:${ACTUAL_PORT} -> :${ACTUAL_PORT})..."
if tailscale serve --bg --https="${ACTUAL_PORT}" "http://127.0.0.1:${ACTUAL_PORT}" >/dev/null 2>&1; then
  if [[ -n "${ts_dns}" ]]; then
    log_ok "Actual Budget HTTPS ready at: https://${ts_dns}:${ACTUAL_PORT}"
  else
    log_ok "Tailscale Serve configured for Actual Budget (port ${ACTUAL_PORT})."
  fi
else
  log_warn "Tailscale Serve failed for Actual Budget."
  log_warn "Once enabled, run: sudo tailscale serve --bg --https=${ACTUAL_PORT} http://127.0.0.1:${ACTUAL_PORT}"
fi
