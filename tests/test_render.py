from __future__ import annotations

from pathlib import Path

from isitbroken.checks.base import CheckResult, Repo, RepoReport, Status
from isitbroken.render import render_table


def _report(name: str, *results: CheckResult) -> RepoReport:
    return RepoReport(repo=Repo(path=Path(f"/x/{name}"), name=name), results=list(results))


def _fleet() -> list[RepoReport]:
    return [
        _report(
            "vigil",
            CheckResult("git", Status.WARN, "\u25cf2 stale 220d", {"age_days": 220.0, "stale": True}),
            CheckResult("tests", Status.WARN, "deps not installed (missing httpx)"),
            CheckResult("gaps", Status.WARN, "missing: license"),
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
    # warn summaries land in the single FINDINGS cell (later segments may be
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
    assert "\u26a0 warn" in vigil_row  # sick repo still carries its glyph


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
        CheckResult("git", Status.WARN, "dirty", {"age_days": 1.0, "stale": False}),
    )
    render_table([report], width=80)
    out = capsys.readouterr().out
    assert "[bold red]hax" in out  # shown literally, not interpreted
