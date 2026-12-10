from __future__ import annotations

import os
import subprocess

from conftest import GIT_ENV, git

from isitbroken.checks import GitCheck
from isitbroken.checks.base import Repo, Status


def run_check(path, stale_days: int = 30):
    return GitCheck(stale_days=stale_days).run(Repo(path=path, name=path.name))


def test_clean_repo_passes(make_repo, tmp_path):
    repo = make_repo("clean")
    remote = tmp_path / "clean-remote.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", str(remote)],
        check=True,
        env={**os.environ, **GIT_ENV},
    )
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-qu", "origin", "main")
    result = run_check(repo)
    assert result.status is Status.PASS
    assert result.summary == "clean"
    assert result.details["branch"] == "main"
    assert result.details["dirty"] == 0
    assert result.details["stale"] is False
    assert result.details["age_days"] < 1


def test_dirty_repo_notes(make_repo):
    repo = make_repo("dirty")
    (repo / "file.txt").write_text("changed\n")
    (repo / "new.txt").write_text("?\n")
    result = run_check(repo)
    assert result.status is Status.NOTE
    assert result.details["dirty"] == 2
    assert "\u25cf2" in result.summary


def test_stale_repo_notes(make_repo):
    repo = make_repo("old", age_days=90)
    result = run_check(repo, stale_days=30)
    assert result.status is Status.NOTE
    assert result.details["stale"] is True
    assert result.details["age_days"] > 89
    assert "stale" in result.summary


def test_fresh_repo_not_stale(make_repo):
    repo = make_repo("fresh", age_days=5)
    result = run_check(repo, stale_days=30)
    assert result.details["stale"] is False


def test_no_remote_notes(make_repo):
    repo = make_repo("lonely")
    result = run_check(repo)
    assert result.status is Status.NOTE
    assert result.details["has_remote"] is False
    assert "no remote" in result.summary


def test_ahead_of_remote(make_repo, tmp_path):
    repo = make_repo("ahead")
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, env={**os.environ, **GIT_ENV})

    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-qu", "origin", "main")
    (repo / "file.txt").write_text("more\n")
    git(repo, "commit", "-qam", "second")
    result = run_check(repo)
    assert result.status is Status.NOTE
    assert result.details["ahead"] == 1
    assert "\u21911" in result.summary


def test_behind_remote(make_repo, tmp_path):
    repo = make_repo("behind")
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, env={**os.environ, **GIT_ENV})

    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-qu", "origin", "main")
    # second commit exists only on the remote -> local is behind by one
    (repo / "file.txt").write_text("remote-side\n")
    git(repo, "commit", "-qam", "second")
    git(repo, "push", "-q")
    git(repo, "reset", "--hard", "HEAD~1")
    result = run_check(repo)
    assert result.status is Status.NOTE
    assert result.details["behind"] == 1
    assert "\u21931" in result.summary


def test_unborn_repo_notes(make_repo):
    repo = make_repo("unborn", commit=False)
    result = run_check(repo)
    assert result.status is Status.NOTE
    assert "no commits" in result.summary
    assert result.details["age_days"] is None


def test_git_missing_is_error(make_repo, monkeypatch):
    import isitbroken.checks.git as git_mod

    repo = make_repo("nogit")  # build the repo BEFORE patching subprocess

    def raise_no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(git_mod.subprocess, "run", raise_no_git)
    result = run_check(repo)
    assert result.status is Status.ERROR
    assert "git not found" in result.summary


def test_git_failure_is_error(make_repo, monkeypatch):
    import subprocess as sp

    import isitbroken.checks.git as git_mod

    repo = make_repo("badgit")

    def fail(*args, **kwargs):
        return sp.CompletedProcess(args, 128, stdout="", stderr="fatal: oops")

    monkeypatch.setattr(git_mod.subprocess, "run", fail)
    result = run_check(repo)
    assert result.status is Status.ERROR
    assert "fatal: oops" in result.summary


def test_whitespace_git_error_is_clean_error_not_a_crash(tmp_path):
    """A whitespace-only git stderr must not raise — the Check contract
    says implementations never raise, and `"".splitlines()[0]` didn't hold.

    The IndexError previously escaped as ERROR "IndexError: ..." from the
    runner; the check reports a clean ERROR itself.
    """

    class BrokenGit(GitCheck):
        def _git(self, repo, *args):
            return subprocess.CompletedProcess(
                args, returncode=2, stdout="", stderr="\n"
            )

    result = BrokenGit().run(Repo(path=tmp_path, name="x"))
    assert result.status is Status.ERROR
    assert "IndexError" not in result.summary
