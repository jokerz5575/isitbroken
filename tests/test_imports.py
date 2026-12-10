"""Import-structure guards: every test file must collect on its own.

The full suite masks import-order problems (earlier files initialize modules
in a luckier order), so this runs pytest in a subprocess on one file at a
time — the way a developer actually runs a single test file. (Originally
pinned only tests/test_discover.py after the discover↔checks import cycle
broke exactly that invocation.)
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

TEST_FILES = sorted(Path(__file__).parent.glob("test_*.py"))


def test_every_test_file_collects_standalone():
    assert TEST_FILES, "test file glob is empty — the path assumption broke"
    for path in TEST_FILES:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", str(path), "--collect-only", "-q"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"{path.name} did not collect:\n{proc.stdout}{proc.stderr}"
