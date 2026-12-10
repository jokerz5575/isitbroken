"""Git state check: dirty / unpushed / behind / stale / no remote."""

from __future__ import annotations

import subprocess
import time

from .base import Check, CheckResult, MAX_SUMMARY_LEN, Repo, Status

GIT_TIMEOUT = 15  # seconds; local git is fast — this is a hang guard


class GitCheck(Check):
    """Read-only snapshot of a repo's git health.

    NOTE for anything that needs attention (dirty, unpushed, behind,
    no remote, stale, no commits); PASS when nothing is off.
    """

    name = "git"

    def __init__(self, stale_days: int = 30) -> None:
        self.stale_days = stale_days

    def _git(self, repo: Repo, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo.path), *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT,
        )

    def run(self, repo: Repo) -> CheckResult:
        try:
            status = self._git(repo, "status", "--porcelain")
        except FileNotFoundError:
            return CheckResult(self.name, Status.ERROR, "git not found on PATH")
        except subprocess.TimeoutExpired:
            return CheckResult(
                self.name, Status.ERROR, f"git status timed out after {GIT_TIMEOUT}s"
            )
        if status.returncode != 0:
            msg = (status.stderr or status.stdout or "git status failed").strip()
            first = (msg.splitlines() or ["git status failed"])[0]
            return CheckResult(self.name, Status.ERROR, first[:MAX_SUMMARY_LEN])

        details: dict = {}
        problems: list[str] = []

        # Working tree
        dirty = sum(1 for line in status.stdout.splitlines() if line.strip())
        details["dirty"] = dirty
        if dirty:
            problems.append(f"\u25cf{dirty}")

        # Branch / HEAD
        branch = self._git(repo, "branch", "--show-current").stdout.strip()
        if not branch:
            sha = self._git(repo, "rev-parse", "--short", "HEAD")
            branch = sha.stdout.strip() if sha.returncode == 0 else "(detached)"
        details["branch"] = branch

        # Remotes & push state
        remotes = self._git(repo, "remote").stdout.split()
        details["has_remote"] = bool(remotes)
        if not remotes:
            problems.append("no remote")
        else:
            upstream = self._git(repo, "rev-parse", "--abbrev-ref", "@{upstream}")
            if upstream.returncode != 0:
                details["ahead"] = None
                details["behind"] = None
                problems.append("no upstream")
            else:
                counts = self._git(
                    repo, "rev-list", "--count", "--left-right", "@{upstream}...HEAD"
                )
                if counts.returncode == 0:
                    behind_s, ahead_s = counts.stdout.split()
                    behind, ahead = int(behind_s), int(ahead_s)
                    details["ahead"] = ahead
                    details["behind"] = behind
                    if ahead and behind:
                        problems.append(f"\u21c5 {ahead}\u2191/{behind}\u2193")
                    elif ahead:
                        problems.append(f"\u2191{ahead}")
                    elif behind:
                        problems.append(f"\u2193{behind}")

        # Age / staleness
        log = self._git(repo, "log", "-1", "--format=%ct")
        if log.returncode == 0:
            ts = int(log.stdout.strip())
            age_days = (time.time() - ts) / 86400
            details["last_commit_unix"] = ts
            details["age_days"] = round(age_days, 1)
            details["stale"] = age_days > self.stale_days
            if details["stale"]:
                problems.append(f"stale {int(age_days)}d")
        else:
            # Unborn branch: no commits yet
            details["age_days"] = None
            details["stale"] = False
            problems.append("no commits")

        summary = " ".join(problems) if problems else "clean"
        result_status = Status.PASS if not problems else Status.NOTE
        return CheckResult(self.name, result_status, summary, details)
