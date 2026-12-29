"""Pydantic data models for CrateDrop API and pipeline."""
from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


JobStatus = Literal[
    "queued",
    "acquiring",
    "needs_split",
    "splitting",
    "ready_for_review",
    "importing",
    "imported",
    "failed",
]


class AudioQuality(BaseModel):
    codec: str = "unknown"
    container: str = ""
    bitrate_kbps: Optional[int] = None
    sample_rate_hz: Optional[int] = None
    bit_depth: Optional[int] = None
    duration_sec: Optional[float] = None
    is_lossless: bool = False
    low_bitrate_warning: bool = False
    badge: str = "Unknown"


class TrackSplitItem(BaseModel):
    track_number: int = Field(ge=1)
    title: str
    start_sec: float = Field(ge=0)
    end_sec: Optional[float] = None
    artist: str = ""


class StagedTrack(BaseModel):
    filename: str
    track_number: int = Field(ge=1)
    disc_number: int = Field(default=1, ge=1)
    title: str
    artist: str = ""
    duration_sec: Optional[float] = None
    quality: AudioQuality = Field(default_factory=AudioQuality)


class AlbumMetadata(BaseModel):
    album_artist: str = "Unknown Artist"
    album: str = "Unknown Album"
    year: str = ""
    genre: str = ""
    total_discs: int = Field(default=1, ge=1)
    cover_url: str = ""
    has_cover_file: bool = False
    tracks: list[StagedTrack] = Field(default_factory=list)


class UrlJobRequest(BaseModel):
    url: str
    source_hint: str = "url"
    album_artist: str = ""
    album: str = ""
    year: str = ""
    cover_url: str = ""


class YtMusicAlbumJobRequest(BaseModel):
    browse_id: str
    album_artist: str = ""
    album: str = ""
    year: str = ""
    cover_url: str = ""


SearchSource = Literal["ytmusic", "slskd", "soundcloud", "archive"]


class SearchRequest(BaseModel):
    query: str
    kind: Literal["all", "albums", "songs"] = "all"
    sources: list[SearchSource] = Field(
        default_factory=lambda: ["slskd", "ytmusic", "soundcloud", "archive"]
    )


class SearchResult(BaseModel):
    source: SearchSource
    kind: Literal["album", "song"] = "album"
    title: str
    artist: str = ""
    album: str = ""
    url: str = ""
    year: str = ""
    duration: str = ""
    track_count: Optional[int] = None
    quality_hint: str = ""
    is_lossless: bool = False
    thumbnail_url: str = ""
    album_browse_id: str = ""
    relevance_score: float = 0.0
    slskd_username: str = ""
    slskd_files: list[dict] = Field(default_factory=list)


class SlskdDownloadRequest(BaseModel):
    username: str
    files: list[dict]
    album_artist: str = ""
    album: str = ""


class InboxImportRequest(BaseModel):
    folder_name: str


class SplitSubmitRequest(BaseModel):
    tracks: list[TrackSplitItem]
    album_artist: str = ""
    album: str = ""
    year: str = ""


class ReviewCommitRequest(BaseModel):
    metadata: AlbumMetadata
    cover_url_override: str = ""
    trigger_navidrome_scan: bool = True
