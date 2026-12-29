# Services Reference

Detailed reference for every host and containerized service in the homelab.

---

## Core Network Stack (`stacks/core/compose.yaml`)

### Pi-hole v6 (`pihole`)
- **Image:** `pihole/pihole:latest`
- **Role:** Network-wide DNS ad-blocking + local wildcard resolver for `*.home.arpa`.
- **Ports:** `53/tcp`, `53/udp` (host); web UI on internal `:80` → `http://pihole.home.arpa`.
- **Data:** `${APPDATA_ROOT}/pihole/etc-pihole` (Backup Tier 1).
- **Key Notes:**
  - Uses Pi-hole v6 `FTLCONF_*` environment variables (not legacy v5 variables).
  - `scripts/bootstrap-host.sh` automatically disables `systemd-resolved`'s port 53 stub listener on Ubuntu/Debian.
  - **Single point of failure reminder:** Test Pi-hole on one device first before setting your router's DHCP DNS to `${SERVER_IP}`.

### Caddy (`caddy`)
- **Image:** `caddy:2-alpine`
- **Role:** Lightweight HTTP reverse proxy mapping `http://<app>.home.arpa` to internal Docker containers.
- **Ports:** `80/tcp` (host). Port `443` is intentionally left unused so `tailscale serve` has no conflict.
- **Config:** `stacks/core/caddy/Caddyfile` (Git-tracked, mounted `:ro`).
- **Key Notes:** `auto_https off` is set because all Caddy routes are local-only HTTP; Vaultwarden HTTPS is handled by `tailscale serve`.

---

## Applications Stack (`stacks/apps/compose.yaml`)

### Vaultwarden (`vaultwarden`)
- **Image:** `vaultwarden/server:latest`
- **Role:** Lightweight, Bitwarden-compatible self-hosted password manager.
- **Ports:** `127.0.0.1:${VAULTWARDEN_PORT:-8080}:80` (**loopback-only**).
- **Access URL:** `https://<machine>.<tailnet>.ts.net` via `tailscale serve`.
- **Data:** `${APPDATA_ROOT}/vaultwarden` (Backup Tier 1 — **highest priority**).
- **Post-Install Steps:**
  1. Set `VAULTWARDEN_SIGNUPS_ALLOWED=true` in `.env` and run `./homelab.sh up apps`.
  2. Open `https://<machine>.<tailnet>.ts.net` and create your account.
  3. Immediately set `VAULTWARDEN_SIGNUPS_ALLOWED=false` in `.env` and run `./homelab.sh up apps`.
  4. Keep `VAULTWARDEN_ADMIN_TOKEN` empty unless actively administering the server.
  5. Test a restore from your encrypted Restic backup before migrating real passwords.

### Actual Budget (`actual-server`)
- **Image:** `docker.io/actualbudget/actual-server:latest`
- **Role:** Self-hosted personal finance & envelope budgeting sync server (syncs your home PC Actual desktop app, web browsers, and mobile PWA).
- **Ports:** `127.0.0.1:${ACTUAL_PORT:-5006}:5006` (**loopback-only**).
- **Access URL:** `https://<machine>.<tailnet>.ts.net:5006` via `tailscale serve --https=5006` (trusted HTTPS required by browser `SharedArrayBuffer`).
- **Data:** `${APPDATA_ROOT}/actual` (`account.sqlite` + `user-files/` budget sync blobs — Backup Tier 1, with safe online SQLite dump in `scripts/backup.sh`).
- **Post-Install & PC Sync Steps:** See [Operations — Syncing Your Existing PC Actual Budget](./operations.md#5-syncing-your-existing-pc-actual-budget-to-the-server).

### Navidrome (`navidrome`)
- **Image:** `deluan/navidrome:latest`
- **Role:** Self-hosted music streaming server compatible with Subsonic mobile/desktop clients (Symfonium, Amperfy, Feishin).
- **Access URL:** `http://music.home.arpa` (internal `:4533`).
- **Data:** `${APPDATA_ROOT}/navidrome` (DB) + `${DATA_ROOT}/music/library` (mounted **read-only** `:ro`).
- **Post-Install Steps:** Visit `http://music.home.arpa` and create your admin user. Scans run automatically every hour (`ND_SCANSCHEDULE=1h`).

### Slskd (`slskd`)
- **Image:** `slskd/slskd:latest`
- **Role:** Self-hosted Soulseek client with web UI.
- **Ports:** `${SLSKD_LISTEN_PORT:-50300}:50300/tcp` (Soulseek peer port); web UI on internal `:5030` → `http://slskd.home.arpa`.
- **Data:**
  - `${APPDATA_ROOT}/slskd` (config & queue state)
  - `${DATA_ROOT}/music/inbox` (completed downloads staging)
  - `${DATA_ROOT}/music/incomplete` (in-progress transfers)
  - `${DATA_ROOT}/music/library` (shared read-only `:ro`)
- **Recommended Workflow:** Queue lossless albums via CrateDrop's Search tab (using auto-configured `SLSKD_API_KEY`) or directly in Slskd → once downloaded into `music/inbox`, load the folder in CrateDrop's **Inbox** tab to verify audio quality, sanitize Subsonic tags, crop `cover.jpg`, and import into Navidrome.

### CrateDrop (`cratedrop`)
- **Build:** `services/cratedrop/Dockerfile` (`homelab-cratedrop:local` — Python 3.12 + FastAPI + `ffmpeg` + `yt-dlp` + `mutagen` + `Pillow`)
- **Role:** Album-first music fetcher, single-file chapter/timestamp splitter, and Subsonic tag sanitizer built specifically for Navidrome (Feishin + Substreamer).
- **Access URL:** `http://crate.home.arpa` (internal `:8000`, proxied via Caddy; zero host port exposed).
- **Acquisition Modes:**
  1. **URL Mode:** YouTube, YT Music, Bandcamp, SoundCloud, and Internet Archive (`archive.org`), extracting best native audio (`FLAC > Opus/M4A > MP3`) without fake upscaling.
  2. **Album Search Mode:** Queries **slskd** (lossless Soulseek FLAC), **Internet Archive** (free lossless FLAC soundboards/albums), and **YouTube Music**.
  3. **Inbox & FLAC ZIP Mode:** Imports albums from `${DATA_ROOT}/music/inbox` (`slskd` downloads) or uploaded `.zip` archives (Bandcamp/Qobuz/HDtracks purchases, CD rips).
- **Data & Mounts:**
  - `${APPDATA_ROOT}/cratedrop/data:/data` (SQLite job queue/history DB — Backup Tier 1)
  - `${APPDATA_ROOT}/cratedrop/config:/config:ro` (optional `cookies.txt` for Bandcamp purchased FLACs or 256 kbps YT Music/SoundCloud Go+)
  - `${DATA_ROOT}/music/staging:/staging` (same drive as `library/` for instant atomic moves)
  - `${DATA_ROOT}/music/library:/music` (writes clean `/music/<AlbumArtist>/<AlbumArtist> - <Album> (<Year>)/`)
  - `${DATA_ROOT}/music/inbox:/inbox` (reads `slskd` completed downloads)
- **Post-Install Steps:**
  1. Create your Navidrome admin user at `http://music.home.arpa`.
  2. Set `NAVIDROME_USER` and `NAVIDROME_PASSWORD` in `.env` and run `./homelab.sh up apps` to enable automatic `GET /rest/startScan` after each import.
  3. *(Optional)* Export browser cookies to `${APPDATA_ROOT}/cratedrop/config/cookies.txt` for higher-bitrate streams or Bandcamp purchased FLACs.

### Syncthing (`syncthing`)
- **Image:** `lscr.io/linuxserver/syncthing:latest`
- **Role:** Continuous peer-to-peer file synchronization across phones, laptops, and the server.
- **Ports:** `22000/tcp`, `22000/udp` (sync), `21027/udp` (LAN discovery); web UI internal `:8384` → `http://sync.home.arpa`.
- **Data:** `${APPDATA_ROOT}/syncthing` (config) + `${DATA_ROOT}/sync` (synced folders).
- **Critical Tip:** Syncthing is **sync, not backup**. Enable **Staggered File Versioning** on every shared folder in the Syncthing UI so accidental deletes on one device can be recovered.

---

## Operations & Observability Stack (`stacks/ops/compose.yaml`)

### Beszel & Beszel-Agent (`beszel`, `beszel-agent`)
- **Images:** `henrygd/beszel:latest`, `henrygd/beszel-agent:latest`
- **Role:** Lightweight CPU, RAM, disk, temperature, and per-container resource monitoring + threshold alerts (replaces heavy Zabbix).
- **Access URL:** `http://monitor.home.arpa` (internal `:8090`).
- **Connection:** Agent connects to Hub over a shared Unix socket (`/beszel_socket/beszel.sock`)—no TCP port exposed.
- **Post-Install Steps:** Open `http://monitor.home.arpa`, create admin account, click **Add System**, enter `/beszel_socket/beszel.sock` as Host/IP, copy the SSH public key into `BESZEL_AGENT_KEY` in `.env`, then run `./homelab.sh up ops`.

### MAGI-OS (`magi-ui`)
- **Build:** `services/magi-ui/Dockerfile` (`homelab-magi-ui:local` — Python 3.12 + FastAPI + `httpx` + `psutil`, zero external CDN required)
- **Role:** Centralized Evangelion / EVA-UI command center streaming live telemetry over SSE from Docker Engine, host CPU/RAM/disk/temp, Pi-hole v6, Navidrome, CrateDrop, Slskd, and Watchdog state—with interactive per-app ON/OFF, live container logs, Pi-hole pause, and CrateDrop quick-dispatch.
- **Access URL:** `http://dash.home.arpa` and `http://magi.home.arpa` (internal `:8085`, proxied via Caddy).
- **Mounts:** `/var/run/docker.sock`, `${APPDATA_ROOT}/watchdog:/watchdog/state` (shared with `scripts/watchdog.sh` and `./homelab.sh disable|enable`), plus read-only disk telemetry mounts for `${APPDATA_ROOT}` and `${DATA_ROOT}`.

### Homepage (`homepage`)
- **Image:** `ghcr.io/gethomepage/homepage:latest`
- **Role:** Classic dashboard & service launcher showing live Docker container status and system resources.
- **Access URL:** `http://homepage.home.arpa`.
- **Config:** `stacks/ops/homepage/*.yaml` (Git-tracked).

### Uptime Kuma (`uptime-kuma`)
- **Image:** `louislam/uptime-kuma:1`
- **Role:** HTTP/TCP/Docker uptime checks with alerting (Discord, Telegram, ntfy, email).
- **Access URL:** `http://kuma.home.arpa` (internal `:3001`).
- **Data:** `${APPDATA_ROOT}/uptime-kuma` (Backup Tier 1, safely dumped via online SQLite snapshot).

### Dockge (`dockge`)
- **Image:** `louislam/dockge:1`
- **Role:** Clean web UI for viewing logs, editing Compose files, and turning individual stacks/apps on or off from your browser.
- **Access URL:** `http://dockge.home.arpa` (internal `:5001`, proxied via Caddy).
- **Mounts:** `${APPDATA_ROOT}/dockge:/app/data`, `/var/run/docker.sock`, and `${STACKS_DIR}:${STACKS_DIR}` (host & container paths match identically so relative mounts work).
- **Shared `.env`:** `scripts/init-env.sh` automatically sets `STACKS_DIR` and symlinks `stacks/{core,apps,ops}/.env -> ../../.env` so Dockge and `./homelab.sh` always share the exact same config.
- **Watchdog Integration:** Stopping a non-critical app cleanly in Dockge (`ExitCode=0`) is automatically respected by `scripts/watchdog.sh` when `WATCHDOG_RESPECT_MANUAL_STOP=true` (or use `./homelab.sh disable <app>` for guaranteed persistence even for apps that exit non-zero on SIGTERM).

### DIUN (`diun`)
- **Image:** `crazymax/diun:latest`
- **Role:** Checks Docker registries daily at 06:00 for containers labeled `diun.enable=true` and notifies you of new releases (replaces archived `containrrr/watchtower` without risking blind auto-updates on Vaultwarden).

### Autoheal (`autoheal`)
- **Image:** `willfarrell/autoheal:latest`
- **Role:** Watches containers labeled `autoheal=true` every 30s and restarts any container whose Docker `healthcheck` fails.

---

## Host-Native Services

### Tailscale (`tailscaled` + `tailscale serve`)
- Installed directly on the host OS so SSH and remote recovery survive Docker outages.
- Advertises `${SERVER_IP}/32` and serves Vaultwarden with trusted Let's Encrypt HTTPS.

### Samba (`smbd`)
- Exposes `[nas]`, `[music]`, and `[sync]` shares backed by `${DATA_ROOT}` with unified `SERVER_USER` ownership.
- Rendered from `configs/samba/smb.conf.template` to `/etc/samba/homelab-shares.conf`.
