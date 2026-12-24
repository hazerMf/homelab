"""Environment-driven settings for CrateDrop."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    staging_dir: Path
    music_dir: Path
    inbox_dir: Path
    cookies_file: Path
    navidrome_url: str
    navidrome_user: str
    navidrome_password: str
    slskd_url: str
    slskd_api_key: str
    cover_min_size: int
    low_bitrate_warn_kbps: int

    @property
    def db_path(self) -> Path:
        return self.data_dir / "cratedrop.db"

    @property
    def has_cookies(self) -> bool:
        return self.cookies_file.is_file() and self.cookies_file.stat().st_size > 0

    @property
    def navidrome_configured(self) -> bool:
        return bool(self.navidrome_url and self.navidrome_user and self.navidrome_password)

    @property
    def slskd_configured(self) -> bool:
        return bool(self.slskd_url and self.slskd_api_key)


def load_settings() -> Settings:
    data_dir = Path(os.getenv("CRATEDROP_DATA_DIR", "/data"))
    staging_dir = Path(os.getenv("CRATEDROP_STAGING_DIR", "/staging"))
    music_dir = Path(os.getenv("CRATEDROP_MUSIC_DIR", "/music"))
    inbox_dir = Path(os.getenv("CRATEDROP_INBOX_DIR", "/inbox"))
    cookies_file = Path(os.getenv("YTDLP_COOKIES_FILE", "/config/cookies.txt"))

    return Settings(
        data_dir=data_dir,
        staging_dir=staging_dir,
        music_dir=music_dir,
        inbox_dir=inbox_dir,
        cookies_file=cookies_file,
        navidrome_url=os.getenv("NAVIDROME_URL", "").rstrip("/"),
        navidrome_user=os.getenv("NAVIDROME_USER", ""),
        navidrome_password=os.getenv("NAVIDROME_PASSWORD", ""),
        slskd_url=os.getenv("SLSKD_URL", "").rstrip("/"),
        slskd_api_key=os.getenv("SLSKD_API_KEY", ""),
        cover_min_size=int(os.getenv("COVER_MIN_SIZE", "800")),
        low_bitrate_warn_kbps=int(os.getenv("LOW_BITRATE_WARN_KBPS", "192")),
    )
