# Port & Route Registry

Single source of truth for all host ports, internal Docker ports, `*.home.arpa` reverse-proxy routes, and Tailscale Serve endpoints. Always check this file before adding a new service.

---

## Host-Bound Ports

| Host Binding | Protocol | Service | Stack / Host | Purpose |
|---|---|---|---|---|
| `0.0.0.0:53` | TCP + UDP | `pihole` | `core` | LAN & Tailscale DNS + ad-blocking |
| `0.0.0.0:80` | TCP | `caddy` | `core` | Local HTTP reverse proxy (`*.home.arpa`) |
| `127.0.0.1:8080` | TCP | `vaultwarden` | `apps` | Loopback-only target for `tailscale serve` HTTPS (:443) |
| `127.0.0.1:5006` | TCP | `actual-server` | `apps` | Loopback-only target for `tailscale serve` HTTPS (:5006) |
| `0.0.0.0:4533` | TCP | `navidrome` | `apps` | Direct Subsonic/Navidrome access (e.g., Substreamer over Tailscale IPv4) |
| `0.0.0.0:50300` | TCP | `slskd` | `apps` | Soulseek peer listen port |
| `0.0.0.0:22000` | TCP + UDP | `syncthing` | `apps` | Syncthing sync & QUIC protocol |
| `0.0.0.0:21027` | UDP | `syncthing` | `apps` | Syncthing LAN discovery |
| `0.0.0.0:445` | TCP | `smbd` | Host OS | Samba SMB/CIFS NAS shares |
| `tailscale0:443` | TCP | `tailscale serve` | Host OS | Free Let's Encrypt HTTPS → `127.0.0.1:8080` (Vaultwarden) |
| `tailscale0:5006` | TCP | `tailscale serve` | Host OS | Free Let's Encrypt HTTPS → `127.0.0.1:5006` (Actual Budget) |

---

## Internal Reverse-Proxy Routes (`stacks/core/caddy/Caddyfile`)

All routes below resolve via Pi-hole wildcard DNS (`address=/home.arpa/<SERVER_IP>`) and stay internal to `homelab_net` (no host port exposure needed).

| Local URL | Upstream Target (`homelab_net`) | Service |
|---|---|---|
| `http://dash.home.arpa` (`http://magi.home.arpa`, `http://home.arpa`) | `magi-ui:8085` | MAGI-OS (Central EVA-UI) |
| `http://homepage.home.arpa` | `homepage:3000` | Homepage (Classic) |
| `http://music.home.arpa` | `navidrome:4533` | Navidrome |
| `http://crate.home.arpa` | `cratedrop:8000` | CrateDrop |
| `http://slskd.home.arpa` | `slskd:5030` | Slskd |
| `http://sync.home.arpa` | `syncthing:8384` | Syncthing |
| `http://monitor.home.arpa` | `beszel:8090` | Beszel |
| `http://kuma.home.arpa` | `uptime-kuma:3001` | Uptime Kuma |
| `http://dockge.home.arpa` | `dockge:5001` | Dockge |
| `http://pihole.home.arpa` | `pihole:80` | Pi-hole Admin |

---

## Internal Non-HTTP / Socket Connections

| Connection | Source → Target | Purpose |
|---|---|---|
| Unix Socket `/beszel_socket/beszel.sock` | `beszel` ↔ `beszel-agent` | Host & Docker metrics without opening a host TCP port |
| HTTP `http://navidrome:4533/rest/startScan` | `cratedrop` → `navidrome` | Subsonic API scan trigger after album import |
| HTTP `http://slskd:5030/api/v0/*` | `cratedrop` → `slskd` | Soulseek lossless FLAC album search & queue (`X-API-Key`) |
| `/var/run/docker.sock` (`:ro`) | `homepage`, `uptime-kuma`, `diun`, `beszel-agent` | Read-only container inspection |
| `/var/run/docker.sock` (`:rw`) | `autoheal`, `dockge`, `magi-ui` | Unhealthy restart (`autoheal`), web stack manager (`dockge`), and live telemetry/control (`magi-ui`) |
