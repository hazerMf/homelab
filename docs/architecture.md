# Architecture Deep Dive

This document explains how networking, storage, permissions, backups, and crash recovery work together in this homelab.

---

## 1. System Topology

```mermaid
flowchart TD
    subgraph Clients["Clients (Phone / Laptop / Desktop)"]
        LAN["Home Wi-Fi / LAN"]
        Remote["Tailscale Devices (Home or Away)"]
    end

    subgraph Host["Host OS: Debian / Ubuntu Server (Static IP e.g. 192.168.1.50)"]
        TS["Host: Tailscale + Tailscale Serve (Free HTTPS: Vaultwarden :443, Actual :5006)"]
        SMB["Host: Samba (NAS Shares)"]
        WD["Host: Systemd Watchdog (5m) + Restic Backups (Daily)"]

        subgraph Docker["Docker Engine (Shared Network: homelab_net)"]
            subgraph Core["stacks/core"]
                PH["Pi-hole v6 (:53 DNS)"]
                Caddy["Caddy (:80 HTTP *.home.arpa)"]
            end
            subgraph Apps["stacks/apps"]
                VW["Vaultwarden (127.0.0.1:8080)"]
                AB["Actual Budget (127.0.0.1:5006)"]
                ND["Navidrome (:4533)"]
                CD["CrateDrop (:8000)"]
                SL["Slskd (:5030, :50300)"]
                ST["Syncthing (:8384, :22000)"]
            end
            subgraph Ops["stacks/ops"]
                MG["MAGI-OS (:8085 EVA-UI)"]
                BZ["Beszel (:8090) + Agent (Unix sock)"]
                HP["Homepage (:3000)"]
                UK["Uptime Kuma (:3001)"]
                DG["Dockge (:5001)"]
                DIUN["DIUN (Update Notifier)"]
                AH["Autoheal"]
            end
        end
    end

    subgraph Storage["Storage Layout (/srv)"]
        AppData["/srv/appdata (Fast SSD: DBs & Configs)"]
        Data["/srv/data (Bulk Drive: NAS, Sync, Music)"]
    end

    LAN --> PH
    Remote --> TS --> PH
    LAN --> Caddy
    TS -->|"Free Let's Encrypt HTTPS (:443)"| VW
    TS -->|"Free Let's Encrypt HTTPS (:5006)"| AB
    TS --> Caddy
    LAN --> SMB
    TS --> SMB

    Caddy --> ND
    Caddy --> CD
    Caddy --> SL
    CD -.->|"startScan API"| ND
    CD -.->|"FLAC search API"| SL
    Caddy --> ST
    Caddy --> MG
    Caddy --> BZ
    Caddy --> HP
    Caddy --> UK
    Caddy --> DG
    Caddy --> PH

    Docker --> AppData
    Docker --> Data
    SMB --> Data
    WD -.->|"Restarts hung/dead containers"| Docker
    WD -.->|"Encrypted off-site backups"| Offsite["Cloud / USB Backup"]
    WD -.->|"5-min healthy heartbeat"| HC["Healthchecks.io"]
```

---

## 2. Networking Design (Zero Domain, Zero Open Ports)

### Why No Custom Domain Is Needed
Only **Vaultwarden** (WebCrypto) and **Actual Budget** (`SharedArrayBuffer` for SQLite WASM) strictly require browser-trusted HTTPS. All other services run comfortably over HTTP inside your private LAN and encrypted Tailscale tunnel.

- **Local Clean URLs (`*.home.arpa`):**
  - Pi-hole v6 serves wildcard DNS via `FTLCONF_misc_dnsmasq_lines=address=/home.arpa/<SERVER_IP>`.
  - `.home.arpa` is reserved by RFC 8375 specifically for home LANs (never conflicts with public DNS or Apple/Linux mDNS `.local`).
  - Standard Caddy (`caddy:2-alpine`) listens on port `80` and proxies each `http://<service>.home.arpa` to its internal Docker container over `homelab_net`.
- **Trusted Free HTTPS for Vaultwarden (`tailscale serve`):**
  - Vaultwarden binds **only to loopback** (`127.0.0.1:8080`)—never exposed over plain HTTP on the LAN.
  - `tailscale serve --bg http://127.0.0.1:8080` automatically obtains and renews a real Let's Encrypt certificate at `https://<machine>.<tailnet>.ts.net`.
  - When your phone or laptop is on home Wi-Fi, Tailscale discovers the direct LAN path automatically (no internet hairpinning).
- **Remote Access Without Subnet Collisions (`/32` Host Route):**
  - Instead of advertising your entire `/24` LAN (which can collide with `192.168.1.0/24` on hotel or café Wi-Fi), Tailscale advertises only `${SERVER_IP}/32`.
  - Setting the server's Tailscale IP as Global Nameserver in Tailscale Admin gives remote devices both Pi-hole ad-blocking and `http://*.home.arpa` resolution.

---

## 3. Storage & Unified Permissions Model

Separating app state (`APPDATA_ROOT`) from bulk files (`DATA_ROOT`) lets the server start on a single drive and expand cleanly to a dedicated 2nd drive later by simply mounting the new drive at `/srv/data`.

```text
/srv/
├── appdata/                # Fast SSD (SQLite DBs & service configs — Tier 1 Backup)
│   ├── pihole/etc-pihole/
│   ├── caddy/{data,config}/
│   ├── vaultwarden/        # db.sqlite3 + attachments + RSA keys
│   ├── actual/             # account.sqlite + user-files/ sync budgets
│   ├── navidrome/
│   ├── slskd/
│   ├── cratedrop/{data,config}/ # SQLite job DB + optional cookies.txt
│   ├── syncthing/
│   ├── beszel/{data,socket}/
│   ├── uptime-kuma/
│   ├── dockge/
│   └── diun/
└── data/                   # Bulk storage (2nd drive mount point)
    ├── nas/                # Samba [nas] share
    ├── sync/               # Syncthing managed folders + Samba [sync] share
    └── music/              # Samba [music] share
        ├── inbox/          # Slskd completed downloads (readable by CrateDrop)
        ├── incomplete/     # Slskd active transfers
        ├── staging/        # CrateDrop staging (same FS as library for atomic mv)
        └── library/        # Curated, tagged library (mounted :ro in Navidrome & Slskd; :rw in CrateDrop)
```

### Permission Alignment
`scripts/setup-storage.sh`, Docker containers (`PUID`/`PGID`), and Samba (`force user` / `force group`) all align on the same UID/GID (`1000:1000` by default). This prevents the classic homelab bug where files downloaded by Slskd or synced by Syncthing become read-only over Samba.

---

## 4. Four-Layer Crash Recovery & Self-Healing

| Layer | Failure Mode | Mechanism |
|---|---|---|
| **1. Hardware & OS** | Power cut or OS kernel hang | BIOS **Restore on AC Power Loss → Power On**; `systemd` `RuntimeWatchdogSec=60s`; laptop battery charge limit + lid-close ignore. |
| **2. Process Crash** | Container process exits unexpectedly | `restart: unless-stopped` on every service in Compose. |
| **3. Hung / Frozen Service** | Process still running, HTTP endpoint dead | Per-container Docker `healthcheck:` + **Autoheal** (`willfarrell/autoheal`) restarts any `autoheal=true` container that reports `unhealthy`. |
| **4. Daemon Failure & Crash-Loop Guard** | Docker daemon stops, container stuck in crash-loop, or total box outage | **`scripts/watchdog.sh`** via `homelab-watchdog.timer` (every 5 min) restarts dead host services/containers, caps retries (`WATCHDOG_MAX_RETRIES=3` per 30-min cooldown) to prevent infinite restart storms, captures tail logs, sends Discord/ntfy/Telegram alerts, and pings **Healthchecks.io** only when critical services are healthy. |

---

## 5. Security Posture

- **Zero public ports opened** on your home router (except optionally TCP `50300` if you want active inbound Soulseek peer connections).
- **Host-native Tailscale** keeps SSH and recovery accessible even if Docker breaks.
- **Read-only Docker socket** (`:ro`) for Homepage, Uptime Kuma, DIUN, and Beszel-Agent (only `autoheal`, `dockge`, and `magi-ui` have write access to manage/restart containers).
- **Beszel Unix Socket** (`/beszel_socket/beszel.sock`) connects `beszel-agent` to `beszel` without exposing a host TCP port.
- **No blind auto-updates** (DIUN notifies; you update deliberately with `./homelab.sh pull` after verifying backups).
