from __future__ import annotations

import time

from isitbroken.checks.base import Check, CheckResult, Repo, Status
from isitbroken.runner import run_all


class OkCheck(Check):
    name = "ok"

    def run(self, repo: Repo) -> CheckResult:
        return CheckResult(self.name, Status.PASS, "fine")


class CrashCheck(Check):
    name = "crash"

    def run(self, repo: Repo) -> CheckResult:
        raise RuntimeError("boom")


class SlowCheck(Check):
    name = "slow"

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds

    def run(self, repo: Repo) -> CheckResult:
        time.sleep(self.seconds)
        return CheckResult(self.name, Status.PASS, "done")


def _repo(tmp_path, name: str = "r") -> Repo:
    return Repo(path=tmp_path / name, name=name)


def test_no_repos_returns_empty():
    assert run_all([], [OkCheck()]) == []


def test_crashing_check_becomes_error(tmp_path):
    reports = run_all([_repo(tmp_path)], [CrashCheck(), OkCheck()])
    result = reports[0].get("crash")
    assert result is not None
    assert result.status is Status.ERROR
    assert "RuntimeError" in result.summary
    # the other check still ran
    assert reports[0].get("ok").status is Status.PASS


def test_batch_timeout_marks_running_checks(tmp_path):
    reports = run_all(
        [_repo(tmp_path)], [SlowCheck(seconds=5)], timeout=0.2
    )
    result = reports[0].get("slow")
    assert result.status is Status.ERROR
    assert "timed out" in result.summary


def test_results_come_back_in_check_order(tmp_path):
    reports = run_all([_repo(tmp_path)], [CrashCheck(), OkCheck()])
    assert [r.name for r in reports[0].results] == ["crash", "ok"]
