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
from .checks.base import Status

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


# The only detail values `changes` compares. Raw summary text is never
# compared: it embeds run-varying text (ages, durations) and would make
# every snapshot look changed.
TRACKED = {
    "git": ("dirty", "ahead", "behind"),
    "tests": ("failed", "passed"),
    "deps": ("vulnerabilities", "outdated"),
}


@dataclass(slots=True, frozen=True)
class Change:
    repo: str
    path: str
    kind: str  # "changed" | "appeared" | "disappeared"
    before: str | None
    after: str | None
    lines: tuple[str, ...]


def _tracked(check: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for key in TRACKED.get(check.get("name", ""), ()):
        value = (check.get("details") or {}).get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, list):
            out[key] = len(value)
        elif isinstance(value, (int, float)):
            out[key] = int(value)
    return out


def _status_rank(value: str | None) -> int:
    try:
        return Status(value).rank
    except (ValueError, TypeError):
        return -1


def _diff(before: dict, after: dict) -> Change | None:
    """One Change when a shared check flipped status or moved a counter.

    Checks present on only one side are skipped (partial scans): a missing
    check is never reported as a change. Because the repo-level status is
    the worst over whatever checks ran, a set mismatch would fabricate
    "✗→✓ fixed" transitions — so the repo-level statuses are only trusted
    when lines from shared checks already establish a change. Counter keys
    missing on either side are unknown, never zero.
    """
    bchecks = {
        c["name"]: c for c in before.get("checks", []) if isinstance(c, dict) and "name" in c
    }
    lines: list[str] = []
    achecks = {
        c["name"]: c for c in after.get("checks", []) if isinstance(c, dict) and "name" in c
    }
    for name, acheck in achecks.items():
        bcheck = bchecks.get(name)
        if bcheck is None:
            continue
        if bcheck.get("status") != acheck.get("status"):
            lines.append(f"{name}: {bcheck.get('status')} → {acheck.get('status')}")
            continue
        bc, ac = _tracked(bcheck), _tracked(acheck)
        for key in TRACKED.get(name, ()):
            if key in bc and key in ac and bc[key] != ac[key]:
                lines.append(f"{name}: {bc[key]} {key} → {ac[key]} {key}")
    if not lines:
        return None
    return Change(
        repo=str(after.get("name") or before.get("name")),
        path=str(after.get("path") or before.get("path")),
        kind="changed",
        before=before.get("status"),
        after=after.get("status"),
        lines=tuple(lines),
    )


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

    def changes(self, scope: Path, cutoff: float, current: dict) -> list[Change]:
        """What moved for repos under `scope` between baseline and `current`.

        Baseline per repo = newest snapshot at or before `cutoff`; when the
        history is younger than the window, the repo's oldest snapshot stands
        in, so the first run compares against the first scan. Repos with no
        history at all are "appeared"; baseline repos missing from the fresh
        scan are "disappeared". Sorted worst transition first.
        """
        scope = Path(scope).resolve()

        def in_scope(path: str) -> bool:
            return Path(path).resolve().is_relative_to(scope)

        baselines: dict[str, tuple[float, dict]] = {}
        oldest: dict[str, tuple[float, dict]] = {}
        last_seen: dict[str, tuple[float, dict]] = {}
        for snap in self.snapshots():
            for path, entry in snap.repos.items():
                if not in_scope(path):
                    continue
                if snap.created_at <= cutoff:
                    if path not in baselines or snap.created_at > baselines[path][0]:
                        baselines[path] = (snap.created_at, entry)
                if path not in oldest or snap.created_at < oldest[path][0]:
                    oldest[path] = (snap.created_at, entry)
                if path not in last_seen or snap.created_at > last_seen[path][0]:
                    last_seen[path] = (snap.created_at, entry)

        current_repos = {
            str(e["path"]): e
            for e in current.get("repos", [])
            if isinstance(e, dict) and "path" in e and in_scope(str(e["path"]))
        }

        out: list[Change] = []
        for path, entry in current_repos.items():
            base = baselines.get(path) or oldest.get(path)
            if base is None:
                out.append(
                    Change(
                        repo=str(entry.get("name") or path),
                        path=path,
                        kind="appeared",
                        before=None,
                        after=entry.get("status"),
                        lines=("first seen now",),
                    )
                )
            else:
                diff = _diff(base[1], entry)
                if diff is not None:
                    out.append(diff)
        for path, (when, _entry) in last_seen.items():
            if path not in current_repos:
                entry = last_seen[path][1]
                age_days = (time.time() - when) / 86400
                timing = "last seen today" if age_days < 1 else f"last seen {int(age_days)}d ago"
                out.append(
                    Change(
                        repo=str(entry.get("name") or path),
                        path=path,
                        kind="disappeared",
                        before=entry.get("status"),
                        after=None,
                        lines=(timing,),
                    )
                )
        out.sort(key=lambda c: max(_status_rank(c.before), _status_rank(c.after)), reverse=True)
        return out
