from __future__ import annotations

import subprocess

from isitbroken.checks import GapsCheck
from isitbroken.checks.base import Repo, Status


def run_check(path) -> object:
    return GapsCheck().run(Repo(path=path, name=path.name))


def test_complete_repo_passes(make_repo):
    repo = make_repo("full")
    (repo / "README.md").write_text("# hi\n")
    (repo / "LICENSE").write_text("Apache-2.0\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_x.py").write_text("def test_x(): pass\n")
    result = run_check(repo)
    assert result.status is Status.PASS
    assert result.summary == "complete"
    assert result.details["missing"] == []


def test_missing_everything_warns(make_repo):
    repo = make_repo("bare")
    result = run_check(repo)
    assert result.status is Status.WARN
    assert result.details["missing"] == ["readme", "license", "tests"]
    assert "missing: readme, license, tests" == result.summary


def test_partial_gaps(make_repo):
    repo = make_repo("partial")
    (repo / "README.rst").write_text("hi\n")
    result = run_check(repo)
    assert result.status is Status.WARN
    assert result.details["present"]["readme"] is True
    assert result.details["missing"] == ["license", "tests"]


def test_root_level_test_files_count(make_repo):
    repo = make_repo("flat")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    (repo / "test_thing.py").write_text("def test_x(): pass\n")
    assert run_check(repo).status is Status.PASS


def test_readme_any_variant_counts(make_repo):
    repo = make_repo("readme-txt")
    (repo / "README.txt").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_y.py").write_text("def test_y(): pass\n")
    assert run_check(repo).status is Status.PASS


def test_empty_tests_dir_does_not_count(make_repo):
    repo = make_repo("empty-tests")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    (repo / "tests").mkdir()  # declared but empty -> not actually tested
    result = run_check(repo)
    assert result.status is Status.WARN
    assert result.details["missing"] == ["tests"]


def test_nested_test_layout_counts(make_repo):
    """src/pkg/tests/test_x.py — common layout, must be found (with pruning)."""
    repo = make_repo("nested")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    pkg = repo / "src" / "pkg" / "tests"
    pkg.mkdir(parents=True)
    (pkg / "test_nested.py").write_text("def test_n(): pass\n")
    assert run_check(repo).status is Status.PASS


def test_tests_in_junk_dirs_do_not_count(make_repo):
    """A test file inside .venv or node_modules must not satisfy the check."""
    repo = make_repo("junk-tests")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    venv_tests = repo / ".venv" / "lib" / "site-packages"
    venv_tests.mkdir(parents=True)
    (venv_tests / "test_foo.py").write_text("def test_f(): pass\n")
    result = run_check(repo)
    assert result.details["missing"] == ["tests"]
