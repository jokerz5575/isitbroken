"""Command line interface for isitbroken."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .cache import Cache
from .checks import DepsCheck, GapsCheck, GitCheck, TestsCheck
from .checks.base import Status
from .discover import discover
from .render import render_json, render_table
from .runner import run_all

COMMANDS = frozenset({"doctor", "check"})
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

    return parser


def _add_scan_args(parser: argparse.ArgumentParser, default_path: str | None) -> None:
    if default_path is not None:
        parser.add_argument(
            "path",
            nargs="?",
            default=default_path,
            help="directory to scan (default: current directory)",
        )
    else:
        parser.add_argument("path", help="repo or directory to check")
    parser.add_argument("--json", action="store_true", help="machine-readable JSON output")
    parser.add_argument(
        "--stale-days",
        type=int,
        default=30,
        metavar="N",
        help="days since last commit before a repo is stale (default: 30)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit 1 on warnings too, not just failures",
    )
    parser.add_argument("--jobs", type=int, default=None, metavar="N", help="parallel workers (default: auto)")
    parser.add_argument(
        "--timeout",
        type=float,
        default=120,
        metavar="S",
        help="whole-scan timeout in seconds (default: 120)",
    )
    parser.add_argument(
        "--attention",
        action="store_true",
        help="only show repos that need attention (warn/fail/error)",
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
        "--no-cache",
        action="store_true",
        help="ignore the result cache and re-run everything",
    )


def _normalize_argv(argv: list[str]) -> list[str]:
    """Allow flag-first usage: `isitbroken --json ~/code` -> `doctor --json ~/code`."""
    if not argv:
        return ["doctor"]
    if argv[0] in COMMANDS or argv[0] in _NO_INJECT:
        return argv
    return ["doctor", *argv]


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:]) if argv is None else list(argv)
    args = build_parser().parse_args(_normalize_argv(raw))

    path = Path(args.path).expanduser()
    try:
        repos = discover([path])
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not repos:
        print(f"no git repositories found under {path}", file=sys.stderr)
        return 0

    checks: list = [GitCheck(stale_days=args.stale_days)]
    if not args.no_tests:
        cache = None if args.no_cache else Cache()
        checks.append(TestsCheck(cache=cache, timeout=args.timeout))
    if not args.no_deps:
        # deps audit hits the network; share the same cache file, separate keys
        checks.append(DepsCheck(cache=None if args.no_cache else Cache()))
    checks.append(GapsCheck())
    reports = run_all(repos, checks, jobs=args.jobs, timeout=args.timeout)

    if args.attention:
        reports = [r for r in reports if r.status.rank >= Status.WARN.rank]

    if args.json:
        print(render_json(reports, root=str(path.resolve())))
    else:
        render_table(reports, title=f"isitbroken \u00b7 {path.resolve()}")

    failed = any(r.status in (Status.FAIL, Status.ERROR) for r in reports)
    warned = any(r.status is Status.WARN for r in reports)
    return 1 if (failed or (args.strict and warned)) else 0


if __name__ == "__main__":
    raise SystemExit(main())
