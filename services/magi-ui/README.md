# MAGI-OS (`services/magi-ui`)

A lightweight, zero-CDN, Evangelion / EVA-UI command center built specifically for your homelab. Streams live telemetry over Server-Sent Events (`/api/stream`) and exposes safe per-app controls directly over `homelab_net` and the Docker Engine Unix socket.

## Live Integrations
- **Docker Engine (`/var/run/docker.sock`):** Lists all `homelab.stack` containers, computes live per-container CPU% & RAM MiB, streams live container logs (`/api/containers/{name}/logs`), and runs `start`/`stop`/`restart`.
- **Watchdog State Bridge (`/watchdog/state`):** Writes/removes `<container>.disabled` markers shared directly with `scripts/watchdog.sh` and `./homelab.sh disable|enable`.
- **Host Telemetry (`psutil`):** Live host CPU%, RAM, temperature, uptime, and real SSD (`/srv/appdata`) + NAS (`/srv/data`) disk utilization.
- **Pi-hole v6 API:** Live total/blocked query stats, blocking status, and 1-click 5-minute ad-blocking pause/resume.
- **Audio Pipeline:** Live CrateDrop inbox/job counts + quick URL dispatch, Navidrome Subsonic album/now-playing telemetry, and Slskd connection/download counts.

## Access
- Inside the homelab: **`http://dash.home.arpa`** (and **`http://magi.home.arpa`**). Classic Homepage remains available at **`http://homepage.home.arpa`**.
- Standalone preview: `cd services/magi-ui && docker compose up -d --build` → `http://localhost:8085`.

## Tests
```bash
python3 -m unittest services/magi-ui/tests/test_magi_ui.py -v
```
