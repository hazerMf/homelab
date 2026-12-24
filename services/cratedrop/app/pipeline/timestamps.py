"""Chapter and description timestamp extraction for single-file full albums."""
from __future__ import annotations

import re
from typing import Any, Optional

from app.models import TrackSplitItem

# Matches H:MM:SS, HH:MM:SS, M:SS, or MM:SS (optionally wrapped in [] or ())
_TS_CORE = r"(?:\d{1,2}:)?\d{1,2}:\d{2}"
_TS_TOKEN = rf"[\[\(]?({_TS_CORE})[\]\)]?"

# Pattern 1: Leading optional track index + timestamp + separator + title
#   e.g. "00:00 Track One", "01. 04:12 - Track Two", "[01:23:45] Track Three"
_LEADING_TS_RE = re.compile(
    rf"^\s*(?:(?:#?\d{{1,3}}[\.\)\-\:]\s*))?{_TS_TOKEN}\s*[-–—:|•\.]*\s*(.+?)\s*$"
)

# Pattern 2: Leading optional track index + title + trailing timestamp
#   e.g. "1. Track Name [03:45]", "Track Name - 01:02:03", "02) Song (04:20)"
_TRAILING_TS_RE = re.compile(
    rf"^\s*(?:#?\d{{1,3}}[\.\)\-]\s*)?(.+?)\s*[-–—:|•]*\s*{_TS_TOKEN}\s*$"
)

# Strip stray leading numbering like "01 - " or "1. " left inside a parsed title
_LEADING_NUM_RE = re.compile(r"^\s*\d{1,3}\s*[\.\)\-–—]\s+")


def parse_timestamp(ts: str) -> float:
    """Convert 'MM:SS' or 'HH:MM:SS' into seconds."""
    cleaned = ts.strip().strip("[]()")
    parts = [int(p) for p in cleaned.split(":")]
    if len(parts) == 2:
        minutes, seconds = parts
        return float(minutes * 60 + seconds)
    if len(parts) == 3:
        hours, minutes, seconds = parts
        return float(hours * 3600 + minutes * 60 + seconds)
    raise ValueError(f"Unsupported timestamp format: {ts!r}")


def format_timestamp(seconds: float) -> str:
    """Format seconds into 'MM:SS' or 'H:MM:SS'."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _clean_title(raw: str) -> str:
    title = raw.strip().strip("-–—:|•").strip()
    title = _LEADING_NUM_RE.sub("", title).strip()
    return title


def extract_from_chapters(
    chapters: list[dict[str, Any]],
    total_duration: Optional[float] = None,
) -> list[TrackSplitItem]:
    """Convert yt-dlp or ffprobe embedded chapters into TrackSplitItems."""
    if not chapters or len(chapters) < 2:
        return []

    items: list[TrackSplitItem] = []
    for idx, ch in enumerate(chapters, start=1):
        start = float(ch.get("start_time", ch.get("start", 0.0)))
        end_raw = ch.get("end_time", ch.get("end"))
        end = float(end_raw) if end_raw is not None else None
        title = _clean_title(str(ch.get("title") or f"Track {idx:02d}"))
        items.append(
            TrackSplitItem(
                track_number=idx,
                title=title or f"Track {idx:02d}",
                start_sec=max(0.0, start),
                end_sec=end,
            )
        )

    return _fill_end_times(items, total_duration)


def parse_description_timestamps(
    description: str,
    total_duration: Optional[float] = None,
) -> list[TrackSplitItem]:
    """Parse multi-track timestamps from a video/track description."""
    if not description:
        return []

    raw_entries: list[tuple[float, str]] = []
    for line in description.splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        match = _LEADING_TS_RE.match(stripped)
        if match:
            ts_str, title_raw = match.group(1), match.group(2)
        else:
            match = _TRAILING_TS_RE.match(stripped)
            if not match:
                continue
            title_raw, ts_str = match.group(1), match.group(2)

        try:
            sec = parse_timestamp(ts_str)
        except ValueError:
            continue

        # Ignore lines where "title" is actually another bare timestamp or URL
        title = _clean_title(title_raw)
        if not title or title.lower().startswith(("http://", "https://")):
            continue
        if re.fullmatch(_TS_CORE, title):
            continue

        raw_entries.append((sec, title))

    if len(raw_entries) < 2:
        return []

    # Sort by timestamp and deduplicate identical start times
    raw_entries.sort(key=lambda pair: pair[0])
    deduped: list[tuple[float, str]] = []
    for sec, title in raw_entries:
        if deduped and abs(deduped[-1][0] - sec) < 0.5:
            continue
        deduped.append((sec, title))

    if len(deduped) < 2:
        return []

    items = [
        TrackSplitItem(track_number=i, title=title, start_sec=sec)
        for i, (sec, title) in enumerate(deduped, start=1)
    ]
    return _fill_end_times(items, total_duration)


def detect_splits(
    info_json: Optional[dict[str, Any]] = None,
    total_duration: Optional[float] = None,
) -> list[TrackSplitItem]:
    """Inspect embedded chapters first, then fall back to description regex parsing."""
    if not info_json:
        return []

    duration = total_duration
    if duration is None and info_json.get("duration") is not None:
        duration = float(info_json["duration"])

    chapters = info_json.get("chapters") or []
    from_chapters = extract_from_chapters(chapters, total_duration=duration)
    if from_chapters:
        return from_chapters

    description = str(info_json.get("description") or "")
    return parse_description_timestamps(description, total_duration=duration)


def _fill_end_times(
    items: list[TrackSplitItem],
    total_duration: Optional[float],
) -> list[TrackSplitItem]:
    filled: list[TrackSplitItem] = []
    for i, item in enumerate(items):
        end = item.end_sec
        if end is None:
            if i + 1 < len(items):
                end = items[i + 1].start_sec
            elif total_duration is not None and total_duration > item.start_sec:
                end = total_duration
        filled.append(item.model_copy(update={"end_sec": end}))
    return filled
