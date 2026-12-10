"""Check plugin contract: every check is a small class returning a CheckResult."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

# Summary text is truncated to this many characters — a pathological error
# message must not blow up the table or the JSON payload.
MAX_SUMMARY_LEN = 160


class Status(StrEnum):
    """Outcome of a single check. Severity ordering lives in `rank`."""

    PASS = "pass"
    SKIP = "skip"
    NOTE = "note"
    WARN = "warn"
    FAIL = "fail"
    ERROR = "error"

    @property
    def rank(self) -> int:
        return _RANK[self]


_RANK = {
    Status.PASS: 0,
    Status.SKIP: 1,
    Status.NOTE: 2,
    Status.WARN: 3,
    Status.FAIL: 4,
    Status.ERROR: 5,
}


@dataclass(slots=True)
class CheckResult:
    name: str
    status: Status
    summary: str = ""
    details: dict = field(default_factory=dict)


def worst(results: list[CheckResult]) -> Status:
    """The most severe status among results (PASS when there are none).

    SKIP never outranks a real verdict (PASS, NOTE, WARN, FAIL, ERROR): a repo
    with passing tests and one inapplicable check (e.g. no deps to audit) is
    *ok*, not "skipped". Only when every check skipped is the overall status
    SKIP.
    """
    if not results:
        return Status.PASS
    meaningful = [r.status for r in results if r.status is not Status.SKIP]
    if not meaningful:
        return Status.SKIP
    return max(meaningful, key=lambda s: s.rank)


@dataclass(slots=True, frozen=True)
class Repo:
    path: Path
    name: str


@dataclass(slots=True)
class RepoReport:
    repo: Repo
    results: list[CheckResult]

    @property
    def status(self) -> Status:
        return worst(self.results)

    def get(self, name: str) -> CheckResult | None:
        for result in self.results:
            if result.name == name:
                return result
        return None

    @property
    def branch(self) -> str:
        git = self.get("git")
        if git is not None:
            return str(git.details.get("branch") or "—")
        return "—"


class Check(ABC):
    """Inspect one repo and report a CheckResult. Implementations must not raise."""

    name: str = "check"

    @abstractmethod
    def run(self, repo: Repo) -> CheckResult: ...
