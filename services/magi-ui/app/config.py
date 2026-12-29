"""Environment configuration for MAGI-OS."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    local_domain: str
    server_ip: str
    tailscale_domain: str
    actual_port: int
    docker_socket: str
    watchdog_state_dir: Path
    watchdog_disabled_env: tuple[str, ...]
    host_appdata_path: Path
    host_data_path: Path
    pihole_url: str
    pihole_password: str
    navidrome_url: str
    navidrome_user: str
    navidrome_password: str
    cratedrop_url: str
    slskd_url: str
    slskd_api_key: str
    poll_interval_sec: float

    @property
    def pihole_configured(self) -> bool:
        return bool(self.pihole_url and self.pihole_password)

    @property
    def navidrome_configured(self) -> bool:
        return bool(self.navidrome_url and self.navidrome_user and self.navidrome_password)

    @property
    def slskd_configured(self) -> bool:
        return bool(self.slskd_url and self.slskd_api_key)


def _parse_disabled_list(raw: str) -> tuple[str, ...]:
    tokens = raw.replace(",", " ").split()
    return tuple(t.strip() for t in tokens if t.strip())


def load_settings() -> Settings:
    return Settings(
        local_domain=os.getenv("LOCAL_DOMAIN", "home.arpa").strip() or "home.arpa",
        server_ip=os.getenv("SERVER_IP", "192.168.1.50").strip() or "192.168.1.50",
        tailscale_domain=os.getenv("TAILSCALE_DOMAIN", "").strip().rstrip("/"),
        actual_port=int(os.getenv("ACTUAL_PORT", "5006")),
        docker_socket=os.getenv("DOCKER_SOCKET", "/var/run/docker.sock"),
        watchdog_state_dir=Path(os.getenv("WATCHDOG_STATE_DIR", "/watchdog/state")),
        watchdog_disabled_env=_parse_disabled_list(os.getenv("WATCHDOG_DISABLED_CONTAINERS", "")),
        host_appdata_path=Path(os.getenv("HOST_APPDATA_PATH", "/host/appdata")),
        host_data_path=Path(os.getenv("HOST_DATA_PATH", "/host/data")),
        pihole_url=os.getenv("PIHOLE_URL", "http://pihole:80").rstrip("/"),
        pihole_password=os.getenv("PIHOLE_PASSWORD", ""),
        navidrome_url=os.getenv("NAVIDROME_URL", "http://navidrome:4533").rstrip("/"),
        navidrome_user=os.getenv("NAVIDROME_USER", ""),
        navidrome_password=os.getenv("NAVIDROME_PASSWORD", ""),
        cratedrop_url=os.getenv("CRATEDROP_URL", "http://cratedrop:8000").rstrip("/"),
        slskd_url=os.getenv("SLSKD_URL", "http://slskd:5030").rstrip("/"),
        slskd_api_key=os.getenv("SLSKD_API_KEY", ""),
        poll_interval_sec=float(os.getenv("MAGI_POLL_INTERVAL_SEC", "3.0")),
    )
