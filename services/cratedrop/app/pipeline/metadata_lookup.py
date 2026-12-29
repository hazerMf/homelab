"""MusicBrainz + Cover Art Archive metadata lookup for the Review Card."""
from __future__ import annotations

from typing import Any

import httpx

MB_SEARCH_URL = "https://musicbrainz.org/ws/2/release/"
MB_HEADERS = {
    "User-Agent": "CrateDrop/1.0 (https://github.com/homelab/cratedrop)",
    "Accept": "application/json",
}


async def lookup_musicbrainz_release(
    album_artist: str,
    album: str,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Query MusicBrainz releases and attach Cover Art Archive front cover URLs."""
    artist_q = album_artist.strip()
    album_q = album.strip()
    if not artist_q and not album_q:
        return []

    clauses: list[str] = []
    if album_q:
        clauses.append(f'release:"{album_q}"')
    if artist_q and artist_q.lower() not in {"unknown artist", "various artists"}:
        clauses.append(f'artist:"{artist_q}"')
    query = " AND ".join(clauses) if clauses else (album_q or artist_q)

    params = {"query": query, "fmt": "json", "limit": str(limit)}
    async with httpx.AsyncClient(timeout=12.0, headers=MB_HEADERS) as client:
        resp = await client.get(MB_SEARCH_URL, params=params)
        resp.raise_for_status()
        payload = resp.json()

    matches: list[dict[str, Any]] = []
    for rel in payload.get("releases") or []:
        mbid = str(rel.get("id") or "")
        if not mbid:
            continue
        credits = rel.get("artist-credit") or []
        artist_name = "".join(
            f"{c.get('name', '')}{c.get('joinphrase', '')}"
            for c in credits
            if isinstance(c, dict)
        ).strip()
        title = str(rel.get("title") or "").strip()
        year = str(rel.get("date") or "")[:4]
        track_count = sum(int(m.get("track-count") or 0) for m in (rel.get("media") or []))
        country = str(rel.get("country") or "")
        cover_url = f"https://coverartarchive.org/release/{mbid}/front-1200"

        matches.append(
            {
                "mbid": mbid,
                "album_artist": artist_name or artist_q,
                "album": title or album_q,
                "year": year,
                "track_count": track_count,
                "country": country,
                "cover_url": cover_url,
            }
        )
    return matches


async def fetch_musicbrainz_tracks(mbid: str) -> list[dict[str, Any]]:
    """Fetch the ordered tracklist for a specific MusicBrainz release MBID."""
    url = f"{MB_SEARCH_URL}{mbid}"
    params = {"inc": "recordings+artist-credits+tags", "fmt": "json"}
    async with httpx.AsyncClient(timeout=12.0, headers=MB_HEADERS) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        rel = resp.json()

    tracks: list[dict[str, Any]] = []
    for disc_idx, medium in enumerate(rel.get("media") or [], start=1):
        for tr in medium.get("tracks") or []:
            pos = int(tr.get("position") or len(tracks) + 1)
            title = str(tr.get("title") or "").strip()
            credits = tr.get("artist-credit") or []
            artist = "".join(
                f"{c.get('name', '')}{c.get('joinphrase', '')}"
                for c in credits
                if isinstance(c, dict)
            ).strip()
            tracks.append({"disc_number": disc_idx, "track_number": pos, "title": title, "artist": artist})
    return tracks
