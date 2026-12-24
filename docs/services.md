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
- **Recommended Workflow:** Download via Slskd → open `\\<SERVER_IP>\music\inbox` over Samba → tag with MusicBrainz Picard (or Beets) → move clean albums into `library/`.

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

### Homepage (`homepage`)
- **Image:** `ghcr.io/gethomepage/homepage:latest`
- **Role:** Central "monitoring page" / service launcher showing live Docker container status and system resources.
- **Access URL:** `http://dash.home.arpa` (and `http://home.arpa`).
- **Config:** `stacks/ops/homepage/*.yaml` (Git-tracked).

### Uptime Kuma (`uptime-kuma`)
- **Image:** `louislam/uptime-kuma:1`
- **Role:** HTTP/TCP/Docker uptime checks with alerting (Discord, Telegram, ntfy, email).
- **Access URL:** `http://kuma.home.arpa` (internal `:3001`).
- **Data:** `${APPDATA_ROOT}/uptime-kuma` (Backup Tier 1, safely dumped via online SQLite snapshot).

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
