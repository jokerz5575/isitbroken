"""What counts as test material in a repo — the shared vocabulary.

One place knows which files mean "this project has tests": `gaps` reports
their presence as hygiene, the `tests` check separates "no tests" from
"tests we cannot run". The rules moved verbatim from gaps' original
two-signal logic so the two checks can never drift apart again.
"""

from __future__ import annotations

import os
from fnmatch import fnmatch
from pathlib import Path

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
# under one of these counts even when its own name follows no convention.
TEST_DIRS = frozenset({"test", "tests", "spec", "specs", "__tests__"})

# Extensions that make a file source rather than a fixture or data file:
# tests/fixtures/permissive-policy.yaml must not count as test material.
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


def find_test_files(root: Path, limit: int = 50) -> list[Path]:
    """Test-material files under root (both signals), capped at `limit`.

    Signal 1: the filename follows a known test convention anywhere in the
    tree. Signal 2: a source file under a test/tests/spec/__tests__
    directory — fixtures and package scaffolding don't count. Walks with
    SKIP_DIRS pruning so caches/venvs are never searched.
    """
    from .discover import SKIP_DIRS  # deferred: discover imports checks.base (load-time cycle)

    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        under_tests = _under_test_dir(Path(dirpath), root)
        for filename in filenames:
            if any(fnmatch(filename, pattern) for pattern in TEST_GLOBS):
                pass
            elif (
                under_tests
                and filename != "__init__.py"
                and Path(filename).suffix.lower() in CODE_SUFFIXES
            ):
                pass
            else:
                continue
            found.append(Path(dirpath) / filename)
            if len(found) >= limit:
                return found
    return found


def _under_test_dir(dirpath: Path, root: Path) -> bool:
    """True when dirpath or an ancestor (up to root) is named like a test dir."""
    try:
        parts = dirpath.relative_to(root).parts
    except ValueError:  # not under root — can't happen, but never guess True
        return False
    return any(part.lower() in TEST_DIRS for part in parts)
