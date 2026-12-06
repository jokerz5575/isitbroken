"""Shared fixtures: build real git repos in tmp_path."""

from __future__ import annotations

import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
}


def git(
    repo: Path,
    *args: str,
    env: dict | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env={**os.environ, **GIT_ENV, **(env or {})},
        check=check,
    )


@pytest.fixture
def make_repo(tmp_path: Path):
    def _make(
        name: str = "repo",
        *,
        parent: Path | None = None,
        commit: bool = True,
        age_days: int | None = None,
    ) -> Path:
        base = Path(parent) if parent is not None else tmp_path
        repo = base / name
        repo.mkdir(parents=True)
        subprocess.run(
            ["git", "init", "-q", "-b", "main", str(repo)],
            check=True,
            env={**os.environ, **GIT_ENV},
        )
        if commit:
            commit_env: dict = {}
            if age_days is not None:
                stamp = (
                    datetime.now(timezone.utc) - timedelta(days=age_days)
                ).strftime("%Y-%m-%dT%H:%M:%S+00:00")
                commit_env = {"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
            (repo / "file.txt").write_text("hello\n")
            git(repo, "add", ".")
            git(repo, "commit", "-qm", "init", env=commit_env)
        return repo

    return _make
