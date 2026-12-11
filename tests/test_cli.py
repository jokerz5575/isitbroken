from __future__ import annotations

import json
import os
import subprocess
import sys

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
    (a / "tests").mkdir()
    (a / "tests" / "test_aaa.py").write_text("def test_a():\n    assert True\n")
    git(a, "add", ".")
    git(a, "commit", "-qm", "docs")
    git(a, "push", "-q")
    b = make_repo("bbb")
    (b / "file.txt").write_text("dirty\n")
    rc = main(["--json", str(tmp_path)])  # flag-first normalization
    data = json.loads(capsys.readouterr().out)
    assert rc == 0  # notes only, no failures
    assert data["tool"] == "isitbroken"
    assert data["summary"]["total"] == 2
    assert data["summary"]["note"] == 1  # bbb: dirty + gaps
    assert data["summary"]["pass"] == 1  # aaa: everything checked and fine
    assert [r["name"] for r in data["repos"]] == ["aaa", "bbb"]
    assert data["repos"][0]["status"] == "pass"
    assert data["repos"][1]["status"] == "note"
    check_names = [c["name"] for c in data["repos"][0]["checks"]]
    assert check_names == ["git", "tests", "deps", "ci", "gaps"]


def test_table_output(tmp_path, make_repo, capsys):
    make_repo("aaa")
    rc = main([str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "REPO" in out
    assert "aaa" in out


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
    assert check_names == ["git", "deps", "ci", "gaps"]


def test_no_ci_flag_skips_check(tmp_path, make_repo, capsys):
    make_repo("plain")
    rc = main(["doctor", "--no-ci", "--json", str(tmp_path)])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0
    check_names = [c["name"] for c in data["repos"][0]["checks"]]
    assert check_names == ["git", "tests", "deps", "gaps"]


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
    (a / "tests" / "test_h.py").write_text("def test_h():\n    assert True\n")
    git(a, "add", ".")
    git(a, "commit", "-qm", "docs")
    git(a, "push", "-qu", "origin", "main")
    b = make_repo("sick")
    (b / "file.txt").write_text("dirty\n")
    (b / "test_x.py").write_text("def test_x():\n    assert False\n")
    rc = main(["doctor", "--attention", "--json", str(tmp_path)])
    data = json.loads(capsys.readouterr().out)
    assert rc == 1  # the sick repo genuinely fails
    # healthy (pass/skip overall) is filtered; only the broken repo survives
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


def test_note_repo_exits_zero_without_strict(tmp_path, make_repo):
    b = make_repo("bbb")
    (b / "file.txt").write_text("dirty\n")
    assert main(["doctor", str(tmp_path)]) == 0
    assert main(["doctor", "--strict", str(tmp_path)]) == 1


def test_warn_repo_exits_zero_without_strict(tmp_path, make_repo):
    repo = make_repo("unverified")
    (repo / "test_x.py").write_text("import definitely_missing_pkg_xyz\n")
    assert main(["doctor", str(tmp_path)]) == 0
    assert main(["doctor", "--strict", str(tmp_path)]) == 1


def test_attention_hides_notes_shows_them_under_strict(tmp_path, make_repo, capsys):
    b = make_repo("sick")
    (b / "file.txt").write_text("dirty\n")
    rc = main(["doctor", "--attention", "--json", str(tmp_path)])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["repos"] == []      # note only
    rc = main(["doctor", "--attention", "--strict", "--json", str(tmp_path)])
    assert rc == 1  # notes promote to failure under --strict, even via --attention
    assert json.loads(capsys.readouterr().out)["repos"][0]["name"] == "sick"


def test_json_carries_note_status(tmp_path, make_repo, capsys):
    b = make_repo("sick")
    (b / "file.txt").write_text("dirty\n")
    main(["doctor", "--json", str(tmp_path)])
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["note"] == 1
    assert data["summary"]["warn"] == 0  # 'warn' stays a summary key (compat)
    assert data["repos"][0]["status"] == "note"
    git_check = data["repos"][0]["checks"][0]
    assert (git_check["name"], git_check["status"]) == ("git", "note")


def test_file_path_is_usage_error(tmp_path, capsys):
    f = tmp_path / "file.txt"
    f.write_text("x")
    assert main([str(f)]) == 2
    assert "not a directory" in capsys.readouterr().err


def test_negative_jobs_is_usage_error(tmp_path, capsys):
    assert main(["--jobs", "-1", str(tmp_path)]) == 2
    assert "--jobs must be >= 1" in capsys.readouterr().err


def test_zero_jobs_is_usage_error(tmp_path, capsys):
    assert main(["--jobs", "0", str(tmp_path)]) == 2


def test_zero_timeout_is_usage_error(tmp_path, capsys):
    assert main(["--timeout", "0", str(tmp_path)]) == 2
    assert "--timeout must be > 0" in capsys.readouterr().err


def test_non_finite_timeout_is_usage_error(tmp_path, capsys):
    """Hostile float values (inf/nan, also spelled 1e999) are usage errors.

    argparse's type=float parses them; without this, --timeout inf crashes
    run_all with OverflowError (raw traceback) and --timeout nan produces
    'timed out after nans' verdicts.
    """
    for bad in ("inf", "nan", "1e999"):
        rc = main(["--timeout", bad, str(tmp_path)])
        assert rc == 2, bad
        assert "--timeout must be > 0" in capsys.readouterr().err, bad
    # attached form: argparse rejects a detached -inf ("expected one argument")
    assert main(["--timeout=-inf", str(tmp_path)]) == 2
    assert "--timeout must be > 0" in capsys.readouterr().err


def test_negative_stale_days_is_usage_error(tmp_path, capsys):
    assert main(["--stale-days", "-1", str(tmp_path)]) == 2
    assert "--stale-days" in capsys.readouterr().err


def test_json_empty_scan_emits_valid_json(tmp_path, capsys):
    rc = main(["--json", str(tmp_path)])
    data = json.loads(capsys.readouterr().out)  # must parse, not raise
    assert rc == 0
    assert data["summary"]["total"] == 0
    assert data["repos"] == []


def test_python_dash_m_entrypoint():
    import subprocess

    proc = subprocess.run(
        [sys.executable, "-m", "isitbroken", "--version"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    assert "isitbroken" in proc.stdout


def test_unreadable_path_exits_two_without_traceback(tmp_path, capsys):
    """An unreadable scan path must be a clean rc=2 error, never a traceback."""
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    try:
        rc = main(["doctor", str(locked)])
    finally:
        locked.chmod(0o755)
    err = capsys.readouterr().err
    assert rc == 2
    assert "error:" in err
    assert "Traceback" not in err


def test_keyboard_interrupt_is_clean_exit_130(monkeypatch, capsys, make_repo):
    """Ctrl-C mid-scan: 'interrupted' on stderr, rc=130, no traceback.

    The hard exit (os._exit) matters: worker threads may still be blocked in
    a test run, and a normal sys.exit would hang at interpreter shutdown
    joining them.
    """
    import pytest

    from isitbroken import cli

    def boom(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_all", boom)
    # don't let the real handler leave THIS process ignoring SIGINT
    monkeypatch.setattr(cli.signal, "signal", lambda *_args, **_kwargs: None)
    exited: list[int] = []

    def fake_exit(code: int) -> None:
        exited.append(code)
        raise SystemExit(code)

    monkeypatch.setattr(cli.os, "_exit", fake_exit)

    with pytest.raises(SystemExit) as excinfo:
        cli.main(["doctor", str(make_repo("ctrlc"))])
    assert excinfo.value.code == 130
    assert exited == [130]
    err = capsys.readouterr().err
    assert "interrupted" in err
    assert "Traceback" not in err


def test_real_sigint_mid_scan_exits_130_promptly(tmp_path, make_repo):
    """End-to-end: a real SIGINT during a scan exits promptly and cleanly.

    The scan's start is observed via the cache file the CLI creates before
    running checks — a blind sleep can deliver SIGINT before the interpreter
    is ready on a loaded machine. The child runs in its own process group so
    the orphaned pytest grandchild (the documented tool-only-SIGINT
    limitation) is cleaned up with it.
    """
    import os
    import signal
    import time

    repo = make_repo("sigint")
    (repo / "test_slow.py").write_text(
        "import time\n\n\ndef test_slow():\n    time.sleep(15)\n"
    )
    cache_file = tmp_path / "cache.sqlite3"
    proc = subprocess.Popen(
        [sys.executable, "-m", "isitbroken", "check", str(repo), "--timeout", "60"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "ISITBROKEN_CACHE": str(cache_file)},
        start_new_session=True,
        # background/CI shells can inherit SIGINT=ignore; force the real default
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )
    try:
        deadline = time.monotonic() + 20
        while not cache_file.exists():
            assert proc.poll() is None, f"child died before the scan: {proc.returncode}"
            assert time.monotonic() < deadline, "scan never started"
            time.sleep(0.05)
        proc.send_signal(signal.SIGINT)
        _out, err = proc.communicate(timeout=10)
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # grandchild too
        except (ProcessLookupError, PermissionError):
            pass
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
    assert proc.returncode == 130
    assert "interrupted" in err
    assert "Traceback" not in err


def test_scan_records_unfiltered_payload_even_with_attention(
    tmp_path, make_repo, monkeypatch
):
    """--attention shapes the display only — the snapshot keeps every repo.

    A filtered snapshot would make later `changes` report every healthy
    repo as disappeared (spec resolution 1).
    """
    from isitbroken.history import History

    monkeypatch.setenv("ISITBROKEN_CACHE", str(tmp_path / "cache.sqlite3"))
    healthy = make_repo("healthy")
    (healthy / "README.md").write_text("# h\n")
    (healthy / "LICENSE").write_text("Apache-2.0\n")
    (healthy / "tests").mkdir()
    (healthy / "tests" / "test_h.py").write_text("def test_h():\n    assert True\n")
    broken = make_repo("broken")
    (broken / "test_b.py").write_text("def test_b():\n    assert False\n")

    rc = main(["--attention", str(tmp_path)])
    assert rc == 1  # only the broken repo is shown, and it fails

    snaps = History(tmp_path / "cache.sqlite3").snapshots()
    assert len(snaps) == 1
    assert {e["name"] for e in snaps[0].repos.values()} == {"healthy", "broken"}


def test_no_cache_and_partial_check_runs_do_not_record(tmp_path, make_repo, monkeypatch):
    """--no-cache and any --no-* run skip recording (partial verdict sets
    would fake 'check disappeared' changes later)."""
    from isitbroken.history import History

    monkeypatch.setenv("ISITBROKEN_CACHE", str(tmp_path / "cache.sqlite3"))
    repo = make_repo("solo")
    (repo / "test_s.py").write_text("def test_s():\n    assert True\n")

    main(["--no-cache", str(tmp_path)])
    main(["--no-tests", str(tmp_path)])
    assert History(tmp_path / "cache.sqlite3").snapshots() == []

    main([str(tmp_path)])
    assert len(History(tmp_path / "cache.sqlite3").snapshots()) == 1


def test_why_single_repo_only_usage_error_lists_candidates(tmp_path, make_repo, capsys):
    """`why` is a drill-down: a folder of evidence blocks would be a wall
    of text — name the candidates and point at `check`."""
    make_repo("one")
    make_repo("two")
    rc = main(["why", str(tmp_path)])
    assert rc == 2
    err = capsys.readouterr().err
    assert "one" in err and "two" in err
    assert "check" in err


def test_why_exit_contract_matches_check(tmp_path, make_repo, capsys):
    broken = make_repo("broken")
    (broken / "test_b.py").write_text("def test_b():\n    assert False\n")
    assert main(["why", str(tmp_path / "broken")]) == 1

    noted = make_repo("noted")
    (noted / "file.txt").write_text("x\n")  # dirty → git note
    assert main(["why", str(tmp_path / "noted")]) == 0
    assert main(["why", "--strict", str(tmp_path / "noted")]) == 1


def test_changes_without_baseline_says_so_honestly(tmp_path, make_repo, monkeypatch, capsys):
    from isitbroken.history import History

    monkeypatch.setenv("ISITBROKEN_CACHE", str(tmp_path / "cache.sqlite3"))
    make_repo("solo")
    rc = main(["changes", str(tmp_path)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "no baseline yet" in out
    assert len(History(tmp_path / "cache.sqlite3").snapshots()) == 1  # recorded


def test_changes_records_its_scan_and_exits_zero(tmp_path, make_repo, monkeypatch, capsys):
    """`changes` is a report: even a failing fleet exits 0 (gates use doctor)."""
    from isitbroken.history import History

    monkeypatch.setenv("ISITBROKEN_CACHE", str(tmp_path / "cache.sqlite3"))
    broken = make_repo("broken")
    (broken / "test_b.py").write_text("def test_b():\n    assert False\n")
    rc = main(["changes", str(tmp_path)])
    assert rc == 0
    assert len(History(tmp_path / "cache.sqlite3").snapshots()) == 1


def test_report_empty_history_is_honest(tmp_path, make_repo, monkeypatch, capsys):
    monkeypatch.setenv("ISITBROKEN_CACHE", str(tmp_path / "cache.sqlite3"))
    make_repo("solo")
    rc = main(["report", str(tmp_path)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "no baseline yet" in out


def test_report_exits_zero(tmp_path, make_repo, monkeypatch, capsys):
    """`report` is a report: a failing repo never fails the report."""
    monkeypatch.setenv("ISITBROKEN_CACHE", str(tmp_path / "cache.sqlite3"))
    broken = make_repo("broken")
    (broken / "test_b.py").write_text("def test_b():\n    assert False\n")
    assert main(["report", str(tmp_path)]) == 0


def test_no_baseline_message_honest_about_recording(tmp_path, make_repo, monkeypatch, capsys):
    """--no-* runs skip recording: the message must not claim this scan was
    recorded — and existing history must still be diffed, not hidden."""
    monkeypatch.setenv("ISITBROKEN_CACHE", str(tmp_path / "cache.sqlite3"))
    repo = make_repo("solo")
    (repo / "test_s.py").write_text("def test_s():\n    assert True\n")

    assert main(["changes", "--no-tests", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "no baseline yet" in out
    assert "skipped recording" in out

    main([str(tmp_path)])  # a full scan records
    capsys.readouterr()
    assert main(["changes", "--no-tests", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "no baseline yet" not in out  # history exists — diff against it
    assert "unchanged" in out


def test_history_write_failure_does_not_kill_the_scan(tmp_path, make_repo, monkeypatch, capsys):
    """History is best-effort telemetry: a locked/full cache DB must not
    lose a scan that already succeeded."""
    import sqlite3

    from isitbroken import history as history_mod

    monkeypatch.setenv("ISITBROKEN_CACHE", str(tmp_path / "cache.sqlite3"))
    repo = make_repo("solo")
    (repo / "README.md").write_text("# s\n")
    (repo / "LICENSE").write_text("Apache-2.0\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_s.py").write_text("def test_s():\n    assert True\n")

    def boom(self, *args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(history_mod.History, "record", boom)
    rc = main([str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0  # the clean fixture scans clean — no tracebacks, report rendered
    assert "isitbroken" in out
