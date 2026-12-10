from __future__ import annotations

import pytest

from isitbroken.discover import discover


def test_root_is_repo(make_repo):
    repo = make_repo("solo")
    found = discover([repo])
    assert [r.path for r in found] == [repo.resolve()]
    assert [r.name for r in found] == ["solo"]


def test_finds_repos_under_root(tmp_path, make_repo):
    make_repo("alpha")
    make_repo("beta")
    found = discover([tmp_path])
    assert [r.name for r in found] == ["alpha", "beta"]


def test_does_not_descend_into_repos(tmp_path, make_repo):
    outer = make_repo("outer")
    make_repo("inner", parent=outer / "sub")
    found = discover([tmp_path])
    assert [r.name for r in found] == ["outer"]


def test_prunes_junk_dirs(tmp_path, make_repo):
    make_repo("hidden", parent=tmp_path / "node_modules")
    make_repo("venv-repo", parent=tmp_path / ".venv")
    assert discover([tmp_path]) == []


def test_empty_dir(tmp_path):
    assert discover([tmp_path]) == []


def test_missing_path_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        discover([tmp_path / "nope"])


def test_symlinked_repo_is_found(tmp_path, make_repo):
    """os.walk(followlinks=False) never visits symlinked dirs — we check by name."""
    import os

    target = make_repo("real")
    link_root = tmp_path / "links"
    link_root.mkdir()
    os.symlink(target, link_root / "linked")
    found = discover([link_root])
    assert [r.name for r in found] == ["linked"]


def test_submodules_inside_repos_are_not_double_counted(tmp_path, make_repo):
    """A repo is never descended into: .git dirs below it don't create repos."""
    outer = make_repo("outer")
    sub = outer / "vendor" / "lib"
    sub.mkdir(parents=True)
    (sub / ".git").mkdir()  # fake nested repo / submodule checkout
    found = discover([tmp_path])
    assert [r.name for r in found] == ["outer"]


def test_unreadable_subdir_is_pruned_not_fatal(tmp_path, make_repo):
    """A directory we can't stat must not abort the scan (EACCES on .git probe)."""
    make_repo("visible")
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    try:
        found = discover([tmp_path])
    finally:
        locked.chmod(0o755)
    assert [r.name for r in found] == ["visible"]


def test_git_internals_are_pruned_even_if_repo_probe_misses(tmp_path, monkeypatch):
    """Defense in depth: walk never enters `.git` (junk prune), even when the
    repo probe on the parent fails — a fake repo hiding inside `.git`
    internals must never be reported."""
    from isitbroken import discover as disc

    nested = tmp_path / "holder" / ".git" / "nested"
    nested.mkdir(parents=True)
    (nested / ".git").mkdir()  # fake repo inside .git internals

    real_exists = disc._exists_quiet

    def probe_miss_on_holder(path):
        if path.name == ".git" and path.parent.name == "holder":
            return False  # simulate the repo probe failing on holder
        return real_exists(path)

    monkeypatch.setattr(disc, "_exists_quiet", probe_miss_on_holder)
    assert disc.discover([tmp_path]) == []


def test_unreadable_root_raises_clean_error(tmp_path):
    """An unreadable scan root reports 'not accessible', not a raw errno."""
    root = tmp_path / "locked-root"
    root.mkdir()
    root.chmod(0o000)
    try:
        with pytest.raises(PermissionError, match="not accessible"):
            discover([root])
    finally:
        root.chmod(0o755)
