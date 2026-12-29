# Homelab — One-Command Self-Hosted Server

A modular, tightly tested, 100% local + Tailscale home server built on **Debian/Ubuntu Server + Docker Compose**. Zero custom domain cost, zero open router ports, automatic crash recovery, and encrypted off-site backups.

> **For AI assistants & contributors:** Read [AGENTS.md](./AGENTS.md) first for repository invariants, port rules, and how to safely add new services.

---

## 1-Command Quickstart (Any Fresh Debian/Ubuntu Machine)

```bash
git clone <your-repo-url> /opt/homelab && cd /opt/homelab && sudo ./homelab.sh up
```

What `sudo ./homelab.sh up` does automatically (and safely on re-runs):
1. Generates `.env` from `.env.example` with auto-detected LAN IP, timezone, UID/GID, and cryptographically random passwords (never overwrites an existing `.env`).
2. Installs host prerequisites (`docker`, `docker compose`, `tailscale`, `samba`, `restic`, `sqlite3`, `jq`) if missing.
3. Frees port 53 from `systemd-resolved` for Pi-hole, configures Samba NAS shares, enables laptop lid-close ignore (if a battery is detected), and enables the Linux kernel watchdog.
4. Provisions `/srv/appdata` and `/srv/data` with unified `PUID:PGID` ownership.
5. Starts all 3 Compose stacks (`core` → `apps` → `ops`) on the shared `homelab_net` network.
6. Configures Tailscale `/32` host routing + free trusted HTTPS (`tailscale serve`) for Vaultwarden.
7. Enables `systemd` timers for the 5-minute crash-recovery watchdog and daily encrypted backups.

**Want to preview first without modifying anything?**
```bash
./homelab.sh --dry-run up
```

**Want to run only the Docker stacks (no host OS / systemd / Samba changes)?**
```bash
./homelab.sh --docker-only up
```

---

## Services & URLs

| Service | URL | Purpose |
|---|---|---|
| **MAGI-OS** | `http://dash.home.arpa` (`http://magi.home.arpa`) | Centralized EVA-UI command center with live telemetry & app controls |
| **Homepage** | `http://homepage.home.arpa` | Classic dashboard & bookmark launcher |
| **Vaultwarden** | `https://<machine>.<tailnet>.ts.net` | Password manager (free trusted HTTPS via Tailscale Serve) |
| **Actual Budget** | `https://<machine>.<tailnet>.ts.net:5006` | Personal finance sync server (free trusted HTTPS via Tailscale Serve) |
| **Navidrome** | `http://music.home.arpa` | Music streaming server (Subsonic API) |
| **CrateDrop** | `http://crate.home.arpa` | Album-first music fetcher, timestamp splitter & Subsonic tag sanitizer |
| **Slskd** | `http://slskd.home.arpa` | Soulseek daemon (lossless FLAC search & downloads to `music/inbox`) |
| **Syncthing** | `http://sync.home.arpa` | Continuous device folder sync |
| **Beszel** | `http://monitor.home.arpa` | Lightweight host & Docker metrics (replaces Zabbix) |
| **Uptime Kuma** | `http://kuma.home.arpa` | Service uptime tracking & alerting |
| **Dockge** | `http://dockge.home.arpa` | Web UI to manage Compose stacks & toggle apps |
| **Pi-hole v6** | `http://pihole.home.arpa` | Network-wide ad-blocking & `*.home.arpa` local DNS |
| **DIUN** | *(background)* | Safe container image update notifications (replaces Watchtower) |
| **Autoheal + Watchdog** | *(background)* | Automatic restart of crashed or frozen containers + alerts |
| **Samba NAS** | `\\<SERVER_IP>\nas`, `\music`, `\sync` | LAN & Tailscale file shares |

---

## Day-to-Day Commands

| Command | Description |
|---|---|
| `sudo ./homelab.sh up` | Full idempotent setup & start of all stacks |
| `./homelab.sh up <core\|apps\|ops>` | Start or recreate a single stack |
| `./homelab.sh down [stack]` | Stop containers cleanly (preserves all data) |
| `./homelab.sh restart [stack]` | Restart all stacks or one specific stack |
| `./homelab.sh disable <app..>` | Stop one or more apps and pause watchdog auto-restart for them |
| `./homelab.sh enable <app..>` | Start one or more apps and resume watchdog monitoring |
| `./homelab.sh pull` | Pull updated images and recreate changed containers |
| `./homelab.sh status` | Show container health, ports, and URLs |
| `./homelab.sh doctor` | Run preflight & live health diagnostics |
| `sudo ./homelab.sh backup` | Run an encrypted Restic + safe Vaultwarden SQLite backup now |
| `sudo ./homelab.sh watchdog` | Run one crash-recovery watchdog pass manually |
| `./homelab.sh logs <service\|watchdog>` | Tail logs for a service or the watchdog |
| `./homelab.sh test` | Run the automated validation & unit test suite |

---

## First-Time Post-Install Checklist (5 Minutes)

1. **Log in to Tailscale** (if not already connected):
   ```bash
   sudo tailscale up --advertise-routes=<SERVER_IP>/32
   ```
   Approve the `/32` route and enable **MagicDNS + HTTPS Certificates** in Tailscale Admin, then re-run `sudo ./scripts/setup-tailscale.sh`.
2. **Set your Samba NAS password:**
   ```bash
   sudo smbpasswd -a <SERVER_USER>
   ```
3. **Create your Vaultwarden account:** Temporarily set `VAULTWARDEN_SIGNUPS_ALLOWED=true` in `.env`, run `./homelab.sh up apps`, register your account at `https://<machine>.<tailnet>.ts.net`, then set `VAULTWARDEN_SIGNUPS_ALLOWED=false` and run `./homelab.sh up apps`.
4. **Connect Beszel Agent:** Open `http://monitor.home.arpa`, click **Add System**, set Host/IP to `/beszel_socket/beszel.sock`, copy the public key into `BESZEL_AGENT_KEY` in `.env`, and run `./homelab.sh up ops`.
5. **Connect CrateDrop to Navidrome:** After creating your Navidrome admin account at `http://music.home.arpa`, add `NAVIDROME_USER` and `NAVIDROME_PASSWORD` to `.env` and run `./homelab.sh up apps` so CrateDrop automatically triggers library scans (`GET /rest/startScan`). Optionally drop a browser `cookies.txt` into `/srv/appdata/cratedrop/config/cookies.txt` for Bandcamp purchased FLACs or 256 kbps YouTube Music.
6. **Configure Alerts & Off-site Backup:** Add a Discord/ntfy/Telegram webhook and an off-site `RESTIC_REPOSITORY` (e.g., Backblaze B2, `rclone`, or external USB drive) in `.env`, then verify with `sudo ./homelab.sh backup`.

---

## Repository Structure

```text
homelab/
├── AGENTS.md                   # AI-agent & contributor guide (read before editing!)
├── README.md                   # This file
├── homelab.sh                  # One-command CLI entrypoint
├── .env.example                # Documented configuration template
├── stacks/
│   ├── core/                   # Pi-hole v6 + Caddy (HTTP *.home.arpa)
│   ├── apps/                   # Vaultwarden, Actual Budget, Navidrome, Slskd, CrateDrop, Syncthing
│   └── ops/                    # MAGI-OS, Beszel, Homepage, Uptime Kuma, Dockge, DIUN, Autoheal
├── services/
│   ├── cratedrop/              # Custom self-hosted FastAPI music fetcher & Subsonic sanitizer
│   └── magi-ui/                # Custom self-hosted EVA-UI live telemetry & control center
├── scripts/                    # Modular host bootstrap, storage, Tailscale, watchdog, backup
├── systemd/                    # Systemd service & timer templates (watchdog + backup)
├── configs/samba/              # Samba NAS share template
├── docs/
│   ├── architecture.md         # System design, Mermaid diagram, crash-recovery layers
│   ├── services.md             # Detailed per-service reference
│   ├── operations.md           # Backups, restore drill, updates, expanding the stack
│   └── port-registry.md        # Single source of truth for all ports & routes
└── tests/                      # Automated Compose, Caddy, bash, watchdog & backup tests
```

---

## Running Tests

The test suite works on **Linux, macOS, WSL, and Windows** (zero third-party Python dependencies required):

```bash
python3 tests/run_tests.py
# or via CLI:
./homelab.sh test
```
