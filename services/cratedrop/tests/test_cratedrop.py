"""Comprehensive verification suite for CrateDrop.

Tests:
  1. Multi-format timestamp description & embedded chapter parsing.
  2. 16:9 -> 1:1 center square cropping (`cover.jpg` >= 800x800) with Pillow.
  3. Subsonic tag sanitization (`AlbumArtist` locking, featured artist moving
     into Title, TrackNumber/DiscNumber normalization, embedded cover art, and
     junk cleanup) written and read back via mutagen on generated MP3 files.
  4. Subsonic REST API salt + MD5 token auth and Navidrome library destination layout.
  5. End-to-end FastAPI workflow: ZIP upload -> staging -> cover preview ->
     Subsonic commit -> atomic move to /music -> mocked Navidrome startScan.
"""
from __future__ import annotations

import hashlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

# Ensure `services/cratedrop` is importable regardless of cwd
CRATEDROP_ROOT = Path(__file__).resolve().parent.parent
if str(CRATEDROP_ROOT) not in sys.path:
    sys.path.insert(0, str(CRATEDROP_ROOT))

from fastapi.testclient import TestClient
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.models import AlbumMetadata, StagedTrack, TrackSplitItem
from app.pipeline.artwork import square_crop_image
from app.pipeline.audio_probe import probe_audio
from app.pipeline.navidrome import build_library_destination, build_subsonic_auth_params
from app.pipeline.splitter import split_master_audio
from app.pipeline.tagger import (
    cleanup_junk_files,
    normalize_featured_artist,
    sanitize_album_folder,
)
from app.pipeline.timestamps import detect_splits, parse_description_timestamps


def create_dummy_mp3(path: Path) -> None:
    """Create a valid minimal MPEG-1 Layer III (128kbps, 44.1kHz) MP3 file."""
    # Frame header: 0xFF 0xFB 0x90 0x00 -> MPEG1, Layer III, 128kbps, 44100Hz, stereo (417 bytes/frame)
    frame = b"\xff\xfb\x90\x00" + (b"\x00" * 413)
    path.write_bytes(frame * 10)


def create_16x9_image(path: Path, width: int = 1920, height: int = 1080) -> None:
    """Generate a synthetic 16:9 test thumbnail (red bars on sides, blue square in center)."""
    img = Image.new("RGB", (width, height), color=(200, 30, 30))
    # Draw distinctive blue center square so we can verify true center-cropping
    side = min(width, height)
    left = (width - side) // 2
    for x in range(left, left + side):
        for y in range(0, side):
            if x % 64 == 0 or y % 64 == 0:
                img.putpixel((x, y), (30, 120, 240))
    img.save(path, format="PNG")


class TestTimestampParser(unittest.TestCase):
    def test_realistic_multi_format_description(self) -> None:
        description = """
        Full Album Live Rip (2005) — Remastered
        Support the artist: https://example.bandcamp.com

        Tracklist:
        00:00 Feather (Intro)
        03:15 - Ordinary Joe
        3. Reflection Eternal [08:42]
        04) Luv(sic) Part 3 (13:05)
        [01:02:10] Horizon - Finale
        """
        splits = parse_description_timestamps(description, total_duration=4100.0)
        self.assertEqual(len(splits), 5)

        self.assertEqual(splits[0].title, "Feather (Intro)")
        self.assertEqual(splits[0].start_sec, 0.0)
        self.assertEqual(splits[0].end_sec, 195.0)

        self.assertEqual(splits[1].title, "Ordinary Joe")
        self.assertEqual(splits[1].start_sec, 195.0)

        self.assertEqual(splits[2].title, "Reflection Eternal")
        self.assertEqual(splits[2].start_sec, 522.0)

        self.assertEqual(splits[3].title, "Luv(sic) Part 3")
        self.assertEqual(splits[3].start_sec, 785.0)

        self.assertEqual(splits[4].title, "Horizon - Finale")
        self.assertEqual(splits[4].start_sec, 3730.0)
        self.assertEqual(splits[4].end_sec, 4100.0)

    def test_embedded_chapters_take_priority_over_description(self) -> None:
        info = {
            "duration": 600.0,
            "chapters": [
                {"start_time": 0.0, "end_time": 300.0, "title": "Side A"},
                {"start_time": 300.0, "end_time": 600.0, "title": "Side B"},
            ],
            "description": "00:00 Wrong1\n01:00 Wrong2\n02:00 Wrong3",
        }
        splits = detect_splits(info)
        self.assertEqual([s.title for s in splits], ["Side A", "Side B"])


class TestCoverArtCropper(unittest.TestCase):
    def test_crops_16x9_to_square_cover_jpg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "thumb_16x9.png"
            dst = Path(tmp) / "cover.jpg"
            create_16x9_image(src, width=1920, height=1080)

            out = square_crop_image(src, dst, min_size=800)
            self.assertEqual(out, dst)
            self.assertTrue(dst.is_file())

            with Image.open(dst) as cropped:
                self.assertEqual(cropped.format, "JPEG")
                self.assertEqual(cropped.mode, "RGB")
                self.assertEqual(cropped.width, cropped.height)
                self.assertEqual(cropped.width, 1080)
                self.assertGreaterEqual(cropped.width, 800)

    def test_upscales_small_thumbnail_to_min_800(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "small_yt.png"
            dst = Path(tmp) / "cover.jpg"
            create_16x9_image(src, width=640, height=360)

            square_crop_image(src, dst, min_size=800)
            with Image.open(dst) as cropped:
                self.assertEqual(cropped.size, (800, 800))


class TestSubsonicTagger(unittest.TestCase):
    def test_featured_artist_moves_to_title_without_duplication(self) -> None:
        artist, title = normalize_featured_artist("Nujabes", "Nujabes feat. Cise Starr", "Feather")
        self.assertEqual(artist, "Nujabes")
        self.assertEqual(title, "Feather (feat. Cise Starr)")

        # Already contains (feat. ...) -> should not duplicate
        artist2, title2 = normalize_featured_artist("Nujabes", "Shing02", "Luv(sic) (feat. Shing02)")
        self.assertEqual(artist2, "Nujabes")
        self.assertEqual(title2, "Luv(sic) (feat. Shing02)")

    def test_write_and_read_back_subsonic_tags_and_cleanup_junk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            t1 = staging / "raw_track_a.mp3"
            t2 = staging / "raw_track_b.mp3"
            create_dummy_mp3(t1)
            create_dummy_mp3(t2)

            # Create square cover.jpg and junk files
            raw_img = staging / "thumb.webp"
            create_16x9_image(raw_img, width=1280, height=720)
            square_crop_image(raw_img, staging / "cover.jpg", min_size=800)
            (staging / "release.nfo").write_text("junk nfo", encoding="utf-8")
            (staging / "readme.txt").write_text("junk txt", encoding="utf-8")
            (staging / "site.url").write_text("junk url", encoding="utf-8")

            meta = AlbumMetadata(
                album_artist="Nujabes",
                album="Modal Soul",
                year="2005",
                genre="Instrumental Hip-Hop",
                total_discs=1,
                has_cover_file=True,
                tracks=[
                    StagedTrack(
                        filename="raw_track_a.mp3",
                        track_number=1,
                        disc_number=1,
                        title="Feather",
                        artist="Nujabes feat. Cise Starr",
                    ),
                    StagedTrack(
                        filename="raw_track_b.mp3",
                        track_number=2,
                        disc_number=1,
                        title="Reflection Eternal",
                        artist="Nujabes",
                    ),
                ],
            )

            tagged = sanitize_album_folder(staging, meta)
            self.assertEqual(len(tagged), 2)

            # Verify filenames normalized
            f1 = staging / "01 - Feather (feat. Cise Starr).mp3"
            f2 = staging / "02 - Reflection Eternal.mp3"
            self.assertTrue(f1.is_file())
            self.assertTrue(f2.is_file())

            # Verify junk removed & cover.jpg preserved
            self.assertTrue((staging / "cover.jpg").is_file())
            self.assertFalse((staging / "release.nfo").exists())
            self.assertFalse((staging / "readme.txt").exists())
            self.assertFalse((staging / "site.url").exists())
            self.assertFalse((staging / "thumb.webp").exists())

            # Read back ID3v2.4 tags with mutagen
            id3_1 = ID3(f1)
            self.assertEqual(str(id3_1["TPE2"]), "Nujabes")
            self.assertEqual(str(id3_1["TPE1"]), "Nujabes")
            self.assertEqual(str(id3_1["TALB"]), "Modal Soul")
            self.assertEqual(str(id3_1["TIT2"]), "Feather (feat. Cise Starr)")
            self.assertEqual(str(id3_1["TRCK"]), "1/2")
            self.assertEqual(str(id3_1["TPOS"]), "1/1")
            self.assertEqual(str(id3_1["TDRC"]), "2005")
            self.assertEqual(len(id3_1.getall("APIC")), 1)
            self.assertEqual(id3_1.getall("APIC")[0].mime, "image/jpeg")

            id3_2 = ID3(f2)
            self.assertEqual(str(id3_2["TPE2"]), "Nujabes")
            self.assertEqual(str(id3_2["TRCK"]), "2/2")


class TestNavidromeAndEndToEndApi(unittest.TestCase):
    def test_subsonic_auth_md5_token_and_destination_path(self) -> None:
        params = build_subsonic_auth_params("admin", "s3cr3t", salt="abc123")
        expected_token = hashlib.md5(b"s3cr3tabc123").hexdigest()
        self.assertEqual(params["u"], "admin")
        self.assertEqual(params["s"], "abc123")
        self.assertEqual(params["t"], expected_token)
        self.assertEqual(params["c"], "CrateDrop")

        dest = build_library_destination(
            Path("/music"),
            AlbumMetadata(album_artist="Daft Punk", album="Discovery", year="2001"),
        )
        self.assertEqual(dest, Path("/music/Daft Punk/Daft Punk - Discovery (2001)"))

    def test_end_to_end_zip_upload_and_navidrome_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(
                data_dir=root / "data",
                staging_dir=root / "staging",
                music_dir=root / "music",
                inbox_dir=root / "inbox",
                cookies_file=root / "config" / "cookies.txt",
                navidrome_url="http://navidrome:4533",
                navidrome_user="admin",
                navidrome_password="testpassword",
                slskd_url="",
                slskd_api_key="",
                cover_min_size=800,
                low_bitrate_warn_kbps=192,
            )
            app = create_app(settings)
            client = TestClient(app)

            # 1. Health & Web UI
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json()["status"], "ok")

            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("CrateDrop", home.text)

            # 2. Build a realistic Bandcamp-style album ZIP in memory
            buf = io.BytesIO()
            with tempfile.TemporaryDirectory() as src_tmp:
                src_dir = Path(src_tmp)
                create_dummy_mp3(src_dir / "01 - One More Time.mp3")
                create_dummy_mp3(src_dir / "02 - Aerodynamic.mp3")
                create_16x9_image(src_dir / "cover.png", width=1600, height=900)
                (src_dir / "info.nfo").write_text("junk", encoding="utf-8")

                with zipfile.ZipFile(buf, "w") as zf:
                    for item in src_dir.iterdir():
                        zf.write(item, arcname=f"Discovery/{item.name}")
            buf.seek(0)

            # 3. Upload ZIP
            upload_resp = client.post(
                "/api/jobs/upload-zip",
                files={"file": ("Daft Punk - Discovery.zip", buf.getvalue(), "application/zip")},
            )
            self.assertEqual(upload_resp.status_code, 200, upload_resp.text)
            job_id = upload_resp.json()["id"]

            # 4. Inspect staged job & cover preview
            job_resp = client.get(f"/api/jobs/{job_id}")
            self.assertEqual(job_resp.status_code, 200)
            job = job_resp.json()
            self.assertEqual(job["status"], "ready_for_review")
            self.assertEqual(len(job["metadata"]["tracks"]), 2)

            cover_resp = client.get(f"/api/jobs/{job_id}/cover")
            self.assertEqual(cover_resp.status_code, 200)
            self.assertEqual(cover_resp.headers["content-type"], "image/jpeg")

            # 5. Approve & Import to Navidrome (mocking outbound HTTP scan call)
            commit_payload = {
                "metadata": {
                    "album_artist": "Daft Punk",
                    "album": "Discovery",
                    "year": "2001",
                    "genre": "Electronic",
                    "total_discs": 1,
                    "has_cover_file": True,
                    "tracks": [
                        {
                            "filename": "01 - One More Time.mp3",
                            "track_number": 1,
                            "disc_number": 1,
                            "title": "One More Time",
                            "artist": "Daft Punk feat. Romanthony",
                        },
                        {
                            "filename": "02 - Aerodynamic.mp3",
                            "track_number": 2,
                            "disc_number": 1,
                            "title": "Aerodynamic",
                            "artist": "Daft Punk",
                        },
                    ],
                },
                "trigger_navidrome_scan": True,
            }

            with patch(
                "app.worker.trigger_navidrome_scan",
                new=AsyncMock(return_value={"triggered": True, "status": "ok"}),
            ) as mock_scan:
                commit_resp = client.post(f"/api/jobs/{job_id}/commit", json=commit_payload)
                self.assertEqual(commit_resp.status_code, 200, commit_resp.text)
                mock_scan.assert_awaited_once()

            # 6. Verify final Navidrome library directory, tags, cover.jpg, and zero junk
            final_dir = settings.music_dir / "Daft Punk" / "Daft Punk - Discovery (2001)"
            self.assertTrue(final_dir.is_dir())
            self.assertTrue((final_dir / "cover.jpg").is_file())
            self.assertFalse((final_dir / "info.nfo").exists())

            track1 = final_dir / "01 - One More Time (feat. Romanthony).mp3"
            self.assertTrue(track1.is_file())
            id3 = ID3(track1)
            self.assertEqual(str(id3["TPE2"]), "Daft Punk")
            self.assertEqual(str(id3["TRCK"]), "1/2")


class TestFfmpegSplitterAndFlacPipeline(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires ffmpeg & ffprobe in PATH")
    def test_real_ffmpeg_flac_split_probe_and_vorbis_tagging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp)
            master = staging / "full_album.flac"
            # Generate a real 6-second 16-bit 44.1kHz stereo lossless FLAC file
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=6",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    "-sample_fmt",
                    "s16",
                    str(master),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

            splits = [
                TrackSplitItem(track_number=1, title="Opening", start_sec=0.0, end_sec=3.0),
                TrackSplitItem(track_number=2, title="Closing", start_sec=3.0, end_sec=6.0),
            ]
            created = split_master_audio(master, staging, splits)
            self.assertEqual(len(created), 2)
            self.assertEqual([p.name for p in created], ["01 - Opening.flac", "02 - Closing.flac"])

            # Verify ffprobe detects lossless FLAC and ~3s duration
            q = probe_audio(created[0])
            self.assertTrue(q.is_lossless)
            self.assertEqual(q.codec, "flac")
            self.assertEqual(q.sample_rate_hz, 44100)
            self.assertIsNotNone(q.duration_sec)
            self.assertAlmostEqual(q.duration_sec or 0.0, 3.0, delta=0.5)

            # Tag with cover art and read back FLAC Vorbis comments + Picture block
            raw_img = staging / "thumb.png"
            create_16x9_image(raw_img, width=1280, height=720)
            square_crop_image(raw_img, staging / "cover.jpg", min_size=800)

            meta = AlbumMetadata(
                album_artist="Miles Davis",
                album="Kind of Blue",
                year="1959",
                genre="Jazz",
                total_discs=1,
                has_cover_file=True,
                tracks=[
                    StagedTrack(filename="01 - Opening.flac", track_number=1, disc_number=1, title="So What", artist="Miles Davis"),
                    StagedTrack(filename="02 - Closing.flac", track_number=2, disc_number=1, title="Freddie Freeloader", artist="Miles Davis feat. John Coltrane"),
                ],
            )
            sanitize_album_folder(staging, meta)

            f2 = staging / "02 - Freddie Freeloader (feat. John Coltrane).flac"
            self.assertTrue(f2.is_file())
            flac = FLAC(f2)
            self.assertEqual(flac["albumartist"], ["Miles Davis"])
            self.assertEqual(flac["title"], ["Freddie Freeloader (feat. John Coltrane)"])
            self.assertEqual(flac["tracknumber"], ["2/2"])
            self.assertEqual(flac["discnumber"], ["1/1"])
            self.assertEqual(len(flac.pictures), 1)
            self.assertEqual(flac.pictures[0].mime, "image/jpeg")


class TestAlbumSearchSources(unittest.TestCase):
    def test_ytmusic_official_album_playlist_search(self) -> None:
        from app.pipeline import acquirer

        class FakeYTMusic:
            def search(self, query: str, filter: str = "", limit: int = 8) -> list[dict]:
                assert filter == "albums"
                return [
                    {
                        "browseId": "MPREb_fake123",
                        "title": "Discovery",
                        "artists": [{"name": "Daft Punk - Topic"}],
                        "year": "2001",
                        "thumbnails": [{"url": "https://lh3.googleusercontent.com/abc=w226-h226-l90-rj", "width": 226}],
                    }
                ]

            def get_album(self, browse_id: str) -> dict:
                assert browse_id == "MPREb_fake123"
                return {
                    "audioPlaylistId": "OLAK5uy_fakealbumplaylist",
                    "trackCount": 14,
                    "year": "2001",
                }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(
                data_dir=root / "data",
                staging_dir=root / "staging",
                music_dir=root / "music",
                inbox_dir=root / "inbox",
                cookies_file=root / "cookies.txt",
                navidrome_url="",
                navidrome_user="",
                navidrome_password="",
                slskd_url="",
                slskd_api_key="",
                cover_min_size=800,
                low_bitrate_warn_kbps=192,
            )
            with patch.object(acquirer, "YTMusic", FakeYTMusic):
                results = acquirer.search_ytmusic_albums("Daft Punk Discovery", settings, limit=5)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].url, "https://music.youtube.com/playlist?list=OLAK5uy_fakealbumplaylist")
        self.assertEqual(results[0].artist, "Daft Punk")
        self.assertEqual(results[0].track_count, 14)
        self.assertEqual(results[0].year, "2001")
        self.assertIn("w1200-h1200", results[0].thumbnail_url)

    def test_ytmusic_song_search_and_relevance_scoring(self) -> None:
        from app.models import SearchResult
        from app.pipeline import acquirer

        self.assertEqual(acquirer.normalize_search_query("Nujabes - Feather"), "Nujabes Feather")

        good_song = SearchResult(
            source="ytmusic",
            kind="song",
            title="Feather (feat. Cise Starr)",
            artist="Nujabes",
            album="Modal Soul",
        )
        weak_song = SearchResult(
            source="ytmusic",
            kind="song",
            title="Feather",
            artist="Florin",
            album="Other Album",
        )
        unrelated = SearchResult(
            source="ytmusic",
            kind="album",
            title="All Eyez On Me",
            artist="2Pac",
            album="All Eyez On Me",
        )

        s_good = acquirer.score_search_result("Nujabes - Feather", good_song)
        s_weak = acquirer.score_search_result("Nujabes - Feather", weak_song)
        s_none = acquirer.score_search_result("Nujabes - Feather", unrelated)
        self.assertGreater(s_good, s_weak)
        self.assertEqual(s_none, 0.0)

        class FakeYTMusicSongs:
            def search(self, query: str, filter: str = "", limit: int = 10) -> list[dict]:
                assert filter == "songs"
                return [
                    {
                        "videoId": "0_M2JX-Olv8",
                        "title": "Feather (feat. Cise Starr & Akin Yai)",
                        "artists": [{"name": "Nujabes"}],
                        "album": {"name": "Modal Soul", "id": "MPREb_jsHyTISZ9XL"},
                        "duration": "2:56",
                        "thumbnails": [{"url": "https://yt3.googleusercontent.com/x=w120-h120-l90-rj", "width": 120}],
                    }
                ]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(
                data_dir=root / "data",
                staging_dir=root / "staging",
                music_dir=root / "music",
                inbox_dir=root / "inbox",
                cookies_file=root / "cookies.txt",
                navidrome_url="",
                navidrome_user="",
                navidrome_password="",
                slskd_url="",
                slskd_api_key="",
                cover_min_size=800,
                low_bitrate_warn_kbps=192,
            )
            with patch.object(acquirer, "YTMusic", FakeYTMusicSongs):
                songs = acquirer.search_ytmusic_songs("Nujabes - Feather", settings, limit=5)

        self.assertEqual(len(songs), 1)
        self.assertEqual(songs[0].kind, "song")
        self.assertEqual(songs[0].url, "https://music.youtube.com/watch?v=0_M2JX-Olv8")
        self.assertEqual(songs[0].album, "Modal Soul")
        self.assertEqual(songs[0].album_browse_id, "MPREb_jsHyTISZ9XL")
        self.assertEqual(songs[0].duration, "2:56")

    def test_slskd_folder_parsing_and_lossless_ranking_vs_ytmusic(self) -> None:
        from app.models import SearchResult
        from app.pipeline import acquirer

        self.assertEqual(
            acquirer.parse_slskd_folder_metadata("@@shared/FLAC/Nujabes/2005 - Modal Soul [FLAC 16-44]"),
            ("Nujabes", "Modal Soul", "2005"),
        )
        self.assertEqual(
            acquirer.parse_slskd_folder_metadata("Music/Daft Punk - Discovery (2001) [WEB FLAC]"),
            ("Daft Punk", "Discovery", "2001"),
        )
        self.assertEqual(
            acquirer.parse_slskd_folder_metadata("Audio/Radiohead/In Rainbows (2007)/CD1"),
            ("Radiohead", "In Rainbows", "2007"),
        )

        slskd_album = SearchResult(
            source="slskd",
            kind="album",
            title="Modal Soul",
            artist="Nujabes",
            album="Modal Soul",
            year="2005",
            track_count=14,
            is_lossless=True,
            slskd_username="vinylfan88",
        )
        yt_album = SearchResult(
            source="ytmusic",
            kind="album",
            title="Modal Soul",
            artist="Nujabes",
            album="Modal Soul",
            year="2005",
            track_count=14,
            is_lossless=False,
        )

        s_slskd = acquirer.score_search_result("Nujabes - Modal Soul", slskd_album)
        s_yt = acquirer.score_search_result("Nujabes - Modal Soul", yt_album)
        self.assertGreater(s_slskd, s_yt, "Lossless slskd album with parsed artist/album should outrank lossy YT Music")

    def test_soundcloud_search_and_balanced_api_search_with_musicbrainz(self) -> None:
        from app.models import SearchResult

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = Settings(
                data_dir=root / "data",
                staging_dir=root / "staging",
                music_dir=root / "music",
                inbox_dir=root / "inbox",
                cookies_file=root / "cookies.txt",
                navidrome_url="",
                navidrome_user="",
                navidrome_password="",
                slskd_url="http://slskd:5030",
                slskd_api_key="test-key",
                cover_min_size=800,
                low_bitrate_warn_kbps=192,
            )
            app = create_app(settings)
            client = TestClient(app)

            fake_slskd = [
                SearchResult(
                    source="slskd",
                    kind="album",
                    title="Discovery",
                    artist="Daft Punk",
                    album="Discovery",
                    year="2001",
                    track_count=14,
                    is_lossless=True,
                    slskd_username="peer1",
                )
            ]
            fake_yt = [
                SearchResult(
                    source="ytmusic",
                    kind="album",
                    title=f"Discovery Edition {i}",
                    artist="Daft Punk",
                    album="Discovery",
                    url=f"https://music.youtube.com/playlist?list=PL{i}",
                    track_count=14,
                    is_lossless=False,
                )
                for i in range(10)
            ]
            fake_sc = [
                SearchResult(
                    source="soundcloud",
                    kind="song",
                    title="Discovery Mix",
                    artist="Daft Punk",
                    album="Discovery (SoundCloud)",
                    url="https://soundcloud.com/daft/discovery-mix",
                    track_count=1,
                    is_lossless=False,
                )
            ]

            with (
                patch("app.main.search_slskd_albums", new=AsyncMock(return_value=fake_slskd)),
                patch("app.main.search_ytmusic_albums", return_value=fake_yt),
                patch("app.main.search_ytmusic_songs", return_value=[]),
                patch("app.main.search_soundcloud", return_value=fake_sc),
                patch("app.main.search_archive_flac_albums", new=AsyncMock(return_value=[])),
            ):
                resp = client.post(
                    "/api/search",
                    json={"query": "Daft Punk Discovery", "kind": "all", "sources": ["slskd", "ytmusic", "soundcloud", "archive"]},
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                body = resp.json()
                self.assertEqual(body["results"][0]["source"], "slskd")
                self.assertEqual(body["source_counts"]["slskd"], 1)
                self.assertEqual(body["source_counts"]["soundcloud"], 1)
                self.assertLessEqual(body["source_counts"]["ytmusic"], 8)

            fake_mb = [
                {
                    "mbid": "mbid-1234",
                    "album_artist": "Daft Punk",
                    "album": "Discovery",
                    "year": "2001",
                    "track_count": 14,
                    "country": "FR",
                    "cover_url": "https://coverartarchive.org/release/mbid-1234/front-1200",
                }
            ]
            with patch("app.main.lookup_musicbrainz_release", new=AsyncMock(return_value=fake_mb)):
                mb_resp = client.get("/api/metadata/lookup", params={"album_artist": "Daft Punk", "album": "Discovery"})
                self.assertEqual(mb_resp.status_code, 200)
                self.assertEqual(mb_resp.json()["releases"][0]["mbid"], "mbid-1234")


if __name__ == "__main__":
    unittest.main()
