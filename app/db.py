"""Tiny SQLite job store."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

JSON_FIELDS = {"params", "segments", "analysis"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    status TEXT NOT NULL,          -- queued | running | draft | published | failed
    stage TEXT NOT NULL DEFAULT '',
    progress REAL NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL DEFAULT '',
    media_path TEXT NOT NULL DEFAULT '',
    duration REAL NOT NULL DEFAULT 0,
    params TEXT NOT NULL DEFAULT '{}',
    segments TEXT,
    analysis TEXT,
    blog_title TEXT NOT NULL DEFAULT '',
    blog_markdown TEXT NOT NULL DEFAULT '',
    confluence_id TEXT NOT NULL DEFAULT '',
    confluence_url TEXT NOT NULL DEFAULT ''
);
"""


class JobStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        for f in JSON_FIELDS:
            if d.get(f) is not None:
                d[f] = json.loads(d[f])
        return d

    def create(self, **fields: Any) -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        fields = {"status": "queued", **fields, "id": job_id, "created_at": now, "updated_at": now}
        cols = ", ".join(fields)
        marks = ", ".join("?" for _ in fields)
        with self._lock:
            self._conn.execute(
                f"INSERT INTO jobs ({cols}) VALUES ({marks})",
                [self._enc(k, v) for k, v in fields.items()],
            )
            self._conn.commit()
        return self.get(job_id)  # type: ignore[return-value]

    @staticmethod
    def _enc(key: str, value: Any) -> Any:
        if key in JSON_FIELDS and value is not None:
            return json.dumps(value, ensure_ascii=False)
        return value

    def update(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = time.time()
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._conn.execute(
                f"UPDATE jobs SET {sets} WHERE id = ?",
                [self._enc(k, v) for k, v in fields.items()] + [job_id],
            )
            self._conn.commit()

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._row(row)

    def list(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, created_at, updated_at, status, stage, progress, message, error, "
                "filename, duration, params, blog_title, confluence_url "
                "FROM jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row(r) for r in rows]  # type: ignore[misc]

    def delete(self, job_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            self._conn.commit()

    def unfinished(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs WHERE status IN ('queued', 'running') ORDER BY created_at"
            ).fetchall()
        return [self._row(r) for r in rows]  # type: ignore[misc]
