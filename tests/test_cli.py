from __future__ import annotations

import json
import os
import subprocess

from conftest import GIT_ENV, git

from isitbroken.cli import main


def test_json_scan(tmp_path, make_repo, capsys):
    a = make_repo("aaa")
    remote = tmp_path / "aaa-remote.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", str(remote)],
        check=True,
        env={**os.environ, **GIT_ENV},
    )
    git(a, "remote", "add", "origin", str(remote))
    git(a, "push", "-qu", "origin", "main")
    (a / "README.md").write_text("# aaa\n")
    (a / "LICENSE").write_text("Apache-2.0\n")
    (a / "tests").mkdir()  # declared but empty -> tests check skips
    git(a, "add", ".")
    git(a, "commit", "-qm", "docs")
    git(a, "push", "-q")
    b = make_repo("bbb")
    (b / "file.txt").write_text("dirty\n")
    rc = main(["--json", str(tmp_path)])  # flag-first normalization
    data = json.loads(capsys.readouterr().out)
    assert rc == 0  # warn only, no failures
    assert data["tool"] == "isitbroken"
    assert data["summary"]["total"] == 2
    assert data["summary"]["warn"] == 1  # bbb: dirty + gaps
    assert data["summary"]["skip"] == 1  # aaa: clean, complete, but no tests
    assert [r["name"] for r in data["repos"]] == ["aaa", "bbb"]
    assert data["repos"][0]["status"] == "skip"
    assert data["repos"][1]["status"] == "warn"
    check_names = [c["name"] for c in data["repos"][0]["checks"]]
    assert check_names == ["git", "tests", "deps", "gaps"]


def test_table_output(tmp_path, make_repo, capsys):
    make_repo("aaa")
    rc = main([str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "REPO" in out
    assert "aaa" in out


def test_strict_fails_on_warn(tmp_path, make_repo):
    b = make_repo("bbb")
    (b / "file.txt").write_text("dirty\n")
    assert main(["doctor", "--strict", str(tmp_path)]) == 1
    assert main(["doctor", str(tmp_path)]) == 0


def test_check_subcommand_single_repo(tmp_path, make_repo, capsys):
    repo = make_repo("solo")
    rc = main(["check", str(repo)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "solo" in out


def test_no_repos_is_ok(tmp_path, capsys):
    assert main(["doctor", str(tmp_path)]) == 0
    assert "no git repositories" in capsys.readouterr().err


def test_missing_path_is_usage_error(tmp_path, capsys):
    assert main(["doctor", str(tmp_path / "nope")]) == 2
    assert "error:" in capsys.readouterr().err


def test_no_tests_flag_skips_suite(tmp_path, make_repo, capsys):
    repo = make_repo("with-tests")
    (repo / "test_x.py").write_text("def test_x():\n    assert False\n")
    rc = main(["doctor", "--no-tests", "--json", str(tmp_path)])
    import json as _json

    data = _json.loads(capsys.readouterr().out)
    assert rc == 0  # failing suite never ran
    check_names = [c["name"] for c in data["repos"][0]["checks"]]
    assert check_names == ["git", "deps", "gaps"]


def test_attention_filters_healthy_repos(tmp_path, make_repo, capsys):
    a = make_repo("healthy")
    remote = tmp_path / "healthy-remote.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", str(remote)],
        check=True,
        env={**os.environ, **GIT_ENV},
    )
    git(a, "remote", "add", "origin", str(remote))
    (a / "README.md").write_text("hi\n")
    (a / "LICENSE").write_text("x\n")
    (a / "tests").mkdir()
    git(a, "add", ".")
    git(a, "commit", "-qm", "docs")
    git(a, "push", "-qu", "origin", "main")
    b = make_repo("sick")
    (b / "file.txt").write_text("dirty\n")
    rc = main(["doctor", "--attention", "--json", str(tmp_path)])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0
    # healthy (pass/skip overall) is filtered; only the dirty repo survives
    assert [r["name"] for r in data["repos"]] == ["sick"]


def test_attention_keeps_errors(tmp_path, make_repo, capsys):
    """ERROR ranks highest but sorts after 'warn' as a string — must not be dropped."""
    from isitbroken.checks.base import Status

    assert Status.ERROR.rank >= Status.WARN.rank
    repo = make_repo("err")
    # replace .git with a broken gitfile -> git status fails -> ERROR result
    import shutil

    shutil.rmtree(repo / ".git")
    (repo / ".git").write_text("gitdir: /nonexistent/path\n")
    rc = main(["doctor", "--attention", "--json", str(tmp_path)])
    data = json.loads(capsys.readouterr().out)
    statuses = [c["status"] for r in data["repos"] for c in r["checks"]]
    assert "error" in statuses  # git check errored, repo still shown
    assert rc == 1
