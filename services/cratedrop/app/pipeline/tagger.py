"""Subsonic-safe audio tag sanitizer & junk cleaner powered by mutagen."""
from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Optional

from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC,
    ID3,
    ID3NoHeaderError,
    TALB,
    TCON,
    TDRC,
    TIT2,
    TPE1,
    TPE2,
    TPOS,
    TRCK,
)
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from app.models import AlbumMetadata, StagedTrack

AUDIO_EXTENSIONS = {".flac", ".mp3", ".m4a", ".mp4", ".opus", ".ogg"}

JUNK_EXTENSIONS = {
    ".nfo",
    ".url",
    ".txt",
    ".webp",
    ".part",
    ".ytdl",
    ".m3u",
    ".m3u8",
    ".sfv",
    ".log",
    ".cue",
    ".bak",
    ".json",
    ".png",
    ".jpeg",
}
JUNK_FILENAMES = {"thumbs.db", ".ds_store", "desktop.ini"}

# Matches "Main Artist feat. Guest" or "Main Artist ft. Guest" in track artist field
_FEAT_IN_ARTIST_RE = re.compile(
    r"^(?P<main>.+?)\s+(?:feat\.?|ft\.?|featuring)\s+(?P<guests>.+)$",
    re.IGNORECASE,
)
# Matches existing "(feat. ...)" or "[ft. ...]" in track title so we never duplicate it
_FEAT_IN_TITLE_RE = re.compile(r"[\(\[]\s*(?:feat\.?|ft\.?|featuring)\b", re.IGNORECASE)


def normalize_featured_artist(
    album_artist: str,
    track_artist: str,
    title: str,
) -> tuple[str, str]:
    """Lock AlbumArtist consistency by moving featured artists into Title.

    Examples:
        album_artist="Daft Punk", track_artist="Daft Punk feat. Pharrell", title="Get Lucky"
        -> ("Daft Punk", "Get Lucky (feat. Pharrell)")

        album_artist="Nujabes", track_artist="Shing02", title="Luv(sic)"
        -> ("Nujabes", "Luv(sic) (feat. Shing02)")
    """
    clean_album_artist = album_artist.strip() or "Unknown Artist"
    clean_track_artist = track_artist.strip()
    clean_title = title.strip()

    if not clean_track_artist or clean_track_artist.lower() == clean_album_artist.lower():
        return clean_album_artist, clean_title

    guests = ""
    match = _FEAT_IN_ARTIST_RE.match(clean_track_artist)
    if match:
        guests = match.group("guests").strip()
    elif clean_album_artist.lower() not in {"various artists", "various"}:
        # Different track artist on a single-artist album -> fold into (feat. ...)
        if clean_album_artist.lower() in clean_track_artist.lower():
            # e.g. "Artist A, Artist B" or "Artist A & Artist B"
            remainder = re.sub(
                re.escape(clean_album_artist), "", clean_track_artist, flags=re.IGNORECASE
            ).strip(" ,&xX+")
            guests = remainder
        else:
            guests = clean_track_artist

    if guests and not _FEAT_IN_TITLE_RE.search(clean_title):
        clean_title = f"{clean_title} (feat. {guests})"

    return clean_album_artist, clean_title


def write_track_tags(
    file_path: Path,
    *,
    album_artist: str,
    artist: str,
    album: str,
    title: str,
    track_number: int,
    total_tracks: int,
    disc_number: int = 1,
    total_discs: int = 1,
    year: str = "",
    genre: str = "",
    cover_bytes: Optional[bytes] = None,
) -> None:
    """Write normalized Subsonic tags across MP3 (ID3v2.4), FLAC, Opus/Ogg, and M4A."""
    ext = file_path.suffix.lower()

    if ext == ".mp3":
        _write_mp3_tags(
            file_path,
            album_artist=album_artist,
            artist=artist,
            album=album,
            title=title,
            track_number=track_number,
            total_tracks=total_tracks,
            disc_number=disc_number,
            total_discs=total_discs,
            year=year,
            genre=genre,
            cover_bytes=cover_bytes,
        )
    elif ext == ".flac":
        _write_flac_tags(
            file_path,
            album_artist=album_artist,
            artist=artist,
            album=album,
            title=title,
            track_number=track_number,
            total_tracks=total_tracks,
            disc_number=disc_number,
            total_discs=total_discs,
            year=year,
            genre=genre,
            cover_bytes=cover_bytes,
        )
    elif ext in {".m4a", ".mp4"}:
        _write_mp4_tags(
            file_path,
            album_artist=album_artist,
            artist=artist,
            album=album,
            title=title,
            track_number=track_number,
            total_tracks=total_tracks,
            disc_number=disc_number,
            total_discs=total_discs,
            year=year,
            genre=genre,
            cover_bytes=cover_bytes,
        )
    elif ext in {".opus", ".ogg"}:
        _write_ogg_tags(
            file_path,
            album_artist=album_artist,
            artist=artist,
            album=album,
            title=title,
            track_number=track_number,
            total_tracks=total_tracks,
            disc_number=disc_number,
            total_discs=total_discs,
            year=year,
            genre=genre,
            cover_bytes=cover_bytes,
        )
    else:
        raise ValueError(f"Unsupported audio format for tagging: {file_path.name}")


def _write_mp3_tags(
    file_path: Path,
    *,
    album_artist: str,
    artist: str,
    album: str,
    title: str,
    track_number: int,
    total_tracks: int,
    disc_number: int,
    total_discs: int,
    year: str,
    genre: str,
    cover_bytes: Optional[bytes],
) -> None:
    try:
        tags = ID3(file_path)
    except ID3NoHeaderError:
        tags = ID3()

    tags.delall("TPE1")
    tags.delall("TPE2")
    tags.delall("TALB")
    tags.delall("TIT2")
    tags.delall("TRCK")
    tags.delall("TPOS")
    tags.delall("TDRC")
    tags.delall("TCON")

    tags.add(TPE2(encoding=3, text=album_artist))
    tags.add(TPE1(encoding=3, text=artist))
    tags.add(TALB(encoding=3, text=album))
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TRCK(encoding=3, text=f"{track_number}/{total_tracks}"))
    tags.add(TPOS(encoding=3, text=f"{disc_number}/{total_discs}"))
    if year:
        tags.add(TDRC(encoding=3, text=year))
    if genre:
        tags.add(TCON(encoding=3, text=genre))

    if cover_bytes:
        tags.delall("APIC")
        tags.add(
            APIC(
                encoding=3,
                mime="image/jpeg",
                type=3,  # Front cover
                desc="Cover",
                data=cover_bytes,
            )
        )

    tags.save(file_path, v2_version=4)


def _write_flac_tags(
    file_path: Path,
    *,
    album_artist: str,
    artist: str,
    album: str,
    title: str,
    track_number: int,
    total_tracks: int,
    disc_number: int,
    total_discs: int,
    year: str,
    genre: str,
    cover_bytes: Optional[bytes],
) -> None:
    audio = FLAC(file_path)
    audio["albumartist"] = album_artist
    audio["artist"] = artist
    audio["album"] = album
    audio["title"] = title
    audio["tracknumber"] = f"{track_number}/{total_tracks}"
    audio["tracktotal"] = str(total_tracks)
    audio["discnumber"] = f"{disc_number}/{total_discs}"
    audio["disctotal"] = str(total_discs)
    if year:
        audio["date"] = year
    if genre:
        audio["genre"] = genre

    if cover_bytes:
        audio.clear_pictures()
        pic = Picture()
        pic.type = 3
        pic.mime = "image/jpeg"
        pic.desc = "Cover"
        pic.data = cover_bytes
        audio.add_picture(pic)

    audio.save()


def _write_mp4_tags(
    file_path: Path,
    *,
    album_artist: str,
    artist: str,
    album: str,
    title: str,
    track_number: int,
    total_tracks: int,
    disc_number: int,
    total_discs: int,
    year: str,
    genre: str,
    cover_bytes: Optional[bytes],
) -> None:
    audio = MP4(file_path)
    audio["aART"] = [album_artist]
    audio["\xa9ART"] = [artist]
    audio["\xa9alb"] = [album]
    audio["\xa9nam"] = [title]
    audio["trkn"] = [(track_number, total_tracks)]
    audio["disk"] = [(disc_number, total_discs)]
    if year:
        audio["\xa9day"] = [year]
    if genre:
        audio["\xa9gen"] = [genre]
    if cover_bytes:
        audio["covr"] = [MP4Cover(cover_bytes, imageformat=MP4Cover.FORMAT_JPEG)]
    audio.save()


def _write_ogg_tags(
    file_path: Path,
    *,
    album_artist: str,
    artist: str,
    album: str,
    title: str,
    track_number: int,
    total_tracks: int,
    disc_number: int,
    total_discs: int,
    year: str,
    genre: str,
    cover_bytes: Optional[bytes],
) -> None:
    audio = OggOpus(file_path) if file_path.suffix.lower() == ".opus" else OggVorbis(file_path)
    audio["albumartist"] = [album_artist]
    audio["artist"] = [artist]
    audio["album"] = [album]
    audio["title"] = [title]
    audio["tracknumber"] = [f"{track_number}/{total_tracks}"]
    audio["tracktotal"] = [str(total_tracks)]
    audio["discnumber"] = [f"{disc_number}/{total_discs}"]
    audio["disctotal"] = [str(total_discs)]
    if year:
        audio["date"] = [year]
    if genre:
        audio["genre"] = [genre]

    if cover_bytes:
        pic = Picture()
        pic.type = 3
        pic.mime = "image/jpeg"
        pic.desc = "Cover"
        pic.data = cover_bytes
        encoded = base64.b64encode(pic.write()).decode("ascii")
        audio["metadata_block_picture"] = [encoded]

    audio.save()


def sanitize_album_folder(staging_dir: Path, metadata: AlbumMetadata) -> list[Path]:
    """Apply Subsonic-compliant tags, rename tracks cleanly, embed cover.jpg, and remove junk."""
    cover_path = staging_dir / "cover.jpg"
    cover_bytes = cover_path.read_bytes() if cover_path.is_file() else None

    # Group tracks per disc so track totals (e.g. 1/10) are accurate per disc
    disc_counts: dict[int, int] = {}
    for tr in metadata.tracks:
        disc_counts[tr.disc_number] = disc_counts.get(tr.disc_number, 0) + 1
    total_discs = max(metadata.total_discs, max(disc_counts.keys(), default=1))

    tagged_files: list[Path] = []
    for tr in metadata.tracks:
        src = staging_dir / tr.filename
        if not src.is_file():
            continue

        locked_artist, clean_title = normalize_featured_artist(
            metadata.album_artist,
            tr.artist,
            tr.title,
        )
        total_for_disc = disc_counts.get(tr.disc_number, len(metadata.tracks))

        write_track_tags(
            src,
            album_artist=metadata.album_artist,
            artist=locked_artist,
            album=metadata.album,
            title=clean_title,
            track_number=tr.track_number,
            total_tracks=total_for_disc,
            disc_number=tr.disc_number,
            total_discs=total_discs,
            year=metadata.year,
            genre=metadata.genre,
            cover_bytes=cover_bytes,
        )

        # Normalize filename to `01 - Clean Title.ext` (or `1-01 - ...` for multi-disc)
        safe_title = re.sub(r'[\\/:*?"<>|]+', " ", clean_title).strip().strip(".")
        safe_title = re.sub(r"\s+", " ", safe_title) or f"Track {tr.track_number:02d}"
        if total_discs > 1:
            new_name = f"{tr.disc_number}-{tr.track_number:02d} - {safe_title}{src.suffix.lower()}"
        else:
            new_name = f"{tr.track_number:02d} - {safe_title}{src.suffix.lower()}"

        dst = staging_dir / new_name
        if dst != src:
            src.rename(dst)
        tagged_files.append(dst)

    cleanup_junk_files(staging_dir)
    return tagged_files


def cleanup_junk_files(staging_dir: Path) -> list[str]:
    """Strip .nfo, .url, .txt, .webp, temp files, and non-cover images from the album folder."""
    removed: list[str] = []
    for item in list(staging_dir.iterdir()):
        if item.is_dir():
            continue
        name_lower = item.name.lower()
        if name_lower == "cover.jpg":
            continue
        if item.suffix.lower() in AUDIO_EXTENSIONS:
            continue
        if (
            item.name.startswith(".")
            or name_lower in JUNK_FILENAMES
            or item.suffix.lower() in JUNK_EXTENSIONS
        ):
            item.unlink(missing_ok=True)
            removed.append(item.name)
    return removed
