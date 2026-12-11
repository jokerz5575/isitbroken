from __future__ import annotations

from pathlib import Path

from isitbroken.checks.base import CheckResult, Repo, RepoReport, Status
from isitbroken.render import _age_cell, render_table, render_why


def _report(name: str, *results: CheckResult) -> RepoReport:
    return RepoReport(repo=Repo(path=Path(f"/x/{name}"), name=name), results=list(results))


def _fleet() -> list[RepoReport]:
    return [
        _report(
            "vigil",
            CheckResult("git", Status.NOTE, "\u25cf2 stale 220d", {"age_days": 220.0, "stale": True}),
            CheckResult("tests", Status.WARN, "deps not installed (missing httpx)"),
            CheckResult("gaps", Status.NOTE, "missing: license"),
        ),
        _report(
            "healthy",
            CheckResult("git", Status.PASS, "clean", {"age_days": 0.1, "stale": False}),
            CheckResult("tests", Status.PASS, "12 passed"),
            CheckResult("gaps", Status.PASS, "complete"),
        ),
    ]


def test_narrow_terminal_uses_compact_layout(capsys):
    render_table(_fleet(), title="t", width=80)
    out = capsys.readouterr().out
    assert "FINDINGS" in out
    assert "BRANCH" not in out  # branch column is dropped when narrow
    assert "vigil" in out
    # finding summaries land in the single FINDINGS cell (later segments may be
    # ellipsis-cropped at 80 cols — full detail lives in --json / wide terms)
    assert "\u25cf2 stale 220d" in out
    assert "deps not" in out


def test_narrow_rows_do_not_explode(capsys):
    """Each repo must occupy exactly one line — no wrapped-cell row soup."""
    render_table(_fleet(), width=80)
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    # title + header + separator + 2 rows + summary = 6 (± title wrap)
    assert len(lines) <= 8
    rows_with_repo = [ln for ln in lines if "vigil" in ln or "healthy" in ln]
    assert len(rows_with_repo) == 2


def test_wide_terminal_uses_full_layout(capsys):
    render_table(_fleet(), title="t", width=170)
    out = capsys.readouterr().out
    assert "BRANCH" in out
    assert "TESTS" in out
    assert "GAPS" in out


def test_compact_clean_repo_shows_dash(capsys):
    render_table(_fleet(), width=80)
    out = capsys.readouterr().out
    healthy_row = next(ln for ln in out.splitlines() if "healthy" in ln)
    vigil_row = next(ln for ln in out.splitlines() if "vigil" in ln)
    assert "\u2014" in healthy_row  # no findings for the clean repo
    assert "\u2713 ok" in healthy_row
    assert "\u26a0 warn" in vigil_row  # tests WARN still carries the repo glyph


def test_summary_line_pluralises(capsys):
    """'1 repos' is wrong — the summary must read '1 repo' for a single repo."""
    render_table([_fleet()[1]], title="t", width=120)
    out = capsys.readouterr().out
    assert "1 repo ·" in out
    assert "1 repos" not in out


def test_summary_line_keeps_plural_for_many(capsys):
    render_table(_fleet(), title="t", width=120)
    out = capsys.readouterr().out
    assert "2 repos" in out


def test_markup_in_repo_name_is_escaped(capsys):
    report = _report(
        "[bold red]hax",
        CheckResult("git", Status.NOTE, "dirty", {"age_days": 1.0, "stale": False}),
    )
    render_table([report], width=80)
    out = capsys.readouterr().out
    assert "[bold red]hax" in out  # shown literally, not interpreted


def test_note_renders_as_info_glyph(capsys):
    render_table(
        [_report("hygiene", CheckResult("gaps", Status.NOTE, "missing: license"))],
        title="t", width=120,
    )
    out = capsys.readouterr().out
    assert "\u2139 note" in out
    assert "\u26a0 warn" not in out


def test_summary_line_counts_notes(capsys):
    render_table([_report("hygiene", CheckResult("gaps", Status.NOTE, "missing: license"))],
                 title="t", width=120)
    out = capsys.readouterr().out
    assert "1 \u2139 note" in out


def test_compact_shows_note_findings(capsys):
    """Narrow terminals must not lose visibility of notes."""
    render_table([_report("hygiene", CheckResult("gaps", Status.NOTE, "missing: license"))],
                 title="t", width=50)
    out = capsys.readouterr().out
    assert "FINDINGS" in out  # compact path must be selected (full fits in 54)
    assert "missing: license" in out


def test_compact_layout_includes_note_findings(capsys):
    """The compact FINDINGS filter must not drop notes (rank >= NOTE)."""
    report = _report(
        "a-really-quite-long-repository-name-that-forces-compact",
        CheckResult("gaps", Status.NOTE, "missing: license"),
    )
    render_table([report], title="t", width=80)
    out = capsys.readouterr().out
    assert "FINDINGS" in out  # narrow path: the full table would not fit
    assert "GAPS" not in out
    assert "missing: license" in out


def test_summary_segments_follow_status_order(capsys):
    """Summary segments appear in _ORDER: pass, note, warn, fail, error, skip."""
    render_table(
        [
            _report("fail-repo", CheckResult("tests", Status.FAIL, "2 failed")),
            _report(
                "ok-repo",
                CheckResult("git", Status.PASS, "clean", {"age_days": 0.1, "stale": False}),
            ),
            _report("skip-repo", CheckResult("deps", Status.SKIP, "no deps declared")),
            _report("warn-repo", CheckResult("tests", Status.WARN, "deps not installed")),
            _report("error-repo", CheckResult("ci", Status.ERROR, "boom")),
            _report("note-repo", CheckResult("gaps", Status.NOTE, "missing: license")),
        ],
        title="t",
        width=120,
    )
    out = capsys.readouterr().out
    summary = next(ln for ln in out.splitlines() if "6 repos" in ln)
    labels = [seg.split()[-1] for seg in summary.split(" \u00b7 ")[1:]]
    assert labels == ["ok", "note", "warn", "fail", "error", "skip"]  # _ORDER, not report order


def test_stale_age_cell_keeps_dim_cyan_markup():
    """A stale AGE cell must keep its [dim cyan] markup for rich to render."""
    stale = CheckResult(
        "git", Status.NOTE, "\u25cf2 stale 220d", {"age_days": 220.0, "stale": True}
    )
    fresh = CheckResult("git", Status.PASS, "clean", {"age_days": 0.1, "stale": False})
    assert _age_cell(stale) == "[dim cyan]220d[/]"
    assert _age_cell(fresh) == "<1d"  # fresh age stays unstyled


def test_why_shows_failing_test_names_from_output_tail(capsys):
    """`why` surfaces the evidence: failing test names from the cached
    output, capped at 5 with an honest count of the rest."""
    tail = "\n=== short test summary info ===\n" + "".join(
        f"FAILED tests/test_{i}.py::test_{i} - boom {i}\n" for i in range(7)
    )
    report = _report(
        "broken",
        CheckResult(
            "tests",
            Status.FAIL,
            "7 failed, 3 passed",
            {"output_tail": tail, "failed": 7, "passed": 3, "duration_s": 1.2},
        ),
    )
    render_why(report, width=100)
    out = capsys.readouterr().out
    assert "tests/test_0.py::test_0" in out
    assert "…and 2 more" in out
    assert "7 failed, 3 passed" in out
    assert "1.2s" in out


def test_why_falls_back_to_output_tail_lines(capsys):
    """No parseable test names → the tail's last lines shown verbatim."""
    tail = "starting\nweird output\nfinally: something exploded\n"
    report = _report(
        "weird",
        CheckResult("tests", Status.FAIL, "failed (exit 2)", {"output_tail": tail}),
    )
    render_why(report, width=100)
    out = capsys.readouterr().out
    assert "finally: something exploded" in out
    assert "weird output" in out


def test_why_shows_evidence_for_deps_ci_git_gaps(capsys):
    report = _report(
        "mixed",
        CheckResult(
            "deps",
            Status.FAIL,
            "2 vulnerabilities",
            {
                "vulnerabilities": ["rich: CVE-2026-1", "httpx: CVE-2026-2"],
                "outdated": 1,
                "outdated_names": ["rich"],
            },
        ),
        CheckResult(
            "ci",
            Status.FAIL,
            "failed 2d ago",
            {
                "workflow": "ci",
                "sha": "5063b7a",
                "url": "https://github.com/x/y/actions/runs/1",
            },
        ),
        CheckResult(
            "git",
            Status.NOTE,
            "●2 ↑1",
            {"dirty": 7, "ahead": 2, "behind": 0, "age_days": 3.5},
        ),
        CheckResult(
            "gaps", Status.NOTE, "missing: license, tests", {"missing": ["license", "tests"]}
        ),
    )
    render_why(report, width=120)
    out = capsys.readouterr().out
    assert "rich: CVE-2026-1" in out
    assert "outdated: rich" in out
    assert "https://github.com/x/y/actions/runs/1" in out
    assert "dirty: 7" in out
    assert "license, tests" in out


def test_render_changes_formats_transitions(capsys):
    from isitbroken.history import Change
    from isitbroken.render import render_changes

    changes = [
        Change(
            repo="vigil",
            path="/c/vigil",
            kind="changed",
            before="fail",
            after="pass",
            lines=("tests: fail → pass",),
        )
    ]
    render_changes(changes, unchanged=20, since_label="last 7 days")
    out = capsys.readouterr().out
    assert "✗→✓" in out
    assert "vigil" in out
    assert "tests: fail → pass" in out
    assert "20 unchanged" in out
    assert "last 7 days" in out
