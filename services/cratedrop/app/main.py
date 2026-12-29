"""CrateDrop FastAPI entrypoint: Web UI, REST API, SSE live logs, and Navidrome import."""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import AsyncGenerator

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import Settings, load_settings
from app.db import JobStore
from app.models import (
    InboxImportRequest,
    ReviewCommitRequest,
    SearchRequest,
    SlskdDownloadRequest,
    SplitSubmitRequest,
    UrlJobRequest,
    YtMusicAlbumJobRequest,
)
from app.pipeline.acquirer import (
    enqueue_slskd_download,
    list_inbox_folders,
    resolve_ytmusic_album_browse_id,
    score_search_result,
    search_archive_flac_albums,
    search_slskd_albums,
    search_ytmusic_albums,
    search_ytmusic_songs,
)
from app.pipeline.artwork import square_crop_image
from app.worker import CrateWorker

BASE_DIR = Path(__file__).resolve().parent.parent


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.staging_dir.mkdir(parents=True, exist_ok=True)

    store = JobStore(cfg.db_path)
    worker = CrateWorker(store, cfg)

    app = FastAPI(title="CrateDrop", version="1.0.0")
    templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

    app.state.settings = cfg
    app.state.store = store
    app.state.worker = worker

    @app.get("/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "navidrome_configured": cfg.navidrome_configured,
            "slskd_configured": cfg.slskd_configured,
            "cookies_loaded": cfg.has_cookies,
            "ffmpeg_available": bool(shutil.which("ffmpeg")),
        }

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "navidrome_configured": cfg.navidrome_configured,
                "slskd_configured": cfg.slskd_configured,
                "cookies_loaded": cfg.has_cookies,
            },
        )

    # --- Acquisition Endpoints ------------------------------------------------
    @app.post("/api/jobs/url")
    async def create_url_job(payload: UrlJobRequest, bg: BackgroundTasks) -> dict:
        url = payload.url.strip()
        if not url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="URL must start with http:// or https://")
        job = store.create_job(mode=payload.source_hint or "url", source_input=url, staging_root=cfg.staging_dir)
        hints = {
            "album_artist": payload.album_artist,
            "album": payload.album,
            "year": payload.year,
            "cover_url": payload.cover_url,
        }
        bg.add_task(worker.run_url_job, job["id"], url, hints)
        return job

    @app.post("/api/jobs/ytmusic-album")
    async def create_ytmusic_album_job(payload: YtMusicAlbumJobRequest, bg: BackgroundTasks) -> dict:
        try:
            resolved = await asyncio.to_thread(resolve_ytmusic_album_browse_id, payload.browse_id.strip())
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not resolve album: {exc}") from exc

        url = resolved["url"]
        job = store.create_job(mode="ytmusic", source_input=url, staging_root=cfg.staging_dir)
        hints = {
            "album_artist": payload.album_artist or resolved.get("album_artist", ""),
            "album": payload.album or resolved.get("album", ""),
            "year": payload.year or resolved.get("year", ""),
            "cover_url": payload.cover_url or resolved.get("cover_url", ""),
        }
        bg.add_task(worker.run_url_job, job["id"], url, hints)
        return job

    @app.post("/api/search")
    async def search_albums(payload: SearchRequest) -> dict:
        query = payload.query.strip()
        if not query:
            raise HTTPException(status_code=400, detail="Search query cannot be empty")

        tasks = []
        if "slskd" in payload.sources and cfg.slskd_configured:
            tasks.append(search_slskd_albums(query, cfg, kind=payload.kind))
        if "ytmusic" in payload.sources:
            if payload.kind in ("all", "albums"):
                tasks.append(asyncio.to_thread(search_ytmusic_albums, query, cfg, 6))
            if payload.kind in ("all", "songs"):
                tasks.append(asyncio.to_thread(search_ytmusic_songs, query, cfg, 8))
        if "archive" in payload.sources and payload.kind in ("all", "albums"):
            tasks.append(search_archive_flac_albums(query, 6))

        gathered = await asyncio.gather(*tasks, return_exceptions=True)
        raw_results = []
        errors = []
        for outcome in gathered:
            if isinstance(outcome, Exception):
                errors.append(str(outcome))
            else:
                raw_results.extend(outcome)

        # Deduplicate by URL (or slskd username+title) and score relevance
        seen_keys: set[str] = set()
        scored = []
        for item in raw_results:
            dedup_key = item.url or f"{item.source}:{item.slskd_username}:{item.title}"
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            item.relevance_score = score_search_result(query, item)
            scored.append(item)

        # Filter out completely unrelated noise (0% query token match) when good matches exist
        relevant = [r for r in scored if r.relevance_score > 0.0]
        final_items = relevant if relevant else scored

        # Rank primarily by relevance score (so exact matches always win), then lossless
        final_items.sort(key=lambda r: (-r.relevance_score, not r.is_lossless))

        return {
            "query": query,
            "kind": payload.kind,
            "results": [r.model_dump() for r in final_items[:16]],
            "errors": errors,
        }

    @app.post("/api/slskd/download")
    async def slskd_download(payload: SlskdDownloadRequest) -> dict:
        try:
            res = await enqueue_slskd_download(payload.username, payload.files, cfg)
            return {
                **res,
                "message": "Queued in slskd! Once finished, pick it from the Inbox tab to sanitize & import.",
            }
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/inbox")
    async def get_inbox() -> dict:
        return {"folders": list_inbox_folders(cfg.inbox_dir)}

    @app.post("/api/jobs/inbox")
    async def create_inbox_job(payload: InboxImportRequest, bg: BackgroundTasks) -> dict:
        job = store.create_job(mode="inbox", source_input=payload.folder_name, staging_root=cfg.staging_dir)
        bg.add_task(worker.run_inbox_job, job["id"], payload.folder_name)
        return job

    @app.post("/api/jobs/upload-zip")
    async def upload_zip_job(bg: BackgroundTasks, file: UploadFile = File(...)) -> dict:
        filename = file.filename or "album.zip"
        if not filename.lower().endswith(".zip"):
            raise HTTPException(status_code=400, detail="Only .zip album archives are supported.")
        job = store.create_job(mode="zip", source_input=filename, staging_root=cfg.staging_dir)
        tmp_zip = Path(job["staging_dir"]) / ".upload.zip"
        with open(tmp_zip, "wb") as out:
            shutil.copyfileobj(file.file, out)
        bg.add_task(worker.run_zip_job, job["id"], tmp_zip, filename)
        return job

    # --- Job Inspection, Live SSE Logs, Splitter & Commit ---------------------
    @app.get("/api/jobs")
    async def list_jobs() -> dict:
        return {"jobs": store.list_jobs()}

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str) -> dict:
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        job["logs"] = store.get_logs(job_id)
        return job

    @app.delete("/api/jobs/{job_id}")
    async def delete_job(job_id: str) -> dict:
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        staging_dir = Path(job["staging_dir"])
        if staging_dir.is_dir() and cfg.staging_dir.resolve() in staging_dir.resolve().parents:
            shutil.rmtree(staging_dir, ignore_errors=True)
        store.delete_job(job_id)
        return {"deleted": job_id}

    @app.get("/api/jobs/{job_id}/events")
    async def job_events(job_id: str, request: Request) -> StreamingResponse:
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")

        async def event_stream() -> AsyncGenerator[str, None]:
            last_id = 0
            last_status = ""
            while True:
                if await request.is_disconnected():
                    break
                logs = store.get_logs(job_id, after_id=last_id)
                for entry in logs:
                    last_id = entry["id"]
                    yield f"event: log\ndata: {json.dumps(entry)}\n\n"

                job = store.get_job(job_id)
                if not job:
                    break
                if job["status"] != last_status:
                    last_status = job["status"]
                    yield f"event: status\ndata: {json.dumps({'status': last_status, 'error': job['error']})}\n\n"

                if last_status in {"needs_split", "ready_for_review", "imported", "failed"} and not logs:
                    break
                await asyncio.sleep(0.75)

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.get("/api/jobs/{job_id}/cover")
    async def get_job_cover(job_id: str) -> FileResponse:
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        cover = Path(job["staging_dir"]) / "cover.jpg"
        if not cover.is_file():
            raise HTTPException(status_code=404, detail="No cover.jpg staged yet")
        return FileResponse(cover, media_type="image/jpeg")

    @app.post("/api/jobs/{job_id}/cover")
    async def upload_job_cover(job_id: str, file: UploadFile = File(...)) -> dict:
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        raw = await file.read()
        dest = Path(job["staging_dir"]) / "cover.jpg"
        square_crop_image(raw, dest, min_size=cfg.cover_min_size)
        meta = job.get("metadata") or {}
        meta["has_cover_file"] = True
        store.update_job(job_id, metadata=meta)
        return {"ok": True}

    @app.post("/api/jobs/{job_id}/split")
    async def submit_split(job_id: str, payload: SplitSubmitRequest) -> dict:
        if not payload.tracks:
            raise HTTPException(status_code=400, detail="At least one track is required to split.")
        try:
            return await worker.run_split_job(
                job_id,
                payload.tracks,
                album_artist=payload.album_artist,
                album=payload.album,
                year=payload.year,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/jobs/{job_id}/commit")
    async def commit_job(job_id: str, payload: ReviewCommitRequest) -> dict:
        try:
            return await worker.commit_to_navidrome(
                job_id,
                payload.metadata,
                cover_url_override=payload.cover_url_override,
                trigger_scan=payload.trigger_navidrome_scan,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app


app = create_app()
