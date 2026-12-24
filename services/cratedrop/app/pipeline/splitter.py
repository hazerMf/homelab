"""Zero-loss ffmpeg splitter for single-file full albums."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Optional

from app.models import TrackSplitItem

_INVALID_FS_CHARS = re.compile(r'[\\/:*?"<>|]+')


def sanitize_filename(name: str, fallback: str = "Untitled") -> str:
    cleaned = _INVALID_FS_CHARS.sub(" ", name).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or fallback


def split_master_audio(
    master_file: Path,
    output_dir: Path,
    tracks: list[TrackSplitItem],
    log_cb: Optional[Callable[[str], None]] = None,
) -> list[Path]:
    """Split a single long audio file cleanly into `01 - Track Title.ext`.

    Uses stream copy (`-c copy`) first for zero generation loss, falling back
    to high-quality re-encoding only if a container refuses stream-copy cuts.
    """
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is required to split audio files but was not found in PATH.")

    if not master_file.is_file():
        raise FileNotFoundError(f"Master audio file not found: {master_file}")

    output_dir.mkdir(parents=True, exist_ok=True)
    ext = master_file.suffix.lower() or ".m4a"
    created_files: list[Path] = []

    ordered = sorted(tracks, key=lambda t: (t.track_number, t.start_sec))
    pad_width = max(2, len(str(len(ordered))))

    for idx, track in enumerate(ordered):
        num_str = str(track.track_number).zfill(pad_width)
        safe_title = sanitize_filename(track.title, fallback=f"Track {num_str}")
        out_path = output_dir / f"{num_str} - {safe_title}{ext}"

        start_sec = max(0.0, float(track.start_sec))
        end_sec = track.end_sec
        if end_sec is None and idx + 1 < len(ordered):
            end_sec = ordered[idx + 1].start_sec

        if log_cb:
            end_label = f"{end_sec:.1f}s" if end_sec is not None else "EOF"
            log_cb(f"Splitting {out_path.name} ({start_sec:.1f}s -> {end_label})...")

        # For FLAC, `-c:a flac` is 100% bit-exact lossless AND writes accurate STREAMINFO
        # duration headers + sample-accurate cuts (whereas `-c:a copy` keeps the full master duration).
        # For lossy formats (Opus/M4A/MP3), use `-c:a copy` first for zero generation loss.
        base_cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start_sec:.3f}", "-i", str(master_file)]
        if end_sec is not None and end_sec > start_sec:
            duration = end_sec - start_sec
            base_cmd.extend(["-t", f"{duration:.3f}"])

        if ext == ".flac":
            primary_cmd = [*base_cmd, "-vn", "-c:a", "flac", str(out_path)]
        else:
            primary_cmd = [*base_cmd, "-vn", "-c:a", "copy", str(out_path)]

        proc = subprocess.run(primary_cmd, capture_output=True, text=True, check=False)

        if proc.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
            if log_cb:
                log_cb(f"Stream-copy fallback for {out_path.name}; encoding with high-quality codec...")
            codec_args = _fallback_codec_args(ext)
            fallback_cmd = [*base_cmd, "-vn", *codec_args, str(out_path)]
            proc2 = subprocess.run(fallback_cmd, capture_output=True, text=True, check=False)
            if proc2.returncode != 0 or not out_path.is_file():
                raise RuntimeError(f"ffmpeg split failed for '{out_path.name}': {proc2.stderr.strip()}")

        created_files.append(out_path)

    # Move original master file out of active album tracks so it is not imported alongside splits
    master_backup = output_dir / f".master_source{ext}.bak"
    if master_file.exists():
        master_file.rename(master_backup)

    return created_files


def _fallback_codec_args(ext: str) -> list[str]:
    if ext == ".flac":
        return ["-c:a", "flac"]
    if ext == ".opus":
        return ["-c:a", "libopus", "-b:a", "192k"]
    if ext in {".m4a", ".mp4", ".aac"}:
        return ["-c:a", "aac", "-b:a", "256k"]
    return ["-c:a", "libmp3lame", "-q:a", "0"]
