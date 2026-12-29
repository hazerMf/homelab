"""Live media telemetry collectors: Navidrome (Subsonic API), CrateDrop, and Slskd."""
from __future__ import annotations

import hashlib
import secrets
from typing import Any

import httpx

from app.config import Settings


def _subsonic_params(user: str, password: str) -> dict[str, str]:
    salt = secrets.token_hex(6)
    token = hashlib.md5(f"{password}{salt}".encode("utf-8")).hexdigest()
    return {"u": user, "t": token, "s": salt, "v": "1.16.1", "c": "MAGI-OS", "f": "json"}


async def collect_navidrome(settings: Settings) -> dict[str, Any]:
    if not settings.navidrome_url:
        return {"available": False, "configured": False}
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            ping = await client.get(f"{settings.navidrome_url}/ping")
            reachable = ping.status_code == 200
            if not reachable:
                return {"available": False, "configured": settings.navidrome_configured}

            if not settings.navidrome_configured:
                return {
                    "available": True,
                    "configured": False,
                    "recent_albums": [],
                    "now_playing": [],
                    "album_count_sample": None,
                }

            params = _subsonic_params(settings.navidrome_user, settings.navidrome_password)
            albums_resp = await client.get(
                f"{settings.navidrome_url}/rest/getAlbumList2",
                params={**params, "type": "newest", "size": "5"},
            )
            np_resp = await client.get(
                f"{settings.navidrome_url}/rest/getNowPlaying",
                params=params,
            )

            recent = []
            if albums_resp.status_code == 200:
                sr = albums_resp.json().get("subsonic-response", {})
                for alb in (sr.get("albumList2") or {}).get("album") or []:
                    recent.append(
                        {
                            "name": alb.get("name", ""),
                            "artist": alb.get("artist", ""),
                            "year": alb.get("year", ""),
                            "song_count": alb.get("songCount", 0),
                        }
                    )

            now_playing = []
            if np_resp.status_code == 200:
                sr_np = np_resp.json().get("subsonic-response", {})
                for entry in (sr_np.get("nowPlaying") or {}).get("entry") or []:
                    now_playing.append(
                        {
                            "title": entry.get("title", ""),
                            "artist": entry.get("artist", ""),
                            "album": entry.get("album", ""),
                            "username": entry.get("username", ""),
                        }
                    )

            return {
                "available": True,
                "configured": True,
                "recent_albums": recent,
                "now_playing": now_playing,
            }
    except Exception as exc:
        return {"available": False, "configured": settings.navidrome_configured, "error": str(exc)}


async def collect_cratedrop(settings: Settings) -> dict[str, Any]:
    if not settings.cratedrop_url:
        return {"available": False}
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            health = await client.get(f"{settings.cratedrop_url}/health")
            if health.status_code != 200:
                return {"available": False}
            inbox_resp = await client.get(f"{settings.cratedrop_url}/api/inbox")
            jobs_resp = await client.get(f"{settings.cratedrop_url}/api/jobs")

            inbox_folders = (inbox_resp.json().get("folders") or []) if inbox_resp.status_code == 200 else []
            jobs = (jobs_resp.json().get("jobs") or []) if jobs_resp.status_code == 200 else []
            active_jobs = [j for j in jobs if j.get("status") in {"queued", "acquiring", "splitting", "importing"}]
            review_jobs = [j for j in jobs if j.get("status") in {"needs_split", "ready_for_review"}]

            return {
                "available": True,
                "health": health.json(),
                "inbox_count": len(inbox_folders),
                "active_jobs": len(active_jobs),
                "review_pending": len(review_jobs),
                "recent_jobs": [
                    {
                        "id": j.get("id", ""),
                        "status": j.get("status", ""),
                        "title": (j.get("metadata") or {}).get("album") or j.get("source_input", ""),
                    }
                    for j in jobs[:5]
                ],
            }
    except Exception as exc:
        return {"available": False, "error": str(exc)}


async def dispatch_to_cratedrop(settings: Settings, url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(f"{settings.cratedrop_url}/api/jobs/url", json={"url": url})
        if resp.status_code >= 400:
            detail = resp.text
            try:
                detail = resp.json().get("detail", detail)
            except Exception:
                pass
            raise RuntimeError(f"CrateDrop rejected request: {detail}")
        return resp.json()


async def collect_slskd(settings: Settings) -> dict[str, Any]:
    if not settings.slskd_url:
        return {"available": False, "configured": False}
    if not settings.slskd_configured:
        return {"available": False, "configured": False}

    headers = {"X-API-Key": settings.slskd_api_key}
    try:
        async with httpx.AsyncClient(timeout=4.0, headers=headers) as client:
            app_resp = await client.get(f"{settings.slskd_url}/api/v0/application")
            if app_resp.status_code != 200:
                return {"available": False, "configured": True, "error": f"HTTP {app_resp.status_code}"}
            app_data = app_resp.json()
            server_info = app_data.get("server") or {}

            dl_resp = await client.get(f"{settings.slskd_url}/api/v0/transfers/downloads")
            active_downloads = 0
            if dl_resp.status_code == 200:
                for user_entry in dl_resp.json() or []:
                    for directory in user_entry.get("directories") or []:
                        for f in directory.get("files") or []:
                            state = str(f.get("state") or "")
                            if "InProgress" in state or "Queued" in state:
                                active_downloads += 1

            return {
                "available": True,
                "configured": True,
                "connected": bool(server_info.get("isConnected", False)),
                "logged_in": bool(server_info.get("isLoggedIn", False)),
                "active_downloads": active_downloads,
            }
    except Exception as exc:
        return {"available": False, "configured": True, "error": str(exc)}
