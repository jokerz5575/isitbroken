"""Run each repo's test suite — cached so unchanged repos are instant.

The cache key is (commit hash, deps mtime, worktree fingerprint): any edit
to tracked content, untracked source files, or dependency manifests
invalidates it, so a stale pass can never mask a real failure.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from itertools import islice
from pathlib import Path

from ..cache import Cache
from ..testfiles import find_test_files
from .base import Check, CheckResult, MAX_SUMMARY_LEN, Repo, Status

# Bump when run commands or result semantics change (invalidates all cache).
# v2: --tb=short (classification needs exception text), deps-not-installed and
#     no-tests-collected became WARN instead of FAIL
# v3: timeout budget is part of the key
# v4: recipe command-not-found (make/sh, Error 127) is WARN, not FAIL
# v5: details carry failed/passed counts (why evidence, changes counters)
# v6: test material with no runnable suite is WARN (WP1); runner chain grew
CACHE_VERSION = "tests-v6"

# Manifests whose mtime participates in the cache key.
DEPS_FILES = (
    "uv.lock",
    "poetry.lock",
    "Pipfile.lock",
    "requirements.txt",
    "requirements-dev.txt",
    "pyproject.toml",
    "setup.py",
    "setup.cfg",
    "tox.ini",
)

# Test-run artifacts that must not perturb the worktree fingerprint.
ARTIFACT_DIRS = frozenset(
    {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox"}
)
ARTIFACT_SUFFIXES = (".pyc", ".pyo")

TEST_TIMEOUT = 120.0
# passing/failing included for mocha-style runners: their counts are the
# evidence that keeps a real run out of the empty-suite warn
_COUNT_RE = re.compile(r"(\d+)\s+(passed|failed|errors?|skipped|xfailed|xpassed|passing|failing)")
_MISSING_MODULE_RE = re.compile(r"No module named ['\"]([^'\"]+)['\"]")
_PYTEST_MISSING = "No module named pytest"
# "Nothing ran" markers across runners (phpunit exits 0 on them, jest
# exits 1) — the verdict is WARN regardless of exit code (spec WP2b).
_NO_TESTS_RE = re.compile(r"no tests (executed|found|collected)|no test files", re.I)
# Evidence that tests did run: result lines (go prints "[no test files]"
# for untested packages alongside real ones) or the counts above.
_RESULT_LINE_RE = re.compile(r"^(?:ok|OK|PASS|FAIL|---)", re.M)
# Command-not-found failures: GNU make execs the recipe directly and reports
# `make: foo: No such file or directory` + `Error 127`; a shell recipe reports
# `sh: 1: foo: not found` / `bash: foo: command not found`.
_MAKE_ENOENT_RE = re.compile(r"make: (\S+): No such file or directory\s*$", re.M)
_SHELL_NOT_FOUND_RE = re.compile(r"(\S+): (?:command not found|not found)\s*$", re.M)
_MAKE_ERROR_127_RE = re.compile(r"Error 127")


class TestsCheck(Check):
    """Detect and run a repo's declared test suite (tox / make test / pytest)."""

    name = "tests"
    __test__ = False  # not a pytest test class

    def __init__(self, cache: Cache | None = None, timeout: float = TEST_TIMEOUT) -> None:
        self.cache = cache
        self.timeout = timeout

    def run(self, repo: Repo) -> CheckResult:
        commit = self._head(repo)
        if commit is None:
            # Unborn repo: no key to cache on; detection is cheap anyway.
            return self._detect_and_run(repo)

        key = self._cache_key(repo, commit)
        if self.cache is not None:
            hit = self.cache.get(str(repo.path), key)
            if hit is not None:
                return CheckResult(
                    self.name,
                    Status(hit.status),
                    hit.summary,
                    {**hit.details, "cached": True},
                )

        result = self._detect_and_run(repo)
        # Only verdicts the cache key determines are stored: PASS/FAIL/SKIP
        # depend on the tree at this commit (+ timeout, in the key), while
        # WARNs like "pytest not installed"/"deps not installed" and ERRORs
        # describe this machine or moment — caching them poisons healthy
        # environments until the commit changes.
        if self.cache is not None and result.status in (
            Status.PASS,
            Status.FAIL,
            Status.SKIP,
        ):
            self.cache.put(
                str(repo.path), key, result.status.value, result.summary, result.details
            )
        return result

    # -- suite detection ---------------------------------------------------

    def _detect(self, root: Path) -> tuple[str, list[str]] | None:
        if (root / "tox.ini").exists():
            return "tox", ["tox"]
        makefile = next(
            (root / n for n in ("Makefile", "makefile", "GNUmakefile") if (root / n).is_file()),
            None,
        )
        if makefile is not None and _make_test_target(makefile):
            return "make", ["make", "test"]
        # Ecosystem runners: only declared scripts / standard runner files
        # (design anti-goal — never "try X on everything").
        if _scripts_test(root / "package.json") is not None:
            return "npm", ["npm", "test"]
        if _scripts_test(root / "composer.json") is not None:
            return "composer", ["composer", "test"]
        if (root / "phpunit.xml").exists() or (root / "phpunit.xml.dist").exists():
            return "phpunit", _phpunit_cmd(root)
        if (root / "go.mod").exists():
            return "go", ["go", "test", "./..."]
        if _pytest_detectable(root):
            return "pytest", [
                *_pytest_python(root),
                "-m",
                "pytest",
                "-q",
                "--tb=short",  # need the exception text to classify failures
                "-p",
                "no:cacheprovider",
            ]
        return None

    def _detect_and_run(self, repo: Repo) -> CheckResult:
        started = time.monotonic()
        plan = self._detect(repo.path)
        if plan is None:
            # Test material with nothing to run it is "can't verify", not
            # "no tests" — shared knowledge from testfiles (spec WP1).
            material = find_test_files(repo.path)
            if material:
                n = len(material)
                return CheckResult(
                    self.name,
                    Status.WARN,
                    f"tests found ({n} file{'s' if n != 1 else ''}) but no runner",
                    {"cached": False, "test_files": n},
                )
            return CheckResult(self.name, Status.SKIP, "no tests detected", {"cached": False})
        runner, cmd = plan
        details: dict = {"runner": runner, "cached": False}

        try:
            proc = subprocess.run(
                cmd,
                cwd=repo.path,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=self.timeout,
            )
        except FileNotFoundError:
            return CheckResult(
                self.name, Status.WARN, f"{runner} not installed", details
            )
        except subprocess.TimeoutExpired:
            details["timeout"] = True
            return CheckResult(
                self.name,
                Status.FAIL,
                f"timed out after {self.timeout:g}s",
                details,
            )
        except OSError as exc:
            return CheckResult(
                self.name,
                Status.ERROR,
                f"cannot run {runner}: {exc}"[:MAX_SUMMARY_LEN],
                details,
            )

        output = (proc.stdout or "") + (proc.stderr or "")
        details.update(
            exit_code=proc.returncode,
            duration_s=round(time.monotonic() - started, 2),
            output_tail=output[-4000:],
        )
        counts = _count_map(output)
        if counts:
            # structured counts ride along as evidence (why) and
            # change counters (changes) — set whenever a run produced any
            details["failed"] = counts.get("failed", 0)
            details["passed"] = counts.get("passed", 0)
        if runner == "pytest" and _PYTEST_MISSING in output:
            return CheckResult(self.name, Status.WARN, "pytest not installed", details)
        # A fresh clone whose deps aren't installed dies at collection with
        # ModuleNotFoundError — that's "can't verify", not "tests are broken".
        missing = _MISSING_MODULE_RE.search(output)
        if missing and proc.returncode != 0:
            module = missing.group(1).split(".")[0]
            return CheckResult(
                self.name,
                Status.WARN,
                f"deps not installed (missing {module})",
                details,
            )
        # A recipe command that isn't on PATH (make/sh "not found", Error 127)
        # dies before any test runs — same "can't verify" as a missing runner,
        # not a failure of the suite.
        if proc.returncode != 0:
            not_found = _missing_command_summary(output)
            if not_found is not None:
                return CheckResult(self.name, Status.WARN, not_found, details)
        # "Nothing ran" is unverifiable regardless of the runner's exit code
        # (phpunit exits 0 on empty suites, jest exits 1 on "No tests found")
        # — but only when nothing proves tests ran: counts in the output or
        # result lines (a go monorepo prints "[no test files]" for untested
        # packages alongside real results).
        if _NO_TESTS_RE.search(output) and not counts and not _RESULT_LINE_RE.search(output):
            return CheckResult(self.name, Status.WARN, "no tests collected", details)
        if proc.returncode == 0:
            return CheckResult(self.name, Status.PASS, _counts(output) or "passed", details)
        if proc.returncode == 5:
            # pytest's "no tests collected" — nothing failed, nothing verified
            return CheckResult(
                self.name, Status.WARN, "no tests collected", details
            )
        return CheckResult(
            self.name,
            Status.FAIL,
            _counts(output) or f"failed (exit {proc.returncode})",
            details,
        )

    # -- cache key ---------------------------------------------------------

    def _head(self, repo: Repo) -> str | None:
        proc = subprocess.run(
            ["git", "-C", str(repo.path), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return proc.stdout.strip() if proc.returncode == 0 else None

    def _cache_key(self, repo: Repo, commit: str) -> str:
        digest = hashlib.sha256()
        # The timeout is verdict material: a timeout FAIL's summary embeds it,
        # so a 5s budget's "timed out" must never answer a 120s request.
        digest.update(
            f"{CACHE_VERSION}\0{commit}\0{self.timeout:g}\0"
            f"{self._deps_mtime(repo.path)}\0".encode()
        )
        digest.update(self._fingerprint(repo).encode())
        return digest.hexdigest()

    @staticmethod
    def _deps_mtime(root: Path) -> int:
        newest = 0
        for name in DEPS_FILES:
            try:
                newest = max(newest, int((root / name).stat().st_mtime))
            except OSError:
                continue
        return newest

    @staticmethod
    def _fingerprint(repo: Repo) -> str:
        """Hash of tracked changes + untracked source files (path/size/mtime)."""
        digest = hashlib.sha256()
        diff = subprocess.run(
            ["git", "-C", str(repo.path), "diff", "HEAD", "--no-ext-diff", "--no-color"],
            capture_output=True,
            timeout=15,
        )
        if diff.returncode == 0:
            digest.update(diff.stdout)
        others = subprocess.run(
            ["git", "-C", str(repo.path), "ls-files", "--others", "--exclude-standard", "-z"],
            capture_output=True,
            timeout=15,
        )
        if others.returncode == 0:
            for raw in sorted(others.stdout.split(b"\0")):
                if not raw:
                    continue
                rel = os.fsdecode(raw)
                parts = Path(rel).parts
                if any(p in ARTIFACT_DIRS for p in parts):
                    continue
                if rel.endswith(ARTIFACT_SUFFIXES):
                    continue
                try:
                    stat = (repo.path / rel).stat()
                except OSError:
                    continue
                digest.update(f"{rel}\0{stat.st_size}\0{stat.st_mtime_ns}\0".encode())
        return digest.hexdigest()


# -- detection helpers ------------------------------------------------------


def _make_test_target(path: Path) -> bool:
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return False
    return any(re.match(r"^[ \t]*test[ \t]*::?", line) for line in text.splitlines())


def _scripts_test(manifest: Path) -> str | None:
    """The declared `scripts.test`, or None (absent, malformed, or npm's
    `npm init` placeholder — which declares no suite)."""
    try:
        data = json.loads(manifest.read_text())
    except (OSError, ValueError):
        return None
    scripts = data.get("scripts") if isinstance(data, dict) else None
    script = scripts.get("test") if isinstance(scripts, dict) else None
    if not isinstance(script, str) or not script.strip():
        return None
    if "no test specified" in script:
        return None
    return script


def _phpunit_cmd(root: Path) -> list[str]:
    """Local phpunit wins over PATH — but only when it is a runnable file:
    anything else at that path is functionally a missing runner."""
    vendor = root / "vendor" / "bin" / "phpunit"
    if vendor.is_file() and os.access(vendor, os.X_OK):
        return [str(vendor)]
    return ["phpunit"]


def _missing_command_summary(output: str) -> str | None:
    """WARN summary for a command-not-found failure, else None.

    GNU make reports `make: foo: No such file or directory` + `Error 127`;
    a shell recipe reports `foo: not found` / `foo: command not found`.
    """
    match = _MAKE_ENOENT_RE.search(output) or _SHELL_NOT_FOUND_RE.search(output)
    if match:
        return f"{match.group(1)} not installed"
    return "test command not found" if _MAKE_ERROR_127_RE.search(output) else None


def _pytest_detectable(root: Path) -> bool:
    if (root / "pytest.ini").exists() or (root / "conftest.py").exists():
        return True
    pyproject = root / "pyproject.toml"
    if pyproject.is_file() and "[tool.pytest" in pyproject.read_text(errors="replace"):
        return True
    setup_cfg = root / "setup.cfg"
    if setup_cfg.is_file() and "[tool:pytest]" in setup_cfg.read_text(errors="replace"):
        return True
    for pattern in ("test_*.py", "*_test.py"):
        if any(root.glob(pattern)):
            return True
        for dirname in ("tests", "test"):
            directory = root / dirname
            if directory.is_dir() and any(islice(directory.rglob(pattern), 5)):
                return True
    return False


def _pytest_python(root: Path) -> list[str]:
    for candidate in (root / ".venv/bin/python", root / ".venv/bin/python3"):
        if candidate.exists():
            return [str(candidate)]
    return [sys.executable]


def _count_map(output: str) -> dict[str, int]:
    """`{label: count}` from the tail of the output (last occurrence wins)."""
    return {label: int(number) for number, label in _COUNT_RE.findall(output[-2000:])}


def _counts(output: str) -> str:
    """Extract '3 failed, 10 passed' style counts from the tail of the output."""
    found = _COUNT_RE.findall(output[-2000:])
    parts: list[str] = []
    for number, label in found:
        item = f"{number} {label}"
        if item not in parts:
            parts.append(item)
    return ", ".join(parts)
