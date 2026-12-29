# CrateDrop

Album-first music fetcher, zero-loss chapter/timestamp splitter, and Subsonic tag sanitizer built specifically to feed **Navidrome** (consumed via **Feishin** on desktop and **Substreamer** on iOS).

---

## Features

- **4 Acquisition Modes:**
  1. **URL Mode:** YouTube, YouTube Music, Bandcamp, SoundCloud, and Internet Archive (`archive.org`) via `yt-dlp`, preserving the best native audio stream (`FLAC > Opus/M4A > MP3`) with optional `cookies.txt` support.
  2. **Album Search Mode:** Unified search across **YouTube Music** (official multi-track `OLAK5uy_...` album playlists via `ytmusicapi`), **slskd** (Soulseek lossless FLAC), and **Internet Archive** (free lossless FLAC soundboards/albums), prioritizing lossless and complete multi-track albums.
  3. **Inbox Mode:** Loads albums downloaded by `slskd` (or dropped via Samba) from `/inbox` straight into the Review Card.
  4. **FLAC ZIP Upload:** Drag-and-drop Bandcamp, Qobuz, HDtracks, or CD-rip `.zip` archives directly from desktop or mobile browsers.
- **Automatic Timestamp & Chapter Splitter:**
  - Inspects embedded chapters first, then parses video/track descriptions (`00:00 Track`, `01:23:45 - Track`, `1. Track [03:45]`, etc.).
  - Interactive editable tracklist table before splitting with `ffmpeg -c copy` (zero generation loss, with safe codec fallback).
- **Subsonic Tag Sanitizer & Review Card:**
  - Locks a unified `AlbumArtist` across every track, automatically moving featured artists into `Title` (`Track Name (feat. Artist)`).
  - Normalizes `TrackNumber` (`1/10`) and `DiscNumber` (`1/1`) across **MP3 (ID3v2.4)**, **FLAC**, **Opus/Ogg**, and **M4A/MP4** via `mutagen`.
  - Center-crops 16:9 thumbnails into 1:1 square `cover.jpg` (>= 800x800) with `Pillow`, saves `cover.jpg`, and embeds it into every track.
  - Displays real `ffprobe` quality badges (`FLAC • 16-bit • 44.1 kHz`, low-bitrate `< 192 kbps` warnings) and strips junk files (`.nfo`, `.url`, `.txt`, `.webp`, `.part`, `.info.json`).
- **One-Click Navidrome Import:**
  - Moves sanitized folders atomically into `/music/<AlbumArtist>/<AlbumArtist> - <Album> (<Year>)/`.
  - Triggers `GET /rest/startScan` via authenticated Subsonic REST API (salt + MD5 token).

---

## Deployment

### Option A: Inside This Homelab (Recommended)
Run the root homelab one-command installer:
```bash
sudo ./homelab.sh up
```
CrateDrop is built automatically, connected to `navidrome` and `slskd` over `homelab_net`, and available at **`http://crate.home.arpa`**.

### Option B: Standalone Docker Compose
```bash
cd services/cratedrop
cp .env.example .env
# Edit .env with your NAVIDROME_URL, NAVIDROME_USER, NAVIDROME_PASSWORD, and optional SLSKD_API_KEY
docker compose up -d --build
```
Open `http://localhost:8000`.

---

## Running Verification Tests

```bash
python3 -m unittest services/cratedrop/tests/test_cratedrop.py -v
```
