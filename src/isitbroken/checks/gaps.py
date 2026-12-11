"""Project hygiene gaps: missing README / LICENSE / tests.

Pure file presence — cheap enough to run on every scan, no cache needed.
"""

from __future__ import annotations

from ..testfiles import find_test_files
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


class GapsCheck(Check):
    """NOTE listing whatever standard files are missing; PASS when complete."""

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
                self.name, Status.NOTE, f"missing: {', '.join(missing)}", details
            )
        return CheckResult(self.name, Status.PASS, "complete", details)


def _any_exists(repo: Repo, names: tuple[str, ...]) -> bool:
    return any((repo.path / name).exists() for name in names)


def _has_tests(repo: Repo) -> bool:
    """True only when actual test *files* exist — an empty tests/ dir doesn't count.

    Two signals, so it works across ecosystems:
      1. the filename follows a known test convention (``test_*.py``,
         ``*Test.java``, ``*.test.js``, ...) anywhere in the tree;
      2. a source file sits under a directory named test/tests/spec/__tests__,
         which is how ``test/visit_status_workflow.js``,
         ``src/test/java/FooTest.java`` and ``ShieldCrypt/test/test.py`` get
         found even though their names say nothing.

    Signal 2 requires a source extension, so fixtures don't count:
    ``tests/fixtures/permissive-policy.yaml`` leaves a repo "missing tests".
    Walks with SKIP_DIRS pruning so caches/venvs are never searched.

    The rules live in ``testfiles.find_test_files`` — shared with the tests
    check so the two can never drift (that drift is why this campaign exists).
    """
    return bool(find_test_files(repo.path))
