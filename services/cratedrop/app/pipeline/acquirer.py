"""Unified acquisition engine: yt-dlp (URL/YT Music/Bandcamp/SoundCloud), Internet Archive, slskd, Inbox & ZIP."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

import httpx
from mutagen import File as MutagenFile
from yt_dlp import YoutubeDL

from app.config import Settings
from app.models import AlbumMetadata, SearchResult, StagedTrack
from app.pipeline.audio_probe import probe_audio
from app.pipeline.tagger import AUDIO_EXTENSIONS

ARCHIVE_SEARCH_URL = "https://archive.org/advancedsearch.php"


def _common_ytdlp_opts(settings: Settings) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": False,
    }
    if settings.has_cookies:
        opts["cookiefile"] = str(settings.cookies_file)
    return opts


def download_url_to_staging(
    url: str,
    staging_dir: Path,
    settings: Settings,
    log_cb: Optional[Callable[[str], None]] = None,
) -> dict[str, Any]:
    """Download URL (YouTube, YT Music, Bandcamp, SoundCloud, Archive.org) in best native audio."""
    staging_dir.mkdir(parents=True, exist_ok=True)

    def _progress_hook(d: dict[str, Any]) -> None:
        if not log_cb:
            return
        status = d.get("status")
        if status == "finished":
            filename = Path(d.get("filename", "")).name
            log_cb(f"Downloaded: {filename}")

    ydl_opts = {
        **_common_ytdlp_opts(settings),
        # Prefer best lossless or highest-quality native audio without fake-transcoding to FLAC
        "format": "bestaudio[ext=flac]/bestaudio[acodec=flac]/bestaudio/best",
        "outtmpl": str(staging_dir / "%(playlist_index,track_number|01)02d - %(title).180s.%(ext)s"),
        "writethumbnail": True,
        "writeinfojson": True,
        "noplaylist": False,
        "progress_hooks": [_progress_hook],
        "postprocessors": [
            {
                # Keep native audio container/codec (extract audio stream cleanly when source is video container)
                "key": "FFmpegExtractAudio",
                "preferredcodec": "best",
                "preferredquality": "0",
            }
        ],
    }

    if log_cb:
        cookie_note = " (using cookies.txt)" if settings.has_cookies else ""
        log_cb(f"Extracting best available audio from {url}{cookie_note}...")

    with YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)

    return info or {}


def search_ytmusic_albums(query: str, settings: Settings, limit: int = 8) -> list[SearchResult]:
    """Search YouTube / YouTube Music prioritizing full albums & playlists."""
    results: list[SearchResult] = []
    search_query = f"ytsearch{limit}:{query} full album"
    opts = {
        **_common_ytdlp_opts(settings),
        "extract_flat": True,
        "skip_download": True,
    }

    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(search_query, download=False) or {}

    for entry in info.get("entries") or []:
        if not entry:
            continue
        title = str(entry.get("title") or "Untitled")
        url = str(entry.get("url") or entry.get("webpage_url") or "")
        if url and not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={url}"
        duration = entry.get("duration") or 0
        dur_min = int(duration // 60) if duration else 0
        hint = f"YT Audio (~{dur_min} min)" if dur_min else "YT Audio / Playlist"
        results.append(
            SearchResult(
                source="ytmusic",
                title=title,
                artist=str(entry.get("uploader") or entry.get("channel") or ""),
                album=title,
                url=url,
                quality_hint=hint,
                is_lossless=False,
                thumbnail_url=str(entry.get("thumbnail") or ""),
            )
        )
    return results


async def search_archive_flac_albums(query: str, limit: int = 8) -> list[SearchResult]:
    """Query Internet Archive for free lossless FLAC albums & live soundboard recordings."""
    q = f'({query}) AND mediatype:(audio OR etree) AND format:(Flac OR "24bit Flac")'
    params = {
        "q": q,
        "fl[]": ["identifier", "title", "creator", "year", "format"],
        "rows": str(limit),
        "page": "1",
        "output": "json",
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(ARCHIVE_SEARCH_URL, params=params)
        resp.raise_for_status()
        data = resp.json()

    docs = data.get("response", {}).get("docs", [])
    results: list[SearchResult] = []
    for doc in docs:
        ident = str(doc.get("identifier") or "")
        if not ident:
            continue
        title = str(doc.get("title") or ident)
        creator = doc.get("creator") or ""
        if isinstance(creator, list):
            creator = ", ".join(str(c) for c in creator)
        results.append(
            SearchResult(
                source="archive",
                title=title,
                artist=str(creator),
                album=title,
                url=f"https://archive.org/details/{ident}",
                year=str(doc.get("year") or ""),
                quality_hint="Archive.org Lossless FLAC",
                is_lossless=True,
                thumbnail_url=f"https://archive.org/services/img/{ident}",
            )
        )
    return results


async def search_slskd_albums(query: str, settings: Settings, limit: int = 10) -> list[SearchResult]:
    """Query external slskd REST API and group complete album folders, prioritizing FLAC."""
    if not settings.slskd_configured:
        return []

    headers = {"X-API-Key": settings.slskd_api_key}
    async with httpx.AsyncClient(timeout=20.0, headers=headers) as client:
        create = await client.post(
            f"{settings.slskd_url}/api/v0/searches",
            json={"searchText": query, "filterResponses": True},
        )
        create.raise_for_status()
        search_id = create.json().get("id")
        if not search_id:
            return []

        # Poll briefly for P2P results
        for _ in range(5):
            await asyncio.sleep(1.5)
            status_resp = await client.get(f"{settings.slskd_url}/api/v0/searches/{search_id}")
            if status_resp.status_code == 200 and status_resp.json().get("isComplete"):
                break

        resp = await client.get(f"{settings.slskd_url}/api/v0/searches/{search_id}/responses")
        resp.raise_for_status()
        responses = resp.json() or []

    # Group files by (username, parent folder) to prioritize complete multi-track albums
    albums: list[SearchResult] = []
    for peer in responses:
        username = str(peer.get("username") or "")
        folders: dict[str, list[dict[str, Any]]] = {}
        for f in peer.get("files") or []:
            fname = str(f.get("filename") or "")
            ext = Path(fname.replace("\\", "/")).suffix.lower()
            if ext not in AUDIO_EXTENSIONS:
                continue
            parent = str(Path(fname.replace("\\", "/")).parent)
            folders.setdefault(parent, []).append(f)

        for folder, files in folders.items():
            if len(files) < 2:
                continue  # Prioritize complete albums over loose singles
            has_flac = any(str(x.get("filename", "")).lower().endswith(".flac") for x in files)
            folder_name = Path(folder).name or folder
            albums.append(
                SearchResult(
                    source="slskd",
                    title=folder_name,
                    artist=username,
                    album=folder_name,
                    track_count=len(files),
                    quality_hint=f"Soulseek {'FLAC' if has_flac else 'Audio'} • {len(files)} tracks",
                    is_lossless=has_flac,
                    slskd_username=username,
                    slskd_files=[{"filename": x["filename"], "size": x.get("size", 0)} for x in files],
                )
            )

    # Sort lossless + larger album folders first
    albums.sort(key=lambda a: (not a.is_lossless, -(a.track_count or 0)))
    return albums[:limit]


async def enqueue_slskd_download(
    username: str,
    files: list[dict[str, Any]],
    settings: Settings,
) -> dict[str, Any]:
    """Queue a full album download inside slskd (lands in ${DATA_ROOT}/music/inbox)."""
    if not settings.slskd_configured:
        raise RuntimeError("SLSKD_URL and SLSKD_API_KEY are not configured.")

    headers = {"X-API-Key": settings.slskd_api_key}
    async with httpx.AsyncClient(timeout=20.0, headers=headers) as client:
        resp = await client.post(
            f"{settings.slskd_url}/api/v0/transfers/downloads/{username}",
            json=files,
        )
        resp.raise_for_status()
    return {"queued": len(files), "username": username}


def extract_zip_to_staging(zip_path: Path, staging_dir: Path) -> list[Path]:
    """Safely unpack a user-uploaded album ZIP (Bandcamp/Qobuz/HDtracks) into staging_dir."""
    staging_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            # Flatten nested album directory safely & prevent Zip-Slip traversal
            base_name = Path(member.filename).name
            if not base_name or base_name.startswith("."):
                continue
            target = (staging_dir / base_name).resolve()
            if staging_dir.resolve() not in target.parents:
                continue
            with zf.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            extracted.append(target)
    return extracted


def copy_inbox_folder_to_staging(inbox_dir: Path, folder_name: str, staging_dir: Path) -> list[Path]:
    """Copy an album folder from /inbox (e.g. slskd downloads) into staging_dir."""
    source_dir = (inbox_dir / folder_name).resolve()
    if inbox_dir.resolve() not in source_dir.parents or not source_dir.is_dir():
        raise FileNotFoundError(f"Inbox folder not found: {folder_name}")

    staging_dir.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for item in source_dir.rglob("*"):
        if item.is_file():
            target = staging_dir / item.name
            shutil.copy2(item, target)
            copied.append(target)
    return copied


def list_inbox_folders(inbox_dir: Path) -> list[dict[str, Any]]:
    """List ready-to-import album folders sitting in /inbox."""
    if not inbox_dir.is_dir():
        return []
    folders: list[dict[str, Any]] = []
    for entry in sorted(inbox_dir.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        audio_files = [
            p for p in entry.rglob("*")
            if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS
        ]
        if not audio_files:
            continue
        has_flac = any(p.suffix.lower() == ".flac" for p in audio_files)
        folders.append(
            {
                "folder_name": entry.name,
                "track_count": len(audio_files),
                "is_lossless": has_flac,
                "quality_hint": "FLAC" if has_flac else audio_files[0].suffix.lstrip(".").upper(),
            }
        )
    return folders


def inspect_staged_album(
    staging_dir: Path,
    *,
    info_json: Optional[dict[str, Any]] = None,
    low_bitrate_warn_kbps: int = 192,
    hints: Optional[dict[str, str]] = None,
) -> AlbumMetadata:
    """Build an initial AlbumMetadata review payload from staged audio files & info.json."""
    hints = hints or {}
    audio_files = sorted(
        p for p in staging_dir.iterdir()
        if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS and not p.name.startswith(".")
    )

    album_artist = hints.get("album_artist", "").strip()
    album = hints.get("album", "").strip()
    year = hints.get("year", "").strip()
    genre = ""
    cover_url = ""

    if info_json:
        album_artist = album_artist or str(info_json.get("artist") or info_json.get("uploader") or info_json.get("channel") or "").strip()
        album = album or str(info_json.get("album") or info_json.get("playlist_title") or info_json.get("title") or "").strip()
        release_year = info_json.get("release_year") or str(info_json.get("upload_date") or "")[:4]
        year = year or str(release_year or "").strip()
        cover_url = str(info_json.get("thumbnail") or "")

    # Load per-track sidecar info.json if yt-dlp wrote them
    tracks: list[StagedTrack] = []
    for idx, fpath in enumerate(audio_files, start=1):
        quality = probe_audio(fpath, low_bitrate_warn_kbps=low_bitrate_warn_kbps)
        tag_title, tag_artist, tag_album, tag_album_artist, tag_year, tag_genre = _read_existing_tags(fpath)

        if not album_artist and (tag_album_artist or tag_artist):
            album_artist = tag_album_artist or tag_artist
        if not album and tag_album:
            album = tag_album
        if not year and tag_year:
            year = tag_year
        if not genre and tag_genre:
            genre = tag_genre

        clean_stem = re.sub(r"^\d{1,3}\s*[-._)]\s*", "", fpath.stem).strip()
        tracks.append(
            StagedTrack(
                filename=fpath.name,
                track_number=idx,
                disc_number=1,
                title=tag_title or clean_stem or f"Track {idx:02d}",
                artist=tag_artist or album_artist,
                duration_sec=quality.duration_sec,
                quality=quality,
            )
        )

    return AlbumMetadata(
        album_artist=album_artist or "Unknown Artist",
        album=album or staging_dir.name,
        year=year[:4] if year else "",
        genre=genre,
        total_discs=1,
        cover_url=cover_url,
        has_cover_file=(staging_dir / "cover.jpg").is_file(),
        tracks=tracks,
    )


def _read_existing_tags(file_path: Path) -> tuple[str, str, str, str, str, str]:
    try:
        audio = MutagenFile(file_path, easy=True)
        if not audio:
            return ("", "", "", "", "", "")
        def _first(key: str) -> str:
            val = audio.get(key)
            if isinstance(val, list) and val:
                return str(val[0]).strip()
            return str(val).strip() if val else ""
        return (
            _first("title"),
            _first("artist"),
            _first("album"),
            _first("albumartist"),
            _first("date")[:4],
            _first("genre"),
        )
    except Exception:
        return ("", "", "", "", "", "")


def load_first_info_json(staging_dir: Path) -> Optional[dict[str, Any]]:
    """Read the top-level yt-dlp .info.json file if present in staging_dir."""
    candidates = sorted(staging_dir.glob("*.info.json"))
    if not candidates:
        return None
    try:
        return json.loads(candidates[0].read_text(encoding="utf-8"))
    except Exception:
        return None
