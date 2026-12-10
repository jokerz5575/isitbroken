from __future__ import annotations

from isitbroken.checks.base import CheckResult, RepoReport, Status, worst


def _r(status: Status) -> CheckResult:
    return CheckResult(name="x", status=status)


def test_empty_is_pass():
    assert worst([]) is Status.PASS


def test_worst_picks_most_severe():
    assert worst([_r(Status.PASS), _r(Status.WARN), _r(Status.FAIL)]) is Status.FAIL
    assert worst([_r(Status.PASS), _r(Status.ERROR)]) is Status.ERROR


def test_skip_never_outranks_a_real_verdict():
    """Passing tests + an inapplicable check = ok, not 'skipped'."""
    assert worst([_r(Status.PASS), _r(Status.SKIP)]) is Status.PASS
    assert worst([_r(Status.WARN), _r(Status.SKIP)]) is Status.WARN


def test_all_skip_is_skip():
    assert worst([_r(Status.SKIP), _r(Status.SKIP)]) is Status.SKIP


def test_rank_ordering_puts_note_between_skip_and_warn():
    assert Status.SKIP.rank < Status.NOTE.rank < Status.WARN.rank


def test_note_is_a_real_verdict_over_skips():
    assert worst([_r(Status.NOTE), _r(Status.SKIP)]) is Status.NOTE


def test_warn_beats_note():
    assert worst([_r(Status.NOTE), _r(Status.WARN)]) is Status.WARN


def test_report_status_and_branch_fallback():
    report = RepoReport(
        repo=_repo(), results=[CheckResult("git", Status.NOTE, "dirty", {"branch": "dev"})]
    )
    assert report.status is Status.NOTE
    assert report.branch == "dev"
    assert report.get("git") is not None
    assert report.get("nope") is None


def test_branch_falls_back_without_git_check():
    from pathlib import Path

    from isitbroken.checks.base import Repo

    report = RepoReport(
        repo=Repo(path=Path("/tmp/x"), name="x"),
        results=[CheckResult("tests", Status.PASS)],
    )
    assert report.branch == "—"


def _repo():
    from pathlib import Path

    from isitbroken.checks.base import Repo

    return Repo(path=Path("/tmp/x"), name="x")
