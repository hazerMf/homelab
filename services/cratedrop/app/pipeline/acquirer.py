"""Unified acquisition engine: yt-dlp (URL/YT Music/Bandcamp/SoundCloud), Internet Archive, slskd, Inbox & ZIP."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional

import httpx
from mutagen import File as MutagenFile
from yt_dlp import YoutubeDL

try:
    from ytmusicapi import YTMusic
except ImportError:  # pragma: no cover
    YTMusic = None  # type: ignore[assignment]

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


def _clean_artist_name(raw: str) -> str:
    return re.sub(r"\s*-\s*Topic$", "", raw.strip(), flags=re.IGNORECASE).strip()


def normalize_search_query(query: str) -> str:
    """Clean user queries like 'Artist - Album' so hyphens never act as exclude operators."""
    cleaned = re.sub(r"\s*[-–—|/]+\s*", " ", query.strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or query.strip()


def _tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) >= 2]


def score_search_result(query: str, result: SearchResult) -> float:
    """Score how closely a SearchResult matches the user's query (0.0 to ~100.0)."""
    norm_q = normalize_search_query(query).lower()
    q_tokens = _tokenize(norm_q)
    if not q_tokens:
        return 50.0

    # Drop trivial filler words only if meaningful words remain
    stop = {"the", "and", "for", "with", "feat", "ft", "full", "album", "song", "ep", "lp"}
    meaningful = [t for t in q_tokens if t not in stop] or q_tokens

    title_l = result.title.lower()
    artist_l = result.artist.lower()
    album_l = result.album.lower()
    combined = f"{artist_l} {title_l} {album_l}"
    combined_tokens = set(_tokenize(combined))

    matched = sum(1 for t in meaningful if t in combined_tokens or t in combined)
    coverage = matched / len(meaningful)
    if matched == 0:
        return 0.0

    score = coverage * 60.0

    # Bonus if query matches both artist AND title/album
    artist_hit = any(t in artist_l for t in meaningful)
    title_or_album_hit = any(t in title_l or t in album_l for t in meaningful)
    if artist_hit and title_or_album_hit:
        score += 20.0

    # Exact phrase match in title, album, or "artist title"
    if norm_q in title_l or norm_q in album_l or norm_q in f"{artist_l} {title_l}" or norm_q in f"{artist_l} {album_l}":
        score += 18.0
    elif title_l and title_l == norm_q:
        score += 22.0

    # Slight preference for lossless and multi-track official albums when relevance ties
    if result.is_lossless:
        score += 8.0
    if result.kind == "album" and (result.track_count or 0) >= 2:
        score += 2.0

    return round(score, 2)


_GENERIC_SLSK_DIRS = {
    "",
    ".",
    "music",
    "flac",
    "mp3",
    "mp3s",
    "audio",
    "albums",
    "album",
    "downloads",
    "download",
    "shared",
    "share",
    "complete",
    "completed",
    "library",
    "soulseek",
    "slsk",
    "lossless",
    "rips",
    "cd",
    "vinyl",
    "web",
    "media",
    "songs",
    "tracks",
    "new",
    "misc",
}
_RELEASE_NOISE_RE = re.compile(
    r"\s*[\[\(][^\]\)]*(?:flac|mp3|320|256|v0|v2|web|cd|vinyl|24bit|16bit|24-96|24-48|16-44|lossless|hi-res|remaster(?:ed)?|deluxe|edition|explicit)[^\]\)]*[\]\)]",
    re.IGNORECASE,
)
_YEAR_PREFIX_RE = re.compile(r"^\s*[\[\(]?((?:19|20)\d{2})[\]\)]?\s*[-–—.\s]+\s*(.+)$")
_YEAR_ANY_RE = re.compile(r"[\[\(\s-]((?:19|20)\d{2})[\]\)\s-]")


def parse_slskd_folder_metadata(folder_path: str) -> tuple[str, str, str]:
    """Extract (artist, album, year) from a Soulseek directory path.

    Handles common peer folder conventions:
      - 'Music/FLAC/Nujabes/2005 - Modal Soul [FLAC]' -> ('Nujabes', 'Modal Soul', '2005')
      - 'Shared/Daft Punk - Discovery (2001) [FLAC 16-44]' -> ('Daft Punk', 'Discovery', '2001')
      - 'Audio/Radiohead/In Rainbows (2007)' -> ('Radiohead', 'In Rainbows', '2007')
    """
    normalized = folder_path.replace("\\", "/").strip("/")
    parts = [p.strip() for p in normalized.split("/") if p.strip() and not p.startswith("@@")]
    if not parts:
        return ("", "", "")

    leaf_raw = parts[-1]
    parent_raw = parts[-2] if len(parts) >= 2 else ""

    # Handle disc subfolders like 'CD1' / 'Disc 1' by stepping up one level
    if re.fullmatch(r"(?:cd|disc|disk)\s*\d+", leaf_raw, flags=re.IGNORECASE) and len(parts) >= 2:
        leaf_raw = parts[-2]
        parent_raw = parts[-3] if len(parts) >= 3 else ""

    year = ""
    y_match = _YEAR_ANY_RE.search(f" {leaf_raw} ")
    if y_match:
        year = y_match.group(1)

    leaf = _RELEASE_NOISE_RE.sub("", leaf_raw).strip()
    leaf = re.sub(r"\s*[\[\(]\s*(?:19|20)\d{2}\s*[\]\)]\s*", " ", leaf).strip()

    pref = _YEAR_PREFIX_RE.match(leaf)
    if pref:
        year = year or pref.group(1)
        leaf = pref.group(2).strip()

    artist = ""
    album = leaf

    # Case 1: 'Artist - Album' inside leaf folder name
    dash_split = re.split(r"\s+[-–—]\s+", leaf, maxsplit=1)
    if len(dash_split) == 2 and dash_split[0].strip() and dash_split[1].strip():
        artist = dash_split[0].strip()
        album = dash_split[1].strip()
    elif parent_raw and parent_raw.lower() not in _GENERIC_SLSK_DIRS:
        # Case 2: '<Artist>/<Album>' hierarchy
        artist = _RELEASE_NOISE_RE.sub("", parent_raw).strip()

    return (artist, album or leaf_raw, year)


def search_soundcloud(
    query: str,
    settings: Settings,
    limit: int = 6,
    kind: str = "all",
) -> list[SearchResult]:
    """Search SoundCloud tracks/sets via yt-dlp's native scsearch extractor."""
    clean_q = normalize_search_query(query)
    opts = {
        **_common_ytdlp_opts(settings),
        "extract_flat": True,
        "skip_download": True,
    }
    results: list[SearchResult] = []
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"scsearch{limit}:{clean_q}", download=False) or {}

    for entry in info.get("entries") or []:
        if not entry:
            continue
        url = str(entry.get("url") or entry.get("webpage_url") or "").strip()
        if not url:
            continue
        title = str(entry.get("title") or "Untitled").strip()
        uploader = _clean_artist_name(str(entry.get("uploader") or entry.get("channel") or ""))
        dur_sec = entry.get("duration") or 0
        dur_str = ""
        if dur_sec:
            mins, secs = divmod(int(dur_sec), 60)
            dur_str = f"{mins}:{secs:02d}"
        is_set = "/sets/" in url or (dur_sec and dur_sec >= 1500)
        item_kind = "album" if is_set else "song"
        if kind == "albums" and item_kind != "album":
            continue
        if kind == "songs" and item_kind != "song":
            continue

        hint = f"SoundCloud {'Set/Album' if is_set else 'Track'}" + (f" • {dur_str}" if dur_str else "")
        results.append(
            SearchResult(
                source="soundcloud",
                kind=item_kind,
                title=title,
                artist=uploader,
                album=title if is_set else f"{title} (SoundCloud)",
                url=url,
                duration=dur_str,
                track_count=None if is_set else 1,
                quality_hint=hint,
                is_lossless=False,
                thumbnail_url=str(entry.get("thumbnail") or ""),
            )
        )
    return results


def _extract_artists(artists_field: Any) -> str:
    if isinstance(artists_field, list):
        names = [
            str(a.get("name") or "").strip()
            for a in artists_field
            if isinstance(a, dict) and a.get("name")
        ]
        return _clean_artist_name(", ".join(names))
    return _clean_artist_name(str(artists_field or ""))


def _best_thumbnail(thumbnails: Any) -> str:
    if isinstance(thumbnails, list) and thumbnails:
        # Prefer largest width thumbnail
        ranked = sorted(
            (t for t in thumbnails if isinstance(t, dict) and t.get("url")),
            key=lambda t: int(t.get("width") or 0),
        )
        if ranked:
            url = str(ranked[-1]["url"])
            # Request higher-res Google/YT Music artwork when available
            url = re.sub(r"=w\d+-h\d+.*", "=w1200-h1200-l90-rj", url)
            return url
    return ""


def resolve_ytmusic_album_browse_id(browse_id: str) -> dict[str, Any]:
    """Resolve a YT Music album browseId (MPREb_...) into its official playlist URL & metadata."""
    if YTMusic is None:
        raise RuntimeError("ytmusicapi is not installed.")
    ytm = YTMusic()
    detail = ytm.get_album(browse_id) or {}
    playlist_id = str(detail.get("audioPlaylistId") or "")
    if not playlist_id:
        raise RuntimeError(f"Could not resolve playlist for album {browse_id}")
    return {
        "url": f"https://music.youtube.com/playlist?list={playlist_id}",
        "album_artist": _extract_artists(detail.get("artists")),
        "album": str(detail.get("title") or "").strip(),
        "year": str(detail.get("year") or "").strip()[:4],
        "cover_url": _best_thumbnail(detail.get("thumbnails")),
        "track_count": detail.get("trackCount") or len(detail.get("tracks") or []) or None,
    }


def search_ytmusic_albums(query: str, settings: Settings, limit: int = 8) -> list[SearchResult]:
    """Search official YouTube Music multi-track album playlists (OLAK5uy_...) via ytmusicapi."""
    clean_q = normalize_search_query(query)
    results: list[SearchResult] = []

    if YTMusic is not None:
        try:
            ytm = YTMusic()
            raw_albums = (ytm.search(clean_q, filter="albums", limit=limit) or [])[:limit]

            def _hydrate(item: dict[str, Any]) -> Optional[SearchResult]:
                browse_id = str(item.get("browseId") or "")
                playlist_id = str(item.get("playlistId") or "")
                title = str(item.get("title") or "Untitled Album").strip()
                artists = _extract_artists(item.get("artists"))
                year = str(item.get("year") or "").strip()
                track_count: Optional[int] = None
                thumb = _best_thumbnail(item.get("thumbnails"))

                if browse_id:
                    try:
                        album_detail = ytm.get_album(browse_id) or {}
                        playlist_id = str(album_detail.get("audioPlaylistId") or playlist_id or "")
                        track_count = album_detail.get("trackCount") or len(album_detail.get("tracks") or []) or None
                        year = year or str(album_detail.get("year") or "").strip()
                        artists = artists or _extract_artists(album_detail.get("artists"))
                        thumb = _best_thumbnail(album_detail.get("thumbnails")) or thumb
                    except Exception:
                        pass

                if not playlist_id:
                    return None

                url = f"https://music.youtube.com/playlist?list={playlist_id}"
                hint = (
                    f"YT Music Album • {track_count} tracks"
                    if track_count
                    else "YT Music Album"
                )
                return SearchResult(
                    source="ytmusic",
                    kind="album",
                    title=title,
                    artist=artists,
                    album=title,
                    url=url,
                    year=year[:4] if year else "",
                    track_count=track_count,
                    quality_hint=hint,
                    is_lossless=False,
                    thumbnail_url=thumb,
                    album_browse_id=browse_id,
                )

            with ThreadPoolExecutor(max_workers=min(6, max(1, len(raw_albums)))) as pool:
                for hydrated in pool.map(_hydrate, raw_albums):
                    if hydrated is not None:
                        results.append(hydrated)
        except Exception:
            results = []

    if results:
        return results

    # Fallback: yt-dlp YouTube search if ytmusicapi failed or returned no official albums
    search_query = f"ytsearch{limit}:{clean_q} full album"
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
        hint = f"YT Single Video (~{dur_min} min)" if dur_min else "YT Audio"
        results.append(
            SearchResult(
                source="ytmusic",
                kind="album",
                title=title,
                artist=_clean_artist_name(str(entry.get("uploader") or entry.get("channel") or "")),
                album=title,
                url=url,
                quality_hint=hint,
                is_lossless=False,
                thumbnail_url=str(entry.get("thumbnail") or ""),
            )
        )
    return results


def search_ytmusic_songs(query: str, settings: Settings, limit: int = 10) -> list[SearchResult]:
    """Search official individual songs on YouTube Music via ytmusicapi."""
    clean_q = normalize_search_query(query)
    results: list[SearchResult] = []

    if YTMusic is not None:
        try:
            ytm = YTMusic()
            raw_songs = (ytm.search(clean_q, filter="songs", limit=limit * 2) or [])[: limit * 2]
            seen_ids: set[str] = set()
            for item in raw_songs:
                vid = str(item.get("videoId") or "").strip()
                if not vid or vid in seen_ids:
                    continue
                seen_ids.add(vid)

                title = str(item.get("title") or "Untitled Song").strip()
                artists = _extract_artists(item.get("artists"))
                album_obj = item.get("album") if isinstance(item.get("album"), dict) else {}
                album_name = str(album_obj.get("name") or "").strip()
                album_browse_id = str(album_obj.get("id") or "").strip()
                duration = str(item.get("duration") or "").strip()
                year = str(item.get("year") or "").strip()
                thumb = _best_thumbnail(item.get("thumbnails"))

                hint = f"YT Music Song • {duration}" if duration else "YT Music Song"
                results.append(
                    SearchResult(
                        source="ytmusic",
                        kind="song",
                        title=title,
                        artist=artists,
                        album=album_name or f"{title} (Single)",
                        url=f"https://music.youtube.com/watch?v={vid}",
                        year=year[:4] if year else "",
                        duration=duration,
                        track_count=1,
                        quality_hint=hint,
                        is_lossless=False,
                        thumbnail_url=thumb,
                        album_browse_id=album_browse_id,
                    )
                )
        except Exception:
            results = []

    if results:
        return results[:limit]

    # Fallback: yt-dlp song search
    opts = {
        **_common_ytdlp_opts(settings),
        "extract_flat": True,
        "skip_download": True,
    }
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{clean_q}", download=False) or {}
    for entry in info.get("entries") or []:
        if not entry:
            continue
        title = str(entry.get("title") or "Untitled")
        url = str(entry.get("url") or entry.get("webpage_url") or "")
        if url and not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={url}"
        results.append(
            SearchResult(
                source="ytmusic",
                kind="song",
                title=title,
                artist=_clean_artist_name(str(entry.get("uploader") or entry.get("channel") or "")),
                album=f"{title} (Single)",
                url=url,
                track_count=1,
                quality_hint="YT Audio Track",
                is_lossless=False,
                thumbnail_url=str(entry.get("thumbnail") or ""),
            )
        )
    return results


async def search_archive_flac_albums(query: str, limit: int = 8) -> list[SearchResult]:
    """Query Internet Archive for free lossless FLAC albums & live soundboard recordings."""
    clean_q = normalize_search_query(query)
    q = f'({clean_q}) AND mediatype:(audio OR etree) AND format:(Flac OR "24bit Flac")'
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


async def search_slskd_albums(
    query: str,
    settings: Settings,
    limit: int = 10,
    kind: str = "all",
) -> list[SearchResult]:
    """Query external slskd REST API for complete album folders (and single tracks when kind='songs'|'all')."""
    if not settings.slskd_configured:
        return []

    clean_q = normalize_search_query(query)
    headers = {"X-API-Key": settings.slskd_api_key}
    async with httpx.AsyncClient(timeout=20.0, headers=headers) as client:
        create = await client.post(
            f"{settings.slskd_url}/api/v0/searches",
            json={"searchText": clean_q, "filterResponses": True},
        )
        create.raise_for_status()
        search_id = create.json().get("id")
        if not search_id:
            return []

        # Poll P2P results up to ~12s; exit early once complete or plenty of peers answered
        for poll_idx in range(8):
            await asyncio.sleep(1.5)
            status_resp = await client.get(f"{settings.slskd_url}/api/v0/searches/{search_id}")
            if status_resp.status_code == 200:
                st = status_resp.json() or {}
                if st.get("isComplete"):
                    break
                if poll_idx >= 2 and int(st.get("responseCount") or 0) >= 8:
                    break

        resp = await client.get(f"{settings.slskd_url}/api/v0/searches/{search_id}/responses")
        resp.raise_for_status()
        responses = resp.json() or []

    # Group files by (username, parent folder) to support both full albums and single tracks
    items: list[SearchResult] = []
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
            is_album = len(files) >= 2
            parsed_artist, parsed_album, parsed_year = parse_slskd_folder_metadata(folder)
            if kind == "albums" and not is_album:
                continue
            if kind == "songs" and is_album:
                # Offer individual matching tracks from peer folder
                for f in files[:3]:
                    fname = str(f.get("filename") or "")
                    base = re.sub(r"^\d{1,3}\s*[-._)]\s*", "", Path(fname.replace("\\", "/")).stem).strip()
                    is_flac = fname.lower().endswith(".flac")
                    items.append(
                        SearchResult(
                            source="slskd",
                            kind="song",
                            title=base or Path(fname.replace("\\", "/")).stem,
                            artist=parsed_artist,
                            album=parsed_album,
                            year=parsed_year,
                            track_count=1,
                            quality_hint=f"Soulseek {'FLAC' if is_flac else 'Audio'} Track • peer: {username}",
                            is_lossless=is_flac,
                            slskd_username=username,
                            slskd_files=[{"filename": fname, "size": f.get("size", 0)}],
                        )
                    )
                continue

            has_flac = any(str(x.get("filename", "")).lower().endswith(".flac") for x in files)
            if is_album:
                items.append(
                    SearchResult(
                        source="slskd",
                        kind="album",
                        title=parsed_album,
                        artist=parsed_artist,
                        album=parsed_album,
                        year=parsed_year,
                        track_count=len(files),
                        quality_hint=f"Soulseek {'FLAC' if has_flac else 'Audio'} • {len(files)} tracks • peer: {username}",
                        is_lossless=has_flac,
                        slskd_username=username,
                        slskd_files=[{"filename": x["filename"], "size": x.get("size", 0)} for x in files],
                    )
                )
            else:
                f = files[0]
                fname = str(f.get("filename") or "")
                base = re.sub(r"^\d{1,3}\s*[-._)]\s*", "", Path(fname.replace("\\", "/")).stem).strip()
                items.append(
                    SearchResult(
                        source="slskd",
                        kind="song",
                        title=base or Path(fname.replace("\\", "/")).stem,
                        artist=parsed_artist,
                        album=parsed_album,
                        year=parsed_year,
                        track_count=1,
                        quality_hint=f"Soulseek {'FLAC' if has_flac else 'Audio'} Track • peer: {username}",
                        is_lossless=has_flac,
                        slskd_username=username,
                        slskd_files=[{"filename": fname, "size": f.get("size", 0)}],
                    )
                )

    items.sort(key=lambda a: (not a.is_lossless, -(a.track_count or 0)))
    return items[:limit]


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

    album_artist = _clean_artist_name(hints.get("album_artist", ""))
    album = hints.get("album", "").strip()
    year = hints.get("year", "").strip()
    genre = ""
    cover_url = hints.get("cover_url", "").strip()

    if info_json:
        raw_artist = str(info_json.get("artist") or info_json.get("uploader") or info_json.get("channel") or "").strip()
        album_artist = album_artist or _clean_artist_name(raw_artist)
        album = album or str(info_json.get("album") or info_json.get("playlist_title") or info_json.get("title") or "").strip()
        release_year = info_json.get("release_year") or str(info_json.get("upload_date") or "")[:4]
        year = year or str(release_year or "").strip()
        cover_url = cover_url or str(info_json.get("thumbnail") or "")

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
