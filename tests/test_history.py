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
