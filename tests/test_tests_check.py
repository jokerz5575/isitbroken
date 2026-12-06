from __future__ import annotations

from isitbroken.cache import Cache
from isitbroken.checks import TestsCheck
from isitbroken.checks.base import Repo, Status


def run_check(path, cache: Cache | None = None) -> object:
    return TestsCheck(cache=cache).run(Repo(path=path, name=path.name))


def test_no_tests_detected(make_repo):
    repo = make_repo("plain")
    result = run_check(repo)
    assert result.status is Status.SKIP
    assert "no tests" in result.summary


def test_passing_pytest_suite(make_repo):
    repo = make_repo("tested")
    (repo / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n")
    result = run_check(repo)
    assert result.status is Status.PASS
    assert result.details["runner"] == "pytest"
    assert "1 passed" in result.summary


def test_failing_pytest_suite(make_repo):
    repo = make_repo("broken")
    (repo / "test_bad.py").write_text("def test_bad():\n    assert False\n")
    result = run_check(repo)
    assert result.status is Status.FAIL
    assert result.details["exit_code"] != 0
    assert "failed" in result.summary


def test_tox_preferred_over_pytest(make_repo):
    repo = make_repo("toxed")
    (repo / "tox.ini").write_text("[tox]\nenvlist = py311\n")
    (repo / "test_a.py").write_text("def test_a():\n    pass\n")
    result = run_check(repo)
    # tox not installed -> WARN "tox not installed", but detection picked tox
    assert result.details["runner"] == "tox"


def test_cache_hit_skips_rerun(make_repo, tmp_path):
    repo = make_repo("cached")
    (repo / "test_c.py").write_text("def test_c():\n    assert True\n")
    cache = Cache(tmp_path / "cache.sqlite3")

    first = run_check(repo, cache=cache)
    assert first.status is Status.PASS
    assert first.details["cached"] is False

    second = run_check(repo, cache=cache)
    assert second.status is Status.PASS
    assert second.details["cached"] is True
    assert second.summary == first.summary


def test_edit_invalidates_cache(make_repo, tmp_path):
    repo = make_repo("edited")
    (repo / "test_e.py").write_text("def test_e():\n    assert True\n")
    cache = Cache(tmp_path / "cache.sqlite3")

    first = run_check(repo, cache=cache)
    assert first.details["cached"] is False

    (repo / "test_e.py").write_text("def test_e():\n    assert False\n")
    second = run_check(repo, cache=cache)
    assert second.details["cached"] is False
    assert second.status is Status.FAIL


def test_commit_invalidates_cache(make_repo, tmp_path):
    from conftest import git

    repo = make_repo("committed")
    (repo / "test_k.py").write_text("def test_k():\n    assert True\n")
    cache = Cache(tmp_path / "cache.sqlite3")

    first = run_check(repo, cache=cache)
    assert first.details["cached"] is False

    git(repo, "add", ".")
    git(repo, "commit", "-qm", "add tests")
    second = run_check(repo, cache=cache)
    assert second.details["cached"] is False


def test_untracked_source_change_invalidates(make_repo, tmp_path):
    repo = make_repo("untracked")
    (repo / "test_u.py").write_text("def test_u():\n    assert True\n")
    cache = Cache(tmp_path / "cache.sqlite3")

    first = run_check(repo, cache=cache)
    assert first.details["cached"] is False

    # new untracked test file -> must not reuse the old verdict
    (repo / "test_new.py").write_text("def test_new():\n    assert False\n")
    second = run_check(repo, cache=cache)
    assert second.details["cached"] is False
    assert second.status is Status.FAIL
