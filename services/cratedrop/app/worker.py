"""Background job runner with SQLite persistence and live log updates."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

from app.config import Settings
from app.db import JobStore
from app.models import AlbumMetadata, TrackSplitItem
from app.pipeline.acquirer import (
    copy_inbox_folder_to_staging,
    download_url_to_staging,
    extract_zip_to_staging,
    inspect_staged_album,
    load_first_info_json,
)
from app.pipeline.artwork import prepare_cover_art
from app.pipeline.navidrome import move_to_library, trigger_navidrome_scan
from app.pipeline.splitter import split_master_audio
from app.pipeline.tagger import AUDIO_EXTENSIONS, sanitize_album_folder
from app.pipeline.timestamps import detect_splits


class CrateWorker:
    def __init__(self, store: JobStore, settings: Settings) -> None:
        self.store = store
        self.settings = settings

    def _log(self, job_id: str, message: str, level: str = "INFO") -> None:
        self.store.add_log(job_id, message, level=level)

    async def run_url_job(
        self,
        job_id: str,
        url: str,
        hints: Optional[dict[str, str]] = None,
    ) -> None:
        job = self.store.get_job(job_id)
        if not job:
            return
        staging_dir = Path(job["staging_dir"])
        self.store.update_job(job_id, status="acquiring", error="")
        self._log(job_id, f"Starting acquisition for URL: {url}")

        try:
            info = await asyncio.to_thread(
                download_url_to_staging,
                url,
                staging_dir,
                self.settings,
                lambda msg: self._log(job_id, msg),
            )
            await self._finalize_staging(job_id, staging_dir, info_json=info, hints=hints)
        except Exception as exc:
            self._log(job_id, f"Acquisition failed: {exc}", level="ERROR")
            self.store.update_job(job_id, status="failed", error=str(exc))

    async def run_inbox_job(self, job_id: str, folder_name: str) -> None:
        job = self.store.get_job(job_id)
        if not job:
            return
        staging_dir = Path(job["staging_dir"])
        self.store.update_job(job_id, status="acquiring", error="")
        self._log(job_id, f"Loading inbox folder '{folder_name}' into staging...")

        try:
            copied = await asyncio.to_thread(
                copy_inbox_folder_to_staging, self.settings.inbox_dir, folder_name, staging_dir
            )
            self._log(job_id, f"Copied {len(copied)} file(s) from inbox.")
            await self._finalize_staging(job_id, staging_dir, hints={"album": folder_name})
        except Exception as exc:
            self._log(job_id, f"Inbox load failed: {exc}", level="ERROR")
            self.store.update_job(job_id, status="failed", error=str(exc))

    async def run_zip_job(self, job_id: str, zip_path: Path, original_name: str) -> None:
        job = self.store.get_job(job_id)
        if not job:
            return
        staging_dir = Path(job["staging_dir"])
        self.store.update_job(job_id, status="acquiring", error="")
        self._log(job_id, f"Unpacking archive '{original_name}'...")

        try:
            extracted = await asyncio.to_thread(extract_zip_to_staging, zip_path, staging_dir)
            zip_path.unlink(missing_ok=True)
            self._log(job_id, f"Extracted {len(extracted)} file(s) from ZIP archive.")
            await self._finalize_staging(
                job_id,
                staging_dir,
                hints={"album": Path(original_name).stem},
            )
        except Exception as exc:
            zip_path.unlink(missing_ok=True)
            self._log(job_id, f"ZIP unpack failed: {exc}", level="ERROR")
            self.store.update_job(job_id, status="failed", error=str(exc))

    async def _finalize_staging(
        self,
        job_id: str,
        staging_dir: Path,
        *,
        info_json: Optional[dict[str, Any]] = None,
        hints: Optional[dict[str, str]] = None,
    ) -> None:
        info = info_json or load_first_info_json(staging_dir)
        audio_files = sorted(
            p for p in staging_dir.iterdir()
            if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS and not p.name.startswith(".")
        )
        if not audio_files:
            raise RuntimeError("No supported audio files were found after acquisition.")

        # Prepare square cover art right away so the Review Card displays a live preview
        cover_url = str((hints or {}).get("cover_url") or (info or {}).get("thumbnail") or "")
        if not cover_url and isinstance(info, dict):
            entries = info.get("entries") or []
            if entries and isinstance(entries[0], dict):
                cover_url = str(entries[0].get("thumbnail") or "")
        cover = await prepare_cover_art(
            staging_dir,
            cover_url=cover_url,
            min_size=self.settings.cover_min_size,
        )
        if cover:
            self._log(job_id, f"Prepared 1:1 square cover art ({cover.name}).")

        meta = inspect_staged_album(
            staging_dir,
            info_json=info,
            low_bitrate_warn_kbps=self.settings.low_bitrate_warn_kbps,
            hints=hints,
        )

        # Single long audio file -> check embedded chapters or description timestamps
        if len(audio_files) == 1:
            duration = meta.tracks[0].duration_sec if meta.tracks else None
            splits = detect_splits(info, total_duration=duration)
            if splits:
                self._log(
                    job_id,
                    f"Detected single-file album with {len(splits)} timestamped tracks. Ready for split review.",
                )
                self.store.update_job(
                    job_id,
                    status="needs_split",
                    master_file=audio_files[0].name,
                    splits=[s.model_dump() for s in splits],
                    metadata=meta.model_dump(),
                )
                return

        self._log(job_id, f"Staged {len(audio_files)} track(s). Ready for Subsonic metadata review.")
        self.store.update_job(
            job_id,
            status="ready_for_review",
            master_file=audio_files[0].name if len(audio_files) == 1 else "",
            metadata=meta.model_dump(),
        )

    async def run_split_job(
        self,
        job_id: str,
        tracks: list[TrackSplitItem],
        *,
        album_artist: str = "",
        album: str = "",
        year: str = "",
    ) -> dict[str, Any]:
        job = self.store.get_job(job_id)
        if not job:
            raise ValueError("Job not found")

        staging_dir = Path(job["staging_dir"])
        master_name = job.get("master_file") or ""
        master_path = staging_dir / master_name
        if not master_path.is_file():
            raise FileNotFoundError(f"Master audio file missing: {master_name}")

        self.store.update_job(job_id, status="splitting", error="")
        self._log(job_id, f"Splitting '{master_name}' into {len(tracks)} track(s)...")

        try:
            created = await asyncio.to_thread(
                split_master_audio,
                master_path,
                staging_dir,
                tracks,
                lambda msg: self._log(job_id, msg),
            )
            self._log(job_id, f"Split complete ({len(created)} tracks). Probing audio quality...")

            prev_meta = job.get("metadata") or {}
            hints = {
                "album_artist": album_artist or str(prev_meta.get("album_artist") or ""),
                "album": album or str(prev_meta.get("album") or ""),
                "year": year or str(prev_meta.get("year") or ""),
            }
            meta = inspect_staged_album(
                staging_dir,
                low_bitrate_warn_kbps=self.settings.low_bitrate_warn_kbps,
                hints=hints,
            )
            # Apply edited track titles/artists cleanly onto newly split files
            for idx, st in enumerate(meta.tracks):
                if idx < len(tracks):
                    st.title = tracks[idx].title
                    st.track_number = tracks[idx].track_number
                    if tracks[idx].artist:
                        st.artist = tracks[idx].artist

            return self.store.update_job(
                job_id,
                status="ready_for_review",
                splits=[t.model_dump() for t in tracks],
                metadata=meta.model_dump(),
            )
        except Exception as exc:
            self._log(job_id, f"Splitting failed: {exc}", level="ERROR")
            self.store.update_job(job_id, status="failed", error=str(exc))
            raise

    async def commit_to_navidrome(
        self,
        job_id: str,
        metadata: AlbumMetadata,
        *,
        cover_url_override: str = "",
        trigger_scan: bool = True,
    ) -> dict[str, Any]:
        job = self.store.get_job(job_id)
        if not job:
            raise ValueError("Job not found")

        staging_dir = Path(job["staging_dir"])
        if not staging_dir.is_dir():
            raise FileNotFoundError("Staging directory no longer exists.")

        self.store.update_job(job_id, status="importing", error="")
        self._log(job_id, f"Sanitizing Subsonic tags for '{metadata.album_artist} - {metadata.album}'...")

        try:
            # Refresh cover art if user supplied a new cover URL
            if cover_url_override.strip():
                cover = await prepare_cover_art(
                    staging_dir,
                    cover_url=cover_url_override.strip(),
                    min_size=self.settings.cover_min_size,
                )
                if cover:
                    self._log(job_id, "Updated cover.jpg from custom URL (1:1 square cropped).")
            elif not (staging_dir / "cover.jpg").is_file():
                await prepare_cover_art(
                    staging_dir,
                    cover_url=metadata.cover_url,
                    min_size=self.settings.cover_min_size,
                )

            tagged = await asyncio.to_thread(sanitize_album_folder, staging_dir, metadata)
            self._log(job_id, f"Tagged {len(tagged)} audio track(s) and cleaned junk files.")

            dest_dir = await asyncio.to_thread(
                move_to_library, staging_dir, self.settings.music_dir, metadata
            )
            self._log(job_id, f"Moved album to library: {dest_dir}")

            scan_result: dict[str, Any] = {"triggered": False}
            if trigger_scan:
                try:
                    scan_result = await trigger_navidrome_scan(self.settings)
                    if scan_result.get("triggered"):
                        self._log(job_id, "Triggered Navidrome Subsonic scan (GET /rest/startScan).")
                    else:
                        self._log(job_id, f"Navidrome scan skipped: {scan_result.get('reason')}", level="WARN")
                except Exception as scan_exc:
                    self._log(job_id, f"Navidrome scan warning: {scan_exc}", level="WARN")
                    scan_result = {"triggered": False, "error": str(scan_exc)}

            updated = self.store.update_job(
                job_id,
                status="imported",
                metadata=metadata.model_dump(),
                import_path=str(dest_dir),
            )
            return {"job": updated, "import_path": str(dest_dir), "navidrome_scan": scan_result}
        except Exception as exc:
            self._log(job_id, f"Import failed: {exc}", level="ERROR")
            self.store.update_job(job_id, status="failed", error=str(exc))
            raise
