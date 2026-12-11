"""Command line interface for isitbroken."""

from __future__ import annotations

import argparse
import math
import os
import signal
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .cache import Cache
from .checks import CiCheck, DepsCheck, GapsCheck, GitCheck, TestsCheck
from .checks.base import Check, RepoReport, Status
from .checks.ci import CI_TIMEOUT
from .discover import discover
from .history import History
from .render import build_payload, render_changes, render_json, render_table, render_why
from .report import render_report
from .runner import run_all

_COMMANDS = frozenset({"doctor", "check", "why", "changes", "report"})
_NO_INJECT = frozenset({"-h", "--help", "--version"})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="isitbroken",
        description=(
            "One command that tells you which of your side projects are "
            "actually broken \u2014 not just dirty."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    doctor = sub.add_parser("doctor", help="scan repos under a path and report health (default)")
    _add_scan_args(doctor, default_path=".")

    check = sub.add_parser("check", help="check a single repo (or a folder of them)")
    _add_scan_args(check, default_path=None)

    why = sub.add_parser("why", help="show the evidence behind one repo's verdict")
    _add_scan_args(why, default_path=None, output_flags=False)

    changes = sub.add_parser(
        "changes", help="what changed since a baseline (needs scan history)"
    )
    _add_scan_args(changes, default_path=".", output_flags=False, strict=False)
    changes.add_argument(
        "--days", type=int, default=7, metavar="N", help="compare against N days ago (default: 7)"
    )

    report = sub.add_parser("report", help="the weekly markdown digest (needs scan history)")
    _add_scan_args(report, default_path=".", output_flags=False, strict=False)
    report.add_argument(
        "--days", type=int, default=7, metavar="N", help="compare against N days ago (default: 7)"
    )

    return parser


def _add_scan_args(
    parser: argparse.ArgumentParser,
    default_path: str | None,
    *,
    output_flags: bool = True,
    strict: bool = True,
) -> None:
    if default_path is not None:
        parser.add_argument(
            "path",
            nargs="?",
            default=default_path,
            help="directory to scan (default: current directory)",
        )
    else:
        parser.add_argument("path", help="repo or directory to check")
    if output_flags:
        parser.add_argument("--json", action="store_true", help="machine-readable JSON output")
    parser.add_argument(
        "--stale-days",
        type=int,
        default=30,
        metavar="N",
        help="days since last commit before a repo is stale (default: 30)",
    )
    if strict:
        parser.add_argument(
            "--strict",
            action="store_true",
            help="treat notes and warnings as failures (exit 1 and --attention)",
        )
    parser.add_argument("--jobs", type=int, default=None, metavar="N", help="parallel workers (default: auto)")
    parser.add_argument(
        "--timeout",
        type=float,
        default=120,
        metavar="S",
        help="per-check timeout in seconds (default: 120)",
    )
    if output_flags:
        parser.add_argument(
            "--attention",
            action="store_true",
            help="only show repos that need attention (warn/fail/error; --strict adds notes)",
        )
    parser.add_argument(
        "--no-tests",
        action="store_true",
        help="skip running test suites",
    )
    parser.add_argument(
        "--no-deps",
        action="store_true",
        help="skip the dependency audit (pip-audit / outdated)",
    )
    parser.add_argument(
        "--no-ci",
        action="store_true",
        help="skip the GitHub Actions status check",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="ignore the result cache and re-run everything",
    )


def _normalize_argv(argv: list[str]) -> list[str]:
    """Allow flag-first usage: `isitbroken --json ~/code` -> `doctor --json ~/code`."""
    if not argv:
        return ["doctor"]
    if argv[0] in _COMMANDS or argv[0] in _NO_INJECT:
        return argv
    return ["doctor", *argv]


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except KeyboardInterrupt:
        # Ctrl-C: a clean one-liner, never a raw traceback. A second Ctrl-C
        # (users mash it when nothing seems to happen) must not interrupt
        # the exit itself.
        try:
            signal.signal(signal.SIGINT, signal.SIG_IGN)
        except ValueError:  # not the main thread (library use) — nothing to reset
            pass
        print("interrupted", file=sys.stderr)
        sys.stdout.flush()
        sys.stderr.flush()
        # Hard exit: worker threads may still be blocked in a test run, and
        # a normal sys.exit would hang at interpreter shutdown joining them.
        os._exit(130)


def _main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:]) if argv is None else list(argv)
    args = build_parser().parse_args(_normalize_argv(raw))

    if (err := _validate(args)) is not None:
        print(f"error: {err}", file=sys.stderr)
        return 2

    path = Path(args.path).expanduser()
    try:
        if path.exists() and not path.is_dir():
            print(f"error: not a directory: {path}", file=sys.stderr)
            return 2
    except OSError:
        pass  # unreadable — discover() reports it as a clean error
    try:
        repos = discover([path])
    except (FileNotFoundError, PermissionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not repos:
        if getattr(args, "json", False):
            print(render_json([], root=str(path.resolve())))
        else:
            print(f"no git repositories found under {path}", file=sys.stderr)
        return 0

    if args.command == "why" and len(repos) > 1:
        names = ", ".join(r.name for r in repos[:10])
        extra = ", …" if len(repos) > 10 else ""
        print(
            f"error: why takes a single repo (found {len(repos)}: {names}{extra})"
            " — run `check` for the overview",
            file=sys.stderr,
        )
        return 2

    cache = None if args.no_cache else Cache()  # one store, both checks
    checks: list[Check] = [GitCheck(stale_days=args.stale_days)]
    if not args.no_tests:
        checks.append(TestsCheck(cache=cache, timeout=args.timeout))
    if not args.no_deps:
        checks.append(DepsCheck(cache=cache, timeout=args.timeout))
    if not args.no_ci:
        # CI is an API call, not a build: honor small --timeout values but
        # never wait the full suite-running default on a network request
        checks.append(CiCheck(cache=cache, timeout=min(args.timeout, CI_TIMEOUT)))
    checks.append(GapsCheck())
    # batch timeout gets slack over the per-check timeout so checks classify
    # their own timeouts (FAIL) instead of the runner (ERROR)
    reports = run_all(repos, checks, jobs=args.jobs, timeout=args.timeout + 10)

    recorded = _maybe_record(args, path, reports)

    if args.command == "changes":
        return _cmd_changes(args, path, reports, recorded)
    if args.command == "report":
        return _cmd_report(args, path, reports, recorded)

    if getattr(args, "attention", False):
        threshold = Status.NOTE if args.strict else Status.WARN
        reports = [r for r in reports if r.status.rank >= threshold.rank]

    if args.command == "why":
        render_why(reports[0])
    elif getattr(args, "json", False):
        print(render_json(reports, root=str(path.resolve())))
    else:
        render_table(reports, title=f"isitbroken \u00b7 {path.resolve()}")

    # exit contract: fail/error always exit 1; --strict promotes warn/note too
    if any(r.status in (Status.FAIL, Status.ERROR) for r in reports):
        return 1
    if args.strict and any(r.status in (Status.WARN, Status.NOTE) for r in reports):
        return 1
    return 0


def _maybe_record(args: argparse.Namespace, path: Path, reports: list[RepoReport]) -> bool:
    """Record one history snapshot; best-effort — never fail the scan.

    Skipped for --no-cache and partial (any --no-*) runs so history never
    holds a partial verdict set, and silently skipped when the store
    itself is broken (locked, full, read-only): telemetry is never worth
    losing a scan that already succeeded.
    """
    if args.no_cache or args.no_tests or args.no_deps or args.no_ci:
        return False
    try:
        root_str = str(path.resolve())
        History().record(root_str, build_payload(reports, root_str))
        return True
    except sqlite3.Error:
        return False


def _cmd_changes(
    args: argparse.Namespace, path: Path, reports: list[RepoReport], recorded: bool
) -> int:
    """Diff the fresh scan against the baseline; a report, so always rc 0."""
    changes, unchanged, since_label = _baseline_diff(args, path, reports, recorded)
    if not changes and not unchanged:
        print(since_label)  # the honest no-baseline (or unavailable) message
        return 0
    render_changes(changes, unchanged=unchanged, since_label=since_label)
    return 0


def _cmd_report(
    args: argparse.Namespace, path: Path, reports: list[RepoReport], recorded: bool
) -> int:
    """The weekly markdown digest; a report, so always rc 0."""
    changes, unchanged, since_label = _baseline_diff(args, path, reports, recorded)
    root_str = str(path.resolve())
    payload = build_payload(reports, root_str)
    print(
        render_report(
            summary=payload["summary"],
            changes=changes,
            unchanged=unchanged,
            attention=[r for r in reports if r.status.rank >= Status.WARN.rank],
            since_label=since_label,
            root=root_str,
            generated=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        )
    )
    return 0


def _baseline_diff(
    args: argparse.Namespace, path: Path, reports: list[RepoReport], recorded: bool
) -> tuple[list, int, str]:
    """(changes, unchanged, since_label) of the fresh scan against history.

    "No baseline" means no snapshot other than the one this invocation may
    have recorded — and the message says honestly whether this scan was
    recorded. A broken store degrades to an honest label, never a crash.
    """
    root_str = str(path.resolve())
    try:
        hist = History()
        if len(hist.snapshots()) <= (1 if recorded else 0):
            label = (
                "no baseline yet — this scan is recorded; ask again after your next scan"
                if recorded
                else "no baseline yet — this run skipped recording (--no-cache or --no-*); "
                "run a full cached scan to start history"
            )
            return [], 0, label
        cutoff = time.time() - args.days * 86400
        changes = hist.changes(path, cutoff, build_payload(reports, root_str))
    except sqlite3.Error as exc:
        return [], 0, f"history unavailable: {exc}"
    moved = {c.path for c in changes}
    unchanged = sum(1 for r in reports if str(r.repo.path) not in moved)
    return changes, unchanged, f"last {args.days} days"


def _validate(args: argparse.Namespace) -> str | None:
    """Reject hostile/accidental flag values with a usage error (rc=2)."""
    if args.jobs is not None and args.jobs < 1:
        return f"--jobs must be >= 1 (got {args.jobs})"
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        # inf/nan parse as floats and would crash run_all (OverflowError)
        # or emit 'timed out after nans' verdicts
        return f"--timeout must be > 0 and finite (got {args.timeout:g})"
    if args.stale_days < 0:
        return f"--stale-days must be >= 0 (got {args.stale_days})"
    if getattr(args, "days", 0) < 0:
        return f"--days must be >= 0 (got {args.days})"
    return None


if __name__ == "__main__":
    raise SystemExit(main())
