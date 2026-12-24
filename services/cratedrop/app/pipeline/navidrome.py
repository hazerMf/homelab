"""Navidrome library commit and Subsonic REST API scan trigger."""
from __future__ import annotations

import hashlib
import re
import secrets
import shutil
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings
from app.models import AlbumMetadata

_INVALID_DIR_CHARS = re.compile(r'[\\/:*?"<>|]+')


def safe_dir_segment(value: str, fallback: str) -> str:
    cleaned = _INVALID_DIR_CHARS.sub(" ", value).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or fallback


def build_library_destination(music_root: Path, metadata: AlbumMetadata) -> Path:
    """Compute `/music/<AlbumArtist>/<AlbumArtist> - <Album> (<Year>)/`."""
    artist_dir = safe_dir_segment(metadata.album_artist, "Unknown Artist")
    album_name = safe_dir_segment(metadata.album, "Unknown Album")
    year = re.sub(r"[^0-9]", "", metadata.year)[:4]

    if year:
        folder_name = f"{artist_dir} - {album_name} ({year})"
    else:
        folder_name = f"{artist_dir} - {album_name}"

    return music_root / artist_dir / folder_name


def move_to_library(staging_dir: Path, music_root: Path, metadata: AlbumMetadata) -> Path:
    """Move sanitized album tracks + cover.jpg cleanly into the Navidrome library."""
    dest_dir = build_library_destination(music_root, metadata)
    dest_dir.parent.mkdir(parents=True, exist_ok=True)

    # Avoid overwriting an existing folder silently by merging cleanly or creating unique dir
    if dest_dir.exists():
        dest_dir.mkdir(parents=True, exist_ok=True)
        for item in list(staging_dir.iterdir()):
            if item.is_file():
                target = dest_dir / item.name
                if target.exists():
                    target.unlink()
                shutil.move(str(item), str(target))
        shutil.rmtree(staging_dir, ignore_errors=True)
        return dest_dir

    shutil.move(str(staging_dir), str(dest_dir))
    return dest_dir


def build_subsonic_auth_params(username: str, password: str, salt: str | None = None) -> dict[str, str]:
    """Build Subsonic API v1.16.1 token auth params: t = md5(password + salt)."""
    use_salt = salt or secrets.token_hex(8)
    token = hashlib.md5(f"{password}{use_salt}".encode("utf-8")).hexdigest()
    return {
        "u": username,
        "t": token,
        "s": use_salt,
        "v": "1.16.1",
        "c": "CrateDrop",
        "f": "json",
    }


async def trigger_navidrome_scan(settings: Settings) -> dict[str, Any]:
    """Call `GET /rest/startScan` on Navidrome so the new album appears immediately."""
    if not settings.navidrome_configured:
        return {
            "triggered": False,
            "reason": "NAVIDROME_URL, NAVIDROME_USER, and NAVIDROME_PASSWORD are not all configured.",
        }

    url = f"{settings.navidrome_url}/rest/startScan"
    params = build_subsonic_auth_params(settings.navidrome_user, settings.navidrome_password)

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        payload = resp.json()

    subsonic = payload.get("subsonic-response", {})
    status = subsonic.get("status", "unknown")
    if status != "ok":
        err = subsonic.get("error", {})
        raise RuntimeError(f"Navidrome startScan failed: {err.get('message', payload)}")

    return {
        "triggered": True,
        "status": status,
        "scanStatus": subsonic.get("scanStatus", {}),
    }
