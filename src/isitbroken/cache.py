"""SQLite result cache: unchanged repos skip their test suite entirely.

Key material lives in the checks (commit hash + deps mtime + worktree
fingerprint); this module only stores and retrieves verdicts.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

# test_results is a historical name: it stores every check's verdicts.
SCHEMA = """
CREATE TABLE IF NOT EXISTS test_results (
    repo TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL,
    details TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (repo, cache_key)
)
"""


def default_cache_path() -> Path:
    override = os.environ.get("ISITBROKEN_CACHE")
    if override:
        return Path(override).expanduser()
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "isitbroken" / "cache.sqlite3"


@dataclass(slots=True)
class CachedResult:
    status: str
    summary: str
    details: dict


class Cache:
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

    def get(self, repo: str, cache_key: str) -> CachedResult | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT status, summary, details FROM test_results "
                "WHERE repo = ? AND cache_key = ?",
                (repo, cache_key),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return CachedResult(status=row[0], summary=row[1], details=json.loads(row[2]))

    def put(
        self,
        repo: str,
        cache_key: str,
        status: str,
        summary: str,
        details: dict,
    ) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO test_results "
                    "(repo, cache_key, status, summary, details, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (repo, cache_key, status, summary, json.dumps(details), time.time()),
                )
        finally:
            conn.close()
