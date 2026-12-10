"""Import-structure guards: every test file must collect on its own.

The full suite masks import-order problems (earlier files initialize modules
in a luckier order), so these run pytest in a subprocess on one file at a
time — the way a developer actually runs a single test file.
"""
from __future__ import annotations

import subprocess
import sys


def test_discover_file_alone_collects_without_import_cycle():
    """pytest tests/test_discover.py alone must not hit the discover↔checks cycle.

    discover imports checks.base → checks/__init__ imports gaps → gaps used
    to import discover's SKIP_DIRS at module load, before discover finished
    initializing.
    """
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_discover.py", "--collect-only", "-q"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
