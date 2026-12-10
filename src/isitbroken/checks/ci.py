"""CI check: the last GitHub Actions run for this branch and this commit.

One read-only API call per repo (fewer when cached). Auth comes from
GH_TOKEN / GITHUB_TOKEN, else the token `gh` already holds, else anonymous
(public repos work at 60 req/hr). Every "can't know" outcome — no
workflows, non-GitHub remote, rate limit, offline — is a SKIP, never a
guess. Only conclusive verdicts for an exact commit are cached: HEAD is
immutable, so a cached fail can't go stale, while transient states (run in
progress, rate limited) must be re-asked.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .. import __version__
from ..cache import Cache
from .base import Check, CheckResult, MAX_SUMMARY_LEN, Repo, Status

# Bump when key derivation or result semantics change.
CACHE_VERSION = "ci-v1"

API = "https://api.github.com"
CI_TIMEOUT = 15.0  # HTTP hang guard; the API answers in milliseconds
GH_TIMEOUT = 5.0  # `gh auth token` lookup
GIT_TIMEOUT = 15  # local git is fast — this is a hang guard
RUN_WINDOW = 20  # runs fetched per query, filtered to the branch

# GitHub's terminal conclusions, split by what they mean for the repo.
# The sets are the verb-map keys, so the two can't drift apart.
FAIL_VERB = {
    "failure": "failed",
    "timed_out": "timed out",
    "startup_failure": "startup failure",
}
WARN_VERB = {"cancelled": "cancelled", "action_required": "action required"}
FAIL_CONCLUSIONS = frozenset(FAIL_VERB)
WARN_CONCLUSIONS = frozenset(WARN_VERB)


class CiUnavailable(Exception):
    """Rate limit / network / auth — reported as SKIP with this reason."""

    def __init__(self, reason: str, details: dict | None = None) -> None:
        super().__init__(reason)
        self.details = details or {}


@dataclass(slots=True, frozen=True)
class _Run:
    head_sha: str
    status: str  # queued / in_progress / completed
    conclusion: str | None  # success / failure / cancelled / ...
    created_at: str
    workflow: str
    url: str


class CiCheck(Check):
    """Last GitHub Actions run for the current branch → pass / fail / skip."""

    name = "ci"

    def __init__(self, cache: Cache | None = None, timeout: float = CI_TIMEOUT) -> None:
        self.cache = cache
        self.timeout = timeout
        self._token: str | None = None
        self._token_resolved = False
        self._token_lock = threading.Lock()

    def run(self, repo: Repo) -> CheckResult:
        try:
            return self._evaluate(repo)
        except FileNotFoundError:
            return CheckResult(self.name, Status.ERROR, "git not found on PATH")
        except subprocess.TimeoutExpired:
            return CheckResult(
                self.name, Status.ERROR, f"git timed out after {GIT_TIMEOUT}s"
            )

    def _evaluate(self, repo: Repo) -> CheckResult:
        proc = self._git(repo, "remote", "-v")
        if proc.returncode != 0:
            msg = (proc.stderr or proc.stdout or "git remote failed").strip()
            first = (msg.splitlines() or ["git remote failed"])[0]
            return CheckResult(self.name, Status.ERROR, first[:MAX_SUMMARY_LEN])
        remotes = _remote_urls(proc.stdout)
        target = next((t for t in (_github_target(r) for r in remotes) if t), None)
        if target is None:
            reason = "no remote" if not remotes else "not on GitHub"
            return CheckResult(self.name, Status.SKIP, reason)

        branch_proc = self._git(repo, "branch", "--show-current")
        branch = branch_proc.stdout.strip() if branch_proc.returncode == 0 else ""
        if not branch:
            return CheckResult(self.name, Status.SKIP, "detached HEAD")

        # Local shortcut: no workflow files, no CI. (Workflows on the default
        # branch apply to every branch, but a branch this old predating them
        # has no runs to find either — and SKIP never outranks a real verdict.)
        if not _has_workflows(repo.path):
            return CheckResult(self.name, Status.SKIP, "no GitHub Actions")

        head_proc = self._git(repo, "rev-parse", "HEAD")
        if head_proc.returncode != 0:
            return CheckResult(self.name, Status.SKIP, "no commits")
        sha = head_proc.stdout.strip()

        key = self._cache_key(target, branch, sha)
        if self.cache is not None:
            hit = self.cache.get(str(repo.path), key)
            if hit is not None:
                return CheckResult(
                    self.name,
                    Status(hit.status),
                    hit.summary,
                    {**hit.details, "cached": True},
                )

        try:
            runs = self._runs(target, branch)
        except CiUnavailable as exc:
            return CheckResult(self.name, Status.SKIP, str(exc), dict(exc.details))

        result = self._classify(runs, target, branch, sha)
        # Only an exact-commit PASS/FAIL is immutable; WARNs (in progress,
        # branch moved on) must be re-asked next scan.
        if self.cache is not None and result.status in (Status.PASS, Status.FAIL):
            self.cache.put(
                str(repo.path), key, result.status.value, result.summary, result.details
            )
        return result

    # -- classification ----------------------------------------------------

    def _classify(
        self, runs: list[_Run], target: str, branch: str, sha: str
    ) -> CheckResult:
        if not runs:
            return CheckResult(
                self.name,
                Status.SKIP,
                "no runs for this branch",
                {"github": target, "branch": branch},
            )
        head = [r for r in runs if r.head_sha == sha]
        if not head:
            # CI exists and ran — just never for this commit (unpushed,
            # [skip ci], branch behind). The repo's HEAD is unverified.
            latest = runs[0]
            return CheckResult(
                self.name,
                Status.WARN,
                "no run for HEAD",
                {
                    **_run_details(target, branch, latest),
                    "note": "latest run is for a different commit",
                },
            )
        failed = [r for r in head if r.conclusion in FAIL_CONCLUSIONS]
        if failed:
            run = failed[0]
            return CheckResult(
                self.name,
                Status.FAIL,
                _phrase(FAIL_VERB.get(run.conclusion or "", "failed"), run),
                _run_details(target, branch, run),
            )
        running = [r for r in head if r.status != "completed"]
        if running:
            return CheckResult(
                self.name,
                Status.WARN,
                "run in progress",
                _run_details(target, branch, running[0]),
            )
        warned = [r for r in head if r.conclusion in WARN_CONCLUSIONS]
        if warned:
            run = warned[0]
            return CheckResult(
                self.name,
                Status.WARN,
                _phrase(WARN_VERB.get(run.conclusion or "", "warned"), run),
                _run_details(target, branch, run),
            )
        passed = [r for r in head if r.conclusion == "success"]
        if passed:
            run = passed[0]
            return CheckResult(
                self.name,
                Status.PASS,
                _phrase("passed", run),
                _run_details(target, branch, run),
            )
        # Every run for HEAD was skipped or neutral — nothing was verified.
        return CheckResult(
            self.name, Status.SKIP, "runs skipped", _run_details(target, branch, head[0])
        )

    # -- GitHub API --------------------------------------------------------

    def _runs(self, target: str, branch: str) -> list[_Run]:
        """Recent workflow runs on `branch`. Raises CiUnavailable when unknowable."""
        query = urllib.parse.urlencode({"branch": branch, "per_page": RUN_WINDOW})
        request = urllib.request.Request(
            f"{API}/repos/{target}/actions/runs?{query}",
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": f"isitbroken/{__version__}",
            },
        )
        token = self._auth_token()
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 429):
                if exc.headers.get("X-RateLimit-Remaining") == "0":
                    raise CiUnavailable("GitHub rate limited") from None
                raise CiUnavailable(f"GitHub API error ({exc.code})") from None
            if exc.code == 404:
                # GitHub 404s private repos for anonymous callers
                raise CiUnavailable("GitHub repo not found (private?)") from None
            raise CiUnavailable(f"GitHub API error ({exc.code})") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise CiUnavailable(
                "cannot reach GitHub", {"error": _reason(exc)}
            ) from None
        except json.JSONDecodeError:
            raise CiUnavailable("bad response from GitHub") from None
        raw = payload.get("workflow_runs") if isinstance(payload, dict) else None
        if not isinstance(raw, list):
            raise CiUnavailable("bad response from GitHub")
        return [
            _Run(
                head_sha=str(item.get("head_sha") or ""),
                status=str(item.get("status") or ""),
                conclusion=(item.get("conclusion") or None),
                created_at=str(item.get("created_at") or ""),
                workflow=str(item.get("name") or "?"),
                url=str(item.get("html_url") or ""),
            )
            for item in raw
            if isinstance(item, dict)
        ]

    def _auth_token(self) -> str | None:
        """GH_TOKEN / GITHUB_TOKEN, else the token gh already holds, else none."""
        with self._token_lock:
            if not self._token_resolved:
                token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
                if not token and shutil.which("gh") is not None:
                    try:
                        proc = subprocess.run(
                            ["gh", "auth", "token"],
                            capture_output=True,
                            text=True,
                            timeout=GH_TIMEOUT,
                        )
                        if proc.returncode == 0:
                            token = proc.stdout.strip() or None
                    except (OSError, subprocess.TimeoutExpired):
                        token = None
                self._token = token
                self._token_resolved = True
            return self._token

    # -- plumbing ----------------------------------------------------------

    def _git(self, repo: Repo, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo.path), *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
        )

    @staticmethod
    def _cache_key(target: str, branch: str, sha: str) -> str:
        digest = hashlib.sha256()
        digest.update(f"{CACHE_VERSION}\0{target}\0{branch}\0{sha}".encode())
        return digest.hexdigest()


# -- helpers -----------------------------------------------------------------


def _remote_urls(output: str) -> list[str]:
    """URLs from `git remote -v`, deduped (fetch/push lines repeat)."""
    urls: list[str] = []
    seen: set[str] = set()
    for line in output.splitlines():
        if "\t" not in line:
            continue
        url = line.split("\t", 1)[1].split(" ", 1)[0]
        if url and url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def _github_target(url: str) -> str | None:
    """'owner/repo' for any github.com remote shape, else None."""
    url = url.strip()
    if not url:
        return None
    if "@" in url and "://" not in url:
        # scp-like: git@github.com:owner/repo.git
        host, sep, path = url.split("@", 1)[1].partition(":")
        if not sep:
            return None
    else:
        m = re.match(
            r"^[a-z][a-z0-9+.-]*://(?:[^@/\s]+@)?([^:/]+)(?::\d+)?/(.+)$", url
        )
        if m is None:
            return None
        host, path = m.group(1), m.group(2)
    if host.lower().removeprefix("www.") != "github.com":
        return None
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")]
    if path.count("/") != 1:
        return None
    owner, _, name = path.partition("/")
    if not owner or not name:
        return None
    return f"{owner}/{name}"


def _has_workflows(root: Path) -> bool:
    """True when .github/workflows holds a workflow file — or when we can't
    prove otherwise (unreadable dir defers to the API instead of guessing)."""
    directory = root / ".github" / "workflows"
    if not directory.is_dir():
        return False
    try:
        return any(
            p.suffix in (".yml", ".yaml") for p in directory.iterdir() if p.is_file()
        )
    except OSError:
        return True


def _run_details(target: str, branch: str, run: _Run) -> dict:
    return {
        "github": target,
        "branch": branch,
        "workflow": run.workflow,
        "status": run.status,
        "conclusion": run.conclusion,
        "sha": run.head_sha[:12],
        "url": run.url,
        "age_days": _round_age(_age_days(run.created_at)),
    }


def _phrase(verb: str, run: _Run) -> str:
    return f"{verb} {_ago(_age_days(run.created_at))}".rstrip()


def _age_days(iso: str) -> float | None:
    try:
        when = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (datetime.now(timezone.utc) - when).total_seconds() / 86400


def _round_age(days: float | None) -> float | None:
    return None if days is None else round(days, 1)


def _ago(days: float | None) -> str:
    if days is None:
        return ""
    if days * 24 < 1:
        return "<1h ago"
    if days < 1:
        return f"{int(days * 24)}h ago"
    return f"{int(days)}d ago"


def _reason(exc: BaseException) -> str:
    inner = getattr(exc, "reason", exc)
    return (str(inner) or type(inner).__name__)[:MAX_SUMMARY_LEN]
