"""Run checks across repos in parallel with a hard batch timeout."""

from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor, wait

from .checks.base import Check, CheckResult, Repo, RepoReport, MAX_SUMMARY_LEN, Status

log = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 120  # safety net; individual checks enforce their own timeouts


def run_all(
    repos: list[Repo],
    checks: list[Check],
    jobs: int | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[RepoReport]:
    """Run every check against every repo concurrently.

    Exceptions become ERROR results; anything still running after `timeout`
    becomes an ERROR 'timed out' result so one hung repo can't stall the
    whole report (checks also carry their own subprocess timeouts).
    """
    if not repos:
        return []
    workers = jobs or min(32, max(4, (os.cpu_count() or 4) * 2))
    reports: dict[Repo, list[CheckResult]] = {repo: [] for repo in repos}

    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        tasks = {
            pool.submit(_run_one, check, repo): (repo, check)
            for repo in repos
            for check in checks
        }
        done, not_done = wait(tasks, timeout=timeout)
        for future in done:
            repo, _check = tasks[future]
            reports[repo].append(future.result())
        for future in not_done:
            repo, check = tasks[future]
            reports[repo].append(
                CheckResult(check.name, Status.ERROR, f"timed out after {timeout:g}s")
            )
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    order = {check.name: i for i, check in enumerate(checks)}
    return [
        RepoReport(
            repo=repo,
            results=sorted(results, key=lambda r: order.get(r.name, 99)),
        )
        for repo, results in reports.items()
    ]


def _run_one(check: Check, repo: Repo) -> CheckResult:
    try:
        return check.run(repo)
    except Exception as exc:  # noqa: BLE001 — a crashing check must not kill the scan
        log.exception("check %s crashed on %s", check.name, repo.path)
        summary = f"{type(exc).__name__}: {exc}"
        return CheckResult(check.name, Status.ERROR, summary[:MAX_SUMMARY_LEN])
