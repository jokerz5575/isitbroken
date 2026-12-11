"""Scan history: one JSON snapshot per scan, repo-keyed timelines.

The `scans` table lives in the same SQLite file as the verdict cache but is
write-once (a timeline), not revalidated: verdicts answer "what is the
state", history answers "what changed".
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from .cache import default_cache_path

MAX_AGE_DAYS = 90
MAX_SCANS_PER_ROOT = 200

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    root TEXT NOT NULL,
    payload TEXT NOT NULL
)
"""


@dataclass(slots=True, frozen=True)
class Snapshot:
    created_at: float
    root: str
    repos: dict[str, dict]


class History:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_cache_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            with conn:
                conn.executescript(SCHEMA)
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def record(self, root: str, payload: dict, now: float | None = None) -> None:
        """Insert one snapshot, then enforce retention (age + per-root cap)."""
        created_at = time.time() if now is None else now
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO scans (created_at, root, payload) VALUES (?, ?, ?)",
                    (created_at, root, json.dumps(payload, default=str)),
                )
                conn.execute(
                    "DELETE FROM scans WHERE created_at < ?",
                    (created_at - MAX_AGE_DAYS * 86400,),
                )
                conn.execute(
                    "DELETE FROM scans WHERE root = ? AND id NOT IN ("
                    "SELECT id FROM scans WHERE root = ? ORDER BY id DESC LIMIT ?)",
                    (root, root, MAX_SCANS_PER_ROOT),
                )
        finally:
            conn.close()

    def snapshots(self) -> list[Snapshot]:
        """All recorded snapshots, oldest first; repos keyed by path."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT created_at, root, payload FROM scans ORDER BY id"
            ).fetchall()
        finally:
            conn.close()
        out: list[Snapshot] = []
        for created_at, root, raw in rows:
            data = json.loads(raw)
            repos = {
                entry["path"]: entry
                for entry in data.get("repos", [])
                if isinstance(entry, dict) and "path" in entry
            }
            out.append(Snapshot(created_at=created_at, root=root, repos=repos))
        return out
