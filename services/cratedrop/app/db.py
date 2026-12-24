"""SQLite persistence layer for CrateDrop jobs, logs, splits, and metadata."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    mode TEXT NOT NULL,
                    source_input TEXT NOT NULL,
                    status TEXT NOT NULL,
                    staging_dir TEXT NOT NULL,
                    master_file TEXT DEFAULT '',
                    splits_json TEXT DEFAULT '[]',
                    metadata_json TEXT DEFAULT '{}',
                    import_path TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS job_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    level TEXT NOT NULL,
                    message TEXT NOT NULL,
                    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_job_logs_job_id ON job_logs(job_id, id);
                """
            )

    def create_job(self, mode: str, source_input: str, staging_root: Path) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:12]
        staging_dir = staging_root / job_id
        staging_dir.mkdir(parents=True, exist_ok=True)
        now = _utc_now()

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (id, mode, source_input, status, staging_dir, created_at, updated_at)
                VALUES (?, ?, ?, 'queued', ?, ?, ?)
                """,
                (job_id, mode, source_input, str(staging_dir), now, now),
            )
        return self.get_job(job_id)  # type: ignore[return-value]

    def get_job(self, job_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return None
            return self._deserialize(dict(row))

    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._deserialize(dict(r)) for r in rows]

    def update_job(
        self,
        job_id: str,
        *,
        status: Optional[str] = None,
        master_file: Optional[str] = None,
        splits: Optional[list[dict[str, Any]]] = None,
        metadata: Optional[dict[str, Any]] = None,
        import_path: Optional[str] = None,
        error: Optional[str] = None,
    ) -> dict[str, Any]:
        fields: list[str] = ["updated_at = ?"]
        values: list[Any] = [_utc_now()]

        if status is not None:
            fields.append("status = ?")
            values.append(status)
        if master_file is not None:
            fields.append("master_file = ?")
            values.append(master_file)
        if splits is not None:
            fields.append("splits_json = ?")
            values.append(json.dumps(splits))
        if metadata is not None:
            fields.append("metadata_json = ?")
            values.append(json.dumps(metadata))
        if import_path is not None:
            fields.append("import_path = ?")
            values.append(import_path)
        if error is not None:
            fields.append("error = ?")
            values.append(error)

        values.append(job_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE jobs SET {', '.join(fields)} WHERE id = ?", values)
        return self.get_job(job_id)  # type: ignore[return-value]

    def delete_job(self, job_id: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def add_log(self, job_id: str, message: str, level: str = "INFO") -> dict[str, Any]:
        ts = _utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO job_logs (job_id, ts, level, message) VALUES (?, ?, ?, ?)",
                (job_id, ts, level.upper(), message),
            )
            log_id = cur.lastrowid
        return {"id": log_id, "job_id": job_id, "ts": ts, "level": level.upper(), "message": message}

    def get_logs(self, job_id: str, after_id: int = 0) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, job_id, ts, level, message FROM job_logs WHERE job_id = ? AND id > ? ORDER BY id ASC",
                (job_id, after_id),
            ).fetchall()
            return [dict(r) for r in rows]

    @staticmethod
    def _deserialize(raw: dict[str, Any]) -> dict[str, Any]:
        raw["splits"] = json.loads(raw.pop("splits_json") or "[]")
        raw["metadata"] = json.loads(raw.pop("metadata_json") or "{}")
        return raw
