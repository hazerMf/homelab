"""Audio quality probing via ffprobe (with mutagen fallback)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from mutagen import File as MutagenFile

from app.models import AudioQuality

LOSSLESS_CODECS = {"flac", "alac", "wav", "pcm_s16le", "pcm_s24le", "pcm_s32le", "ape", "wv", "aiff"}


def _build_badge(
    codec: str,
    is_lossless: bool,
    bitrate_kbps: Optional[int],
    sample_rate_hz: Optional[int],
    bit_depth: Optional[int],
) -> str:
    label = codec.upper() if codec else "AUDIO"
    if label.startswith("PCM_"):
        label = "WAV/PCM"
    parts = [label]
    if is_lossless:
        if bit_depth:
            parts.append(f"{bit_depth}-bit")
        if sample_rate_hz:
            khz = sample_rate_hz / 1000.0
            parts.append(f"{khz:g} kHz")
        if not bit_depth and not sample_rate_hz and bitrate_kbps:
            parts.append(f"{bitrate_kbps} kbps")
    else:
        if bitrate_kbps:
            parts.append(f"{bitrate_kbps} kbps")
        elif sample_rate_hz:
            parts.append(f"{sample_rate_hz / 1000.0:g} kHz")
    return " • ".join(parts)


def probe_audio(file_path: Path, low_bitrate_warn_kbps: int = 192) -> AudioQuality:
    """Inspect real audio quality using ffprobe, falling back to mutagen."""
    if shutil.which("ffprobe"):
        quality = _probe_via_ffprobe(file_path, low_bitrate_warn_kbps)
        if quality is not None:
            return quality
    return _probe_via_mutagen(file_path, low_bitrate_warn_kbps)


def _probe_via_ffprobe(file_path: Path, low_bitrate_warn_kbps: int) -> Optional[AudioQuality]:
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        "-select_streams",
        "a:0",
        str(file_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        return None

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None

    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    stream = streams[0] if streams else {}

    codec = str(stream.get("codec_name") or file_path.suffix.lstrip(".")).lower()
    container = file_path.suffix.lstrip(".").lower()

    bit_rate_raw = stream.get("bit_rate") or fmt.get("bit_rate")
    bitrate_kbps = int(int(bit_rate_raw) / 1000) if bit_rate_raw and str(bit_rate_raw).isdigit() else None

    sr_raw = stream.get("sample_rate")
    sample_rate_hz = int(sr_raw) if sr_raw and str(sr_raw).isdigit() else None

    bd_raw = stream.get("bits_per_raw_sample") or stream.get("bits_per_sample")
    bit_depth = int(bd_raw) if bd_raw and str(bd_raw).isdigit() and int(bd_raw) > 0 else None

    dur_raw = stream.get("duration") or fmt.get("duration")
    duration_sec = float(dur_raw) if dur_raw is not None else None

    is_lossless = codec in LOSSLESS_CODECS or container in {"flac", "wav", "aiff"}
    low_warn = (not is_lossless) and (bitrate_kbps is not None) and (bitrate_kbps < low_bitrate_warn_kbps)

    return AudioQuality(
        codec=codec,
        container=container,
        bitrate_kbps=bitrate_kbps,
        sample_rate_hz=sample_rate_hz,
        bit_depth=bit_depth,
        duration_sec=duration_sec,
        is_lossless=is_lossless,
        low_bitrate_warning=low_warn,
        badge=_build_badge(codec, is_lossless, bitrate_kbps, sample_rate_hz, bit_depth),
    )


def _probe_via_mutagen(file_path: Path, low_bitrate_warn_kbps: int) -> AudioQuality:
    container = file_path.suffix.lstrip(".").lower()
    codec = container or "unknown"
    bitrate_kbps: Optional[int] = None
    sample_rate_hz: Optional[int] = None
    bit_depth: Optional[int] = None
    duration_sec: Optional[float] = None

    try:
        audio = MutagenFile(file_path)
        if audio is not None and getattr(audio, "info", None) is not None:
            info = audio.info
            if getattr(info, "bitrate", None):
                bitrate_kbps = int(info.bitrate / 1000)
            if getattr(info, "sample_rate", None):
                sample_rate_hz = int(info.sample_rate)
            if getattr(info, "bits_per_sample", None):
                bit_depth = int(info.bits_per_sample)
            if getattr(info, "length", None):
                duration_sec = float(info.length)
    except Exception:
        pass

    is_lossless = container in {"flac", "wav", "aiff"}
    low_warn = (not is_lossless) and (bitrate_kbps is not None) and (bitrate_kbps < low_bitrate_warn_kbps)

    return AudioQuality(
        codec=codec,
        container=container,
        bitrate_kbps=bitrate_kbps,
        sample_rate_hz=sample_rate_hz,
        bit_depth=bit_depth,
        duration_sec=duration_sec,
        is_lossless=is_lossless,
        low_bitrate_warning=low_warn,
        badge=_build_badge(codec, is_lossless, bitrate_kbps, sample_rate_hz, bit_depth),
    )
