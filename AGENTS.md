# AGENTS.md — AI & Maintainer Guide

This file is the canonical contract for any human developer or AI coding agent reading, maintaining, or expanding this homelab repository.

---

## 1. Mission & Design Philosophy

- **100% Local + Tailscale, Zero Custom Domain:** Services use `http://<app>.home.arpa` via Pi-hole + Caddy on LAN/Tailscale. Only **Vaultwarden** and **Actual Budget** require trusted HTTPS (WebCrypto / `SharedArrayBuffer`), which is provided for free via `tailscale serve` (`https://<machine>.<tailnet>.ts.net` on `:443` and `:5006`).
- **One-Command Idempotency:** Running `sudo ./homelab.sh up` on a fresh Debian/Ubuntu server—or re-running it on an existing server—must always converge safely without clobbering `.env` secrets or user data.
- **Modular 3-Stack Architecture:**
  - `stacks/core/compose.yaml` — DNS & reverse proxy (`pihole`, `caddy`).
  - `stacks/apps/compose.yaml` — User-facing applications (`vaultwarden`, `actual-server`, `navidrome`, `slskd`, `cratedrop`, `syncthing`).
  - `stacks/ops/compose.yaml` — Command center, monitoring, dashboard, stack manager, update alerts & self-healing (`magi-ui`, `beszel`, `beszel-agent`, `homepage`, `uptime-kuma`, `dockge`, `diun`, `autoheal`).
- **Shared External Network:** All stacks attach to the external Docker network `homelab_net` (created by `homelab.sh`), enabling independent stack restarts.

---

## 2. Hard Invariants (NEVER Violate These)

The automated test suite (`tests/`) enforces these invariants. Do not break them:

1. **Vaultwarden & Actual Budget Loopback-Only Binding:**
   - `vaultwarden` MUST bind ONLY to `127.0.0.1:${VAULTWARDEN_PORT:-8080}:80`.
   - `actual-server` MUST bind ONLY to `127.0.0.1:${ACTUAL_PORT:-5006}:5006`.
   - NEVER expose `vaultwarden` or `actual-server` on `0.0.0.0` or add HTTP routes for them in `stacks/core/caddy/Caddyfile`.
2. **Navidrome Read-Only Music Library:**
   - `navidrome` MUST mount `${DATA_ROOT}/music/library:/music:ro`.
   - `slskd` downloads MUST stay isolated in `${DATA_ROOT}/music/inbox` and `${DATA_ROOT}/music/incomplete`.
   - `cratedrop` is the single authorized writer to `${DATA_ROOT}/music/library`, staging atomically on the same filesystem (`${DATA_ROOT}/music/staging`) before moving sanitized albums into `library/`.
   - Locally built services (e.g. `cratedrop`) MUST NOT set `diun.enable: "true"` because they are built from `services/` rather than pulled from a public registry.
3. **No Legacy Watchtower (`containrrr/watchtower`):**
   - `containrrr/watchtower` was archived in Dec 2025 and breaks modern Docker Engine versions.
   - Use **DIUN** for update notifications and deliberate manual updates (`./homelab.sh pull`).
4. **Restart Policy & Labels:**
   - Every container MUST define `restart: unless-stopped`.
   - Every container MUST include label `homelab.stack: "<core|apps|ops>"` so `scripts/watchdog.sh` and `./homelab.sh status` discover it automatically.
   - Every long-running web/service container MUST define a `healthcheck:` and label `autoheal: "true"`.
5. **No Duplicate Host Ports:**
   - Check [docs/port-registry.md](./docs/port-registry.md) before binding any host port. Prefer keeping web UIs internal on `homelab_net` and proxying through Caddy instead of binding host ports.
6. **LF Line Endings Only:**
   - All scripts, Compose files, Caddyfile, systemd units, and Markdown files MUST use Unix LF (`\n`), enforced by `.gitattributes` and verified by `tests/test_scripts.py`.
7. **Never Commit Secrets:**
   - `.env` is gitignored. Every new environment variable MUST be added to `.env.example` with a safe default or `CHANGE_ME_*` placeholder.

---

## 3. Repository Map

| Path | Responsibility |
|---|---|
| `homelab.sh` | Top-level CLI orchestrating bootstrap, storage, stacks, Tailscale, systemd, backups, watchdog, and tests. |
| `scripts/lib/common.sh` | Shared logging, `DRY_RUN` execution wrapper, `.env` loader, secret generation, IP/TZ detection. |
| `scripts/lib/notify.sh` | Sends alerts to Discord, ntfy, and/or Telegram (non-fatal on delivery errors). |
| `scripts/init-env.sh` | Idempotently creates `.env` with auto-detected host values + random secrets, or appends missing keys. |
| `scripts/bootstrap-host.sh` | Idempotent Debian/Ubuntu host setup (Docker, Tailscale, port 53 fix, Samba, laptop lid, kernel watchdog). |
| `scripts/setup-storage.sh` | Provisions `/srv/appdata/*` and `/srv/data/*` with unified `PUID:PGID` ownership. |
| `scripts/setup-tailscale.sh` | Advertises `${SERVER_IP}/32` host route and enables `tailscale serve` HTTPS for Vaultwarden. |
| `scripts/watchdog.sh` | 5-minute crash/hang recovery daemon with retry cap, cooldown, per-app disable support (`WATCHDOG_DISABLED_CONTAINERS`, `.disabled` flags, clean manual stop awareness), alerts, and Healthchecks.io ping. |
| `scripts/backup.sh` | Safe online SQLite dump (Vaultwarden + Uptime Kuma) + encrypted Restic backup + retention pruning. |
| `scripts/install-systemd.sh` | Renders `systemd/*` templates with actual `REPO_DIR` and enables timers. |
| `services/cratedrop/` | Self-hosted FastAPI app (yt-dlp, ffmpeg splitter, Pillow square cover art, mutagen Subsonic tagger, Navidrome/slskd/Archive.org integration). |
| `services/magi-ui/` | Self-hosted EVA-UI command center reading live Docker Engine, host psutil, Pi-hole v6, Navidrome, CrateDrop, Slskd, and Watchdog state/controls over SSE. |
| `tests/run_tests.py` | Master test runner validating Compose, Caddy, Homepage, bash syntax, watchdog simulation, backup SQLite safety, CrateDrop tests, and docs sync. |

---

## 4. How to Add a New Service (Step-by-Step Checklist)

When asked to add a new self-hosted app (e.g., `immich`, `jellyfin`, `paperless`), follow every step:

1. **Choose the right stack:** `core` (networking/DNS/proxy), `apps` (user applications), or `ops` (monitoring/automation).
2. **Add the service to `stacks/<stack>/compose.yaml`:**
   - Attach to `homelab_net`.
   - Set `restart: unless-stopped`.
   - Add a real `healthcheck:` and labels `autoheal: "true"`, `diun.enable: "true"`, `homelab.stack: "<stack>"`.
   - Store config/DB under `${APPDATA_ROOT:-/srv/appdata}/<service>` and bulk files under `${DATA_ROOT:-/srv/data}/...`.
   - Pass `PUID`/`PGID` (or `user: "${PUID:-1000}:${PGID:-1000}"`) if it writes shared data.
   - Avoid exposing host ports unless a non-HTTP protocol requires one; proxy HTTP UIs through Caddy.
3. **Update storage provisioning:** Add the new appdata/data directory paths to `scripts/setup-storage.sh`.
4. **Add environment variables:** Document any new env vars in `.env.example` (and generate secrets in `scripts/init-env.sh` if needed).
5. **Add reverse proxy route:** Add `http://<name>.{$LOCAL_DOMAIN:home.arpa}` in `stacks/core/caddy/Caddyfile` (unless it strictly requires HTTPS, in which case document `tailscale serve --https=<port>`).
6. **Add dashboard card:** Add the service entry to `stacks/ops/homepage/services.yaml`.
7. **Update documentation:** Add entries to `docs/port-registry.md`, `docs/services.md`, and `README.md`.
8. **Run the full test suite:**
   ```bash
   python3 tests/run_tests.py
   ```
   All tests MUST pass before committing.

---

## 5. Testing Requirements

Before concluding any change to scripts, Compose files, Caddyfile, or docs, run:

```bash
python3 tests/run_tests.py
```

The suite validates:
- `docker compose config` rendering across all 3 stacks.
- Host port uniqueness, restart policies, healthchecks, Vaultwarden loopback isolation, Navidrome read-only mount.
- Cross-checks between `Caddyfile`, `compose.yaml`, `homepage/services.yaml`, and `docs/port-registry.md`.
- LF line endings, `bash -n` syntax on all `.sh` files, `./homelab.sh --dry-run up`, `init-env.sh` idempotency, `watchdog.sh` crash/hang/crash-loop/daemon-failure simulations, and `backup.sh` safe SQLite snapshot test.
- Documentation and `.env.example` consistency.
