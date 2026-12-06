"""Project hygiene gaps: missing README / LICENSE / tests.

Pure file presence — cheap enough to run on every scan, no cache needed.
"""

from __future__ import annotations

import os
from fnmatch import fnmatch

from ..discover import SKIP_DIRS
from .base import Check, CheckResult, Repo, Status

README_NAMES = ("README.md", "README.rst", "README.txt", "README", "readme.md")
LICENSE_NAMES = (
    "LICENSE",
    "LICENSE.md",
    "LICENSE.txt",
    "LICENCE",
    "COPYING",
    "COPYING.md",
)
TEST_GLOBS = ("test_*.py", "*_test.py")


class GapsCheck(Check):
    """WARN listing whatever standard files are missing; PASS when complete."""

    name = "gaps"

    def run(self, repo: Repo) -> CheckResult:
        present = {
            "readme": _any_exists(repo, README_NAMES),
            "license": _any_exists(repo, LICENSE_NAMES),
            "tests": _has_tests(repo),
        }
        missing = [key for key, ok in present.items() if not ok]
        details = {"present": present, "missing": missing}
        if missing:
            return CheckResult(
                self.name, Status.WARN, f"missing: {', '.join(missing)}", details
            )
        return CheckResult(self.name, Status.PASS, "complete", details)


def _any_exists(repo: Repo, names: tuple[str, ...]) -> bool:
    return any((repo.path / name).exists() for name in names)


def _has_tests(repo: Repo) -> bool:
    """True only when actual test *files* exist — an empty tests/ dir doesn't count.

    Walks with SKIP_DIRS pruning so caches/venvs are never searched; matches
    any common layout (tests/, src/pkg/tests/, flat test_*.py at the root).
    """
    for dirpath, dirnames, filenames in os.walk(repo.path, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for filename in filenames:
            if any(fnmatch(filename, pattern) for pattern in TEST_GLOBS):
                return True
    return False
