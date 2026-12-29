"""Shared Watchdog state-file & log bridge (synced with scripts/watchdog.sh & homelab.sh)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any


class WatchdogBridge:
    def __init__(self, state_dir: Path, env_disabled: tuple[str, ...] = ()) -> None:
        self.state_dir = state_dir
        self.env_disabled = set(env_disabled)

    def get_disabled_containers(self) -> set[str]:
        disabled = set(self.env_disabled)
        if self.state_dir.is_dir():
            for marker in self.state_dir.glob("*.disabled"):
                disabled.add(marker.stem)
        return disabled

    def mark_disabled(self, container_name: str) -> None:
        self._validate_name(container_name)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        (self.state_dir / f"{container_name}.disabled").touch()
        (self.state_dir / f"{container_name}.retries").unlink(missing_ok=True)
        (self.state_dir / f"{container_name}.alerted").unlink(missing_ok=True)

    def mark_enabled(self, container_name: str) -> None:
        self._validate_name(container_name)
        if self.state_dir.is_dir():
            (self.state_dir / f"{container_name}.disabled").unlink(missing_ok=True)
            (self.state_dir / f"{container_name}.retries").unlink(missing_ok=True)
            (self.state_dir / f"{container_name}.alerted").unlink(missing_ok=True)

    def read_recent_logs(self, limit: int = 20) -> list[str]:
        candidates = [
            self.state_dir / "watchdog.log",
            Path("/var/log/homelab-watchdog.log"),
        ]
        for path in candidates:
            if path.is_file():
                try:
                    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                    return lines[-limit:]
                except Exception:
                    continue
        return []

    def summary(self) -> dict[str, Any]:
        disabled = sorted(self.get_disabled_containers())
        return {
            "state_dir": str(self.state_dir),
            "disabled_containers": disabled,
            "disabled_count": len(disabled),
            "recent_logs": self.read_recent_logs(limit=15),
        }

    @staticmethod
    def _validate_name(name: str) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name):
            raise ValueError(f"Invalid container name: {name}")
