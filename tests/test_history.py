from __future__ import annotations

import json
from pathlib import Path

from isitbroken.checks.base import CheckResult, Repo, RepoReport, Status
from isitbroken.history import MAX_AGE_DAYS, MAX_SCANS_PER_ROOT, History
from isitbroken.render import build_payload, render_json


def payload(*paths: str) -> dict:
    return {
        "tool": "isitbroken",
        "root": "/scan/root",
        "repos": [
            {"name": Path(p).name, "path": p, "branch": "main", "checks": []}
            for p in paths
        ],
    }


def test_record_and_snapshots_roundtrip(tmp_path):
    hist = History(tmp_path / "db.sqlite3")
    hist.record("/scan/root", payload("/scan/root/a", "/scan/root/b"))

    snaps = hist.snapshots()
    assert len(snaps) == 1
    assert snaps[0].root == "/scan/root"
    assert set(snaps[0].repos) == {"/scan/root/a", "/scan/root/b"}
    assert snaps[0].repos["/scan/root/a"]["name"] == "a"


def test_retention_drops_old_and_caps_per_root(tmp_path):
    hist = History(tmp_path / "db.sqlite3")
    base = 1_700_000_000.0
    hist.record("/old", payload("/old/r"), now=base - (MAX_AGE_DAYS + 1) * 86400)
    for i in range(MAX_SCANS_PER_ROOT + 50):
        hist.record("/busy", payload(f"/busy/r{i}"), now=base + i)

    snaps = hist.snapshots()
    assert len(snaps) == MAX_SCANS_PER_ROOT  # cap: only the newest per root
    assert all(s.root == "/busy" for s in snaps)  # age: the /old row is gone
    assert set(snaps[0].repos) == {"/busy/r50"}  # oldest survivor
    assert set(snaps[-1].repos) == {"/busy/r249"}  # newest kept


def test_payload_matches_render_json_document():
    report = RepoReport(
        repo=Repo(path=Path("/x/r"), name="r"),
        results=[CheckResult("git", Status.PASS, "clean")],
    )
    assert build_payload([report], "/x") == json.loads(
        render_json([report], root="/x")
    )


def entry(name, path, status, checks):
    return {
        "name": name,
        "path": path,
        "branch": "main",
        "status": status,
        "checks": [
            {"name": n, "status": s, "summary": summary, "details": details}
            for n, s, summary, details in checks
        ],
    }


def current_payload(*entries):
    return {"tool": "isitbroken", "root": "/code", "repos": list(entries)}


def test_status_transition_counts_as_changed(tmp_path):
    hist = History(tmp_path / "db.sqlite3")
    base = 1_700_000_000.0
    hist.record(
        "/code",
        current_payload(
            entry("vigil", "/code/vigil", "fail", [("tests", "fail", "1 failed", {"failed": 1, "passed": 0})])
        ),
        now=base,
    )
    current = current_payload(
        entry("vigil", "/code/vigil", "pass", [("tests", "pass", "1 passed", {"failed": 0, "passed": 1})])
    )
    out = hist.changes(Path("/code"), cutoff=base + 10, current=current)
    assert len(out) == 1
    assert out[0].kind == "changed"
    assert (out[0].before, out[0].after) == ("fail", "pass")
    assert out[0].lines == ("tests: fail → pass",)


def test_counter_movement_counts_as_changed(tmp_path):
    hist = History(tmp_path / "db.sqlite3")
    base = 1_700_000_000.0
    hist.record(
        "/code",
        current_payload(
            entry("vigil", "/code/vigil", "fail", [("tests", "fail", "2 failed", {"failed": 2, "passed": 10})])
        ),
        now=base,
    )
    current = current_payload(
        entry("vigil", "/code/vigil", "fail", [("tests", "fail", "12 failed", {"failed": 12, "passed": 10})])
    )
    out = hist.changes(Path("/code"), cutoff=base + 10, current=current)
    assert len(out) == 1
    assert out[0].lines == ("tests: 2 failed → 12 failed",)


def test_summary_text_drift_alone_is_not_changed(tmp_path):
    """Run-varying text (ages, durations) must not count as change — or
    every snapshot looks changed (Review Focus 2)."""
    hist = History(tmp_path / "db.sqlite3")
    base = 1_700_000_000.0
    hist.record(
        "/code",
        current_payload(
            entry("vigil", "/code/vigil", "fail", [("tests", "fail", "failed 3d ago", {"failed": 1, "duration_s": 1.0})])
        ),
        now=base,
    )
    current = current_payload(
        entry("vigil", "/code/vigil", "fail", [("tests", "fail", "failed 4d ago", {"failed": 1, "duration_s": 9.9})])
    )
    assert hist.changes(Path("/code"), cutoff=base + 10, current=current) == []


def test_appeared_and_disappeared(tmp_path):
    hist = History(tmp_path / "db.sqlite3")
    base = 1_700_000_000.0
    hist.record(
        "/code",
        current_payload(entry("old", "/code/old", "warn", [("deps", "warn", "1 outdated", {})])),
        now=base,
    )
    current = current_payload(entry("fresh", "/code/fresh", "note", [("git", "note", "dirty", {})]))
    out = hist.changes(Path("/code"), cutoff=base + 10, current=current)
    kinds = {c.repo: c for c in out}
    assert set(kinds) == {"fresh", "old"}
    assert kinds["fresh"].kind == "appeared"
    assert kinds["fresh"].after == "note"
    assert kinds["old"].kind == "disappeared"
    assert kinds["old"].before == "warn"


def test_scope_filters_repos_by_path(tmp_path):
    """History is repo-keyed: a subpath of a scanned root finds its repos —
    no ghost 'no scans' answers (Review Focus 3)."""
    hist = History(tmp_path / "db.sqlite3")
    base = 1_700_000_000.0
    hist.record(
        "/code",
        current_payload(
            entry("vigil", "/code/vigil", "fail", [("tests", "fail", "1 failed", {})]),
            entry("other", "/code/other", "fail", [("tests", "fail", "1 failed", {})]),
        ),
        now=base,
    )
    current = current_payload(
        entry("vigil", "/code/vigil", "pass", [("tests", "pass", "1 passed", {})]),
        entry("other", "/code/other", "pass", [("tests", "pass", "1 passed", {})]),
    )
    out = hist.changes(Path("/code/vigil"), cutoff=base + 10, current=current)
    assert [c.repo for c in out] == ["vigil"]


def test_partial_scan_cannot_fake_repo_status_change(tmp_path):
    """A scan missing checks must never fabricate a recovery (Critical).

    The repo-level status is the worst over whatever checks ran, so a
    scan without `tests` sees "fail → pass" out of thin air unless the
    diff also suppresses the repo-status comparison for unequal sets.
    """
    hist = History(tmp_path / "db.sqlite3")
    base = 1_700_000_000.0
    hist.record(
        "/code",
        current_payload(
            entry("vigil", "/code/vigil", "fail", [("git", "pass", "clean", {}), ("tests", "fail", "1 failed", {})])
        ),
        now=base,
    )
    current = current_payload(
        entry("vigil", "/code/vigil", "pass", [("git", "pass", "clean", {})])  # tests not run
    )
    assert hist.changes(Path("/code"), cutoff=base + 10, current=current) == []


def test_disappeared_reports_last_seen_status_and_age(tmp_path):
    """A repo that vanished while broken must read as broken (its last-seen
    state), not as whatever its oldest snapshot said."""
    hist = History(tmp_path / "db.sqlite3")
    base = 1_700_000_000.0
    hist.record(
        "/code",
        current_payload(entry("gone", "/code/gone", "pass", [("tests", "pass", "1 passed", {})])),
        now=base - 30 * 86400,
    )
    hist.record(
        "/code",
        current_payload(entry("gone", "/code/gone", "fail", [("tests", "fail", "1 failed", {})])),
        now=base - 86400,
    )
    out = hist.changes(Path("/code"), cutoff=base - 7 * 86400, current=current_payload())
    assert len(out) == 1
    assert out[0].kind == "disappeared"
    assert out[0].before == "fail"
    assert any("last seen" in line for line in out[0].lines)


def test_missing_counter_key_is_not_zero(tmp_path):
    """A run without counts (timeout, missing runner) is unknown — it must
    not read as '2 failed → 0 failed', a phantom fix."""
    hist = History(tmp_path / "db.sqlite3")
    base = 1_700_000_000.0
    hist.record(
        "/code",
        current_payload(
            entry("vigil", "/code/vigil", "fail", [("tests", "fail", "2 failed", {"failed": 2, "passed": 10})])
        ),
        now=base,
    )
    current = current_payload(
        entry("vigil", "/code/vigil", "fail", [("tests", "fail", "timed out after 60s", {"timeout": True})])
    )
    assert hist.changes(Path("/code"), cutoff=base + 10, current=current) == []


def test_scope_resolves_symlinked_paths(tmp_path):
    """Reaches through symlinked paths — a silently dropped repo is the
    Review-Focus-3 failure class (ghost answers)."""
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real, target_is_directory=True)
    hist = History(tmp_path / "db.sqlite3")
    base = 1_700_000_000.0
    hist.record(
        "/code",
        current_payload(
            entry("vigil", str(tmp_path / "link" / "vigil"), "fail", [("tests", "fail", "1 failed", {})])
        ),
        now=base,
    )
    current = current_payload(
        entry("vigil", str(tmp_path / "link" / "vigil"), "pass", [("tests", "pass", "1 passed", {})])
    )
    out = hist.changes(tmp_path / "link" / "vigil", cutoff=base + 10, current=current)
    assert [c.repo for c in out] == ["vigil"]
