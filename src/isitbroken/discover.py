"""Locate git repositories under one or more root paths."""

from __future__ import annotations

import os
from pathlib import Path

from .checks.base import Repo

# Directories never worth descending into when hunting for repos.
SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        ".tox",
        ".nox",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "node_modules",
        "vendor",
        "target",
        "build",
        "dist",
        "site-packages",
        ".cache",
        ".next",
        ".nuxt",
    }
)


def _exists_quiet(path: Path) -> bool:
    """Like Path.exists(), but an unreadable path counts as absent.

    Path.exists() propagates PermissionError (EACCES is not in its
    ignored-errors list), which would abort a whole scan because of one
    unreadable directory.
    """
    try:
        return path.exists()
    except OSError:
        return False


def _require_listable(root: Path) -> None:
    """Raise a clean, catchable error if the scan root can't be listed."""
    try:
        with os.scandir(root):
            pass
    except (FileNotFoundError, NotADirectoryError):
        raise FileNotFoundError(f"path does not exist: {root}") from None
    except OSError as exc:
        raise PermissionError(f"path not accessible: {root}") from exc


def discover(roots: list[Path]) -> list[Repo]:
    """Return repos found under roots.

    - A root that is itself a repo yields just that repo.
    - Repos are not descended into, so nested clones and submodules
      don't double-count.
    - Junk directories in SKIP_DIRS are pruned.
    - Unreadable directories are skipped, never fatal.
    """
    found: list[Repo] = []
    seen: set[Path] = set()

    for root in roots:
        root = Path(root).expanduser().resolve()
        _require_listable(root)
        if _exists_quiet(root / ".git"):
            _add(found, seen, root)
            continue
        for dirpath, dirnames, _filenames in os.walk(root, followlinks=False):
            current = Path(dirpath)
            if _exists_quiet(current / ".git"):
                _add(found, seen, current)
                dirnames[:] = []  # never descend into a repo (submodules, nested clones)
                continue
            # current is not a repo: prune junk and catch repo children that
            # os.walk would skip — notably symlinked repos (followlinks=False)
            kept: list[str] = []
            for d in dirnames:
                if d in SKIP_DIRS:
                    continue
                if _exists_quiet(current / d / ".git"):
                    _add(found, seen, current / d)
                else:
                    kept.append(d)
            dirnames[:] = kept
    return sorted(found, key=lambda r: r.name.lower())


def _add(found: list[Repo], seen: set[Path], path: Path) -> None:
    if path in seen:
        return
    seen.add(path)
    found.append(Repo(path=path, name=path.name))
