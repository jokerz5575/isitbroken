"""Project hygiene gaps: missing README / LICENSE / tests.

Pure file presence — cheap enough to run on every scan, no cache needed.
"""

from __future__ import annotations

import os
from fnmatch import fnmatch
from pathlib import Path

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
# Test files by naming convention, across the languages side projects use.
TEST_GLOBS = (
    # Python
    "test_*.py",
    "*_test.py",
    # JavaScript / TypeScript (jest, vitest, mocha)
    "*.test.js",
    "*.test.jsx",
    "*.test.ts",
    "*.test.tsx",
    "*.spec.js",
    "*.spec.ts",
    # Java / Kotlin (junit)
    "*Test.java",
    "*Tests.java",
    "*Test.kt",
    # Go, Ruby, PHP, C#
    "*_test.go",
    "*_spec.rb",
    "*Test.php",
    "*Tests.php",
    "*Test.cs",
)

# Directory names that mean "tests live here" in any ecosystem. A source file
# under one of these counts even when its own name follows no convention —
# that is how test/visit_status_workflow.js and src/test/java/FooTest.java
# (and ShieldCrypt's test/test.py) get found.
TEST_DIRS = frozenset({"test", "tests", "spec", "specs", "__tests__"})

# Extensions that make a file source rather than a fixture or data file:
# tests/fixtures/permissive-policy.yaml must not satisfy the check.
CODE_SUFFIXES = frozenset(
    {
        ".py",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".mjs",
        ".cjs",
        ".java",
        ".kt",
        ".go",
        ".rs",
        ".rb",
        ".php",
        ".cs",
        ".c",
        ".cpp",
        ".h",
        ".swift",
        ".sh",
    }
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
    """
    from ..discover import SKIP_DIRS  # deferred: discover imports checks.base (load-time cycle)

    root = repo.path
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        under_tests = _under_test_dir(Path(dirpath), root)
        for filename in filenames:
            if any(fnmatch(filename, pattern) for pattern in TEST_GLOBS):
                return True
            if (
                under_tests
                and filename != "__init__.py"  # package scaffolding, not a test
                and Path(filename).suffix.lower() in CODE_SUFFIXES
            ):
                return True
    return False


def _under_test_dir(dirpath: Path, root: Path) -> bool:
    """True when dirpath or an ancestor (up to root) is named like a test dir."""
    try:
        parts = dirpath.relative_to(root).parts
    except ValueError:  # not under root — can't happen, but never guess True
        return False
    return any(part.lower() in TEST_DIRS for part in parts)
