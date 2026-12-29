# Operations & Runbook

Day-2 operational procedures for maintaining, backing up, restoring, updating, and expanding your homelab.

---

## 1. Automated Backups & Vaultwarden Restore Drill

### How Backups Work (`scripts/backup.sh`)
Scheduled daily at **03:30** via `homelab-backup.timer` (or run manually with `sudo ./homelab.sh backup`):
1. Performs a crash-consistent **online SQLite backup** (`sqlite3 .backup`) of Vaultwarden (`db.sqlite3`) and Uptime Kuma (`kuma.db`) into a temporary staging folder.
2. Runs an encrypted **Restic** backup covering the consistent SQLite dumps, `stacks/`, `.env`, and `${APPDATA_ROOT}` (plus `${DATA_ROOT}/nas` and `${DATA_ROOT}/sync` if `BACKUP_INCLUDE_DATA=true`).
3. Prunes old snapshots according to `BACKUP_KEEP_DAILY` (7), `BACKUP_KEEP_WEEKLY` (4), and `BACKUP_KEEP_MONTHLY` (6).

### Recommended Off-Site Restic Targets
Edit `RESTIC_REPOSITORY` in `.env`:
- **External USB Drive:** `RESTIC_REPOSITORY=/mnt/backup-usb/homelab-restic`
- **Backblaze B2 (very cheap, pennies/month):** `RESTIC_REPOSITORY=b2:<bucket-name>:homelab` (plus `B2_ACCOUNT_ID` and `B2_ACCOUNT_KEY` in `.env`)
- **Google Drive / OneDrive via `rclone`:** `RESTIC_REPOSITORY=rclone:gdrive:homelab-backup`

### Vaultwarden Restore Drill (Run Once Before Trusting With Real Passwords!)
```bash
# 1. Load credentials
set -a && source /opt/homelab/.env && set +a

# 2. List snapshots
restic snapshots

# 3. Restore latest snapshot to a temporary verification folder
mkdir -p /tmp/restore-test
restic restore latest --target /tmp/restore-test

# 4. Verify Vaultwarden SQLite DB integrity
find /tmp/restore-test -name "vaultwarden-db.sqlite3" -exec sqlite3 {} "PRAGMA integrity_check;" \;
# Expected output: ok

# 5. Clean up test restore
rm -rf /tmp/restore-test
```

To perform an **actual Vaultwarden restore** after a disaster:
1. Stop Vaultwarden: `./homelab.sh down apps`
2. Restore the snapshot and copy `vaultwarden-db.sqlite3` → `${APPDATA_ROOT}/vaultwarden/db.sqlite3` (along with `attachments/` and `rsa_key*` from `${APPDATA_ROOT}/vaultwarden/`).
3. Remove any stale `-wal` or `-shm` files next to `db.sqlite3`.
4. Start Vaultwarden: `./homelab.sh up apps`.

---

## 2. Crash-Recovery Watchdog & Turning Apps On/Off Independently

- **Timer schedule:** Every 5 minutes (`homelab-watchdog.timer`).
- **Manual pass:** `sudo ./homelab.sh watchdog`
- **Logs:** `./homelab.sh logs watchdog` (stored at `/var/log/homelab-watchdog.log`).
- **Turning individual apps OFF/ON without the watchdog fighting you:**
  - **CLI (recommended — works for every app, survives reboots):**
    ```bash
    ./homelab.sh disable slskd cratedrop   # stops them & pauses watchdog for them
    ./homelab.sh enable slskd cratedrop    # starts them & resumes watchdog
    ```
  - **Static `.env` list:** Set `WATCHDOG_DISABLED_CONTAINERS=slskd,cratedrop` in `.env`.
  - **Dockge Web UI (`http://dockge.home.arpa`):** Stopping a non-critical app cleanly (`ExitCode=0`, not OOM-killed) is automatically respected by the watchdog when `WATCHDOG_RESPECT_MANUAL_STOP=true` (default). Real crashes (non-zero exit codes, OOM kills, or `unhealthy` checks) are still auto-restarted and alerted!
- **Crash-loop protection:** If a container crashes more than `WATCHDOG_MAX_RETRIES` (default `3`) times within `WATCHDOG_COOLDOWN_SECONDS` (default `1800`s / 30 min), the watchdog stops restarting it and sends a `CRITICAL` alert so you can inspect the logs.
- **Reset a paused container's retry counter** after fixing its config:
  ```bash
  sudo rm -f /var/lib/homelab-watchdog/<container>.retries /var/lib/homelab-watchdog/<container>.alerted
  sudo ./homelab.sh restart
  ```
- **Dead-man's switch:** Create a free check on [Healthchecks.io](https://healthchecks.io) (period: 10 min, grace: 5 min) and paste the ping URL into `HEALTHCHECKS_PING_URL` in `.env`. If the entire server loses power or internet, Healthchecks.io alerts your phone.

---

## 3. Safe Container Update Workflow (DIUN)

1. DIUN notifies you when a new image tag is published.
2. Take a fresh backup first:
   ```bash
   sudo ./homelab.sh backup
   ```
3. Pull and recreate updated containers:
   ```bash
   ./homelab.sh pull
   ```
4. Verify health:
   ```bash
   ./homelab.sh status
   ./homelab.sh doctor
   ```

---

## 4. CrateDrop Music Workflow & Quality Tips

- **Rebuilding CrateDrop after code edits:**
  ```bash
  ./homelab.sh up apps
  ```
  (`homelab.sh up` and `homelab.sh pull` automatically pass `--build` so local changes in `services/cratedrop/` are rebuilt cleanly.)
- **Unlocking higher-bitrate / lossless URL downloads:** Place a Netscape-format `cookies.txt` at `${APPDATA_ROOT}/cratedrop/config/cookies.txt` (mounted read-only at `/config/cookies.txt`). CrateDrop detects it automatically—useful for Bandcamp purchased FLACs, YouTube Music Premium (256 kbps AAC), and SoundCloud Go+.
- **Importing purchased FLAC ZIPs or `slskd` downloads:** Open `http://crate.home.arpa` → **Inbox & FLAC ZIP** tab to either stage a folder from `${DATA_ROOT}/music/inbox` or upload a `.zip` directly from your browser.
- **Verifying Navidrome scan integration:** Check `http://crate.home.arpa/health` to confirm `navidrome_configured: true`, `slskd_configured: true`, and `ffmpeg_available: true`.

---

## 5. Syncing Your Existing PC Actual Budget to the Server

Actual Budget is local-first—moving your existing PC budget onto this sync server takes ~2 minutes and keeps your local data safe:

1. **Take a safety export on your PC first:** In Actual Budget on your PC, open your budget → **Settings → Export data** and save the `.zip` somewhere safe.
2. **Initialize the server password:** Open `https://<machine>.<tailnet>.ts.net:5006` (or `http://localhost:5006` if testing locally on the same PC) and set your Actual server password.
3. **Connect your PC Actual app to the server:**
   - In your PC Actual Budget app, click your budget name (top-left) → **Close File** (or **Settings → Syncing → Change Server**).
   - Click **Start using a server**, enter `https://<machine>.<tailnet>.ts.net:5006`, and enter your server password.
4. **Upload your existing local budget:**
   - Re-open your existing local budget file on your PC (listed under local files), go to **Settings → Syncing**, and click **Enable syncing / Upload to server** (or use **Import my budget** with your `.zip` export).
   - *(Optional)* Enable **End-to-End Encryption** in **Settings → Encryption** so even the server's stored files are encrypted with a separate key.
5. **Sync other devices:** Open `https://<machine>.<tailnet>.ts.net:5006` on your phone/laptop over Tailscale, sign in with your server password, and download the synced budget.

> **Backups:** `scripts/backup.sh` automatically takes a crash-consistent online SQLite dump of `${APPDATA_ROOT}/actual/account.sqlite` and includes `${APPDATA_ROOT}/actual/user-files/` in your daily encrypted Restic snapshots.

---

## 6. Setting Up Samba NAS Access

After `sudo ./homelab.sh up`, create your SMB password once:
```bash
sudo smbpasswd -a <SERVER_USER>
```
Connect from clients:
- **Windows:** `\\<SERVER_IP>\nas`, `\\<SERVER_IP>\music`, `\\<SERVER_IP>\sync`
- **macOS:** Finder → `Cmd+K` → `smb://<SERVER_IP>/nas`
- **Linux / Mobile:** `smb://<SERVER_IP>/nas`

---

## 7. Laptop-Specific Best Practices

If running on a repurposed laptop:
- **Lid-close ignore** is enabled automatically by `scripts/bootstrap-host.sh` when a battery is detected (`LAPTOP_MODE=auto`).
- **Battery charge threshold (prevents swelling):** Cap charging at 60–80% in BIOS (ThinkPad/Dell/ASUS) or install `tlp` (`sudo apt install tlp`) and set `STOP_CHARGE_THRESH_BAT0=80` in `/etc/tlp.conf`.
- **BIOS AC power recovery:** Enable **Restore on AC Power Loss → Power On**.

---

## 8. Troubleshooting Quick Reference

| Symptom | Cause & Fix |
|---|---|
| Pi-hole fails to start: `port 53 address already in use` | `systemd-resolved` stub listener is active. Run `sudo ./scripts/bootstrap-host.sh` (ensures `DNSStubListener=no`) and check `sudo ss -tulpn \| grep :53`. |
| `http://dash.home.arpa` doesn't resolve | Verify client DNS is set to `${SERVER_IP}` (or Tailscale Global DNS is set to your server's Tailscale IP). Test with `nslookup dash.home.arpa <SERVER_IP>`. |
| Vaultwarden says "WebCrypto API is unavailable" | You accessed Vaultwarden over plain HTTP. Always use `https://<machine>.<tailnet>.ts.net` via `tailscale serve`. |
| Actual Budget says `SharedArrayBuffer` is unavailable | You accessed Actual over plain HTTP (not `localhost` or HTTPS). Always use `https://<machine>.<tailnet>.ts.net:5006` via `tailscale serve` (or `http://localhost:5006` locally). |
| `tailscale serve` fails with HTTPS error | Enable **MagicDNS** and **HTTPS Certificates** in Tailscale Admin → DNS, then re-run `sudo ./scripts/setup-tailscale.sh`. |
| Permission denied writing to NAS / music folders | Verify `PUID`/`PGID` in `.env` match `id <SERVER_USER>` and re-run `sudo ./scripts/setup-storage.sh`. |
| Beszel shows host offline | Copy the public key from Beszel UI → Add System (`/beszel_socket/beszel.sock`) into `BESZEL_AGENT_KEY` in `.env` and run `./homelab.sh up ops`. |
