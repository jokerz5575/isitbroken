"""Human (rich table) and machine (JSON) output."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from rich import box
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from . import __version__
from .checks.base import RepoReport, Status

GLYPH = {
    Status.PASS: "\u2713",
    Status.WARN: "\u26a0",
    Status.FAIL: "\u2717",
    Status.ERROR: "\u2717",
    Status.SKIP: "\u2013",
}
STYLE = {
    Status.PASS: "green",
    Status.WARN: "yellow",
    Status.FAIL: "red",
    Status.ERROR: "bold red",
    Status.SKIP: "dim",
}
LABEL = {
    Status.PASS: "ok",
    Status.WARN: "warn",
    Status.FAIL: "fail",
    Status.ERROR: "error",
    Status.SKIP: "skip",
}
_ORDER = (Status.PASS, Status.WARN, Status.FAIL, Status.ERROR, Status.SKIP)


def _age(days: float | None) -> str:
    if days is None:
        return "\u2014"
    if days < 1:
        return "<1d"
    return f"{int(days)}d"


def _check_names(reports: list[RepoReport]) -> list[str]:
    names: list[str] = []
    for report in reports:
        for result in report.results:
            if result.name not in names:
                names.append(result.name)
    return names


def render_table(reports: list[RepoReport], *, title: str | None = None) -> None:
    console = Console()
    check_names = _check_names(reports)

    table = Table(title=title, box=box.SIMPLE, header_style="bold")
    table.add_column("REPO", style="cyan", no_wrap=True)
    table.add_column("BRANCH", overflow="fold")
    for name in check_names:
        table.add_column(name.upper())
    table.add_column("AGE", justify="right")
    table.add_column("STATUS")

    for report in reports:
        git = report.get("git")
        age_days = git.details.get("age_days") if git else None
        age_cell = escape(_age(age_days))
        if git and git.details.get("stale"):
            age_cell = f"[yellow]{age_cell}[/]"

        cells = []
        for name in check_names:
            result = report.get(name)
            if result is None:
                cells.append("\u2014")
                continue
            text = escape(result.summary or GLYPH[result.status])
            cells.append(f"[{STYLE[result.status]}]{text}[/]")

        status = report.status
        status_cell = f"[{STYLE[status]}]{GLYPH[status]} {LABEL[status]}[/]"

        table.add_row(
            escape(report.repo.name),
            escape(report.branch),
            *cells,
            age_cell,
            status_cell,
        )

    console.print(table)
    console.print(_summary_line(reports))


def _summary_line(reports: list[RepoReport]) -> str:
    counts = {status: 0 for status in Status}
    for report in reports:
        counts[report.status] += 1
    parts = [f"[bold]{len(reports)} repos[/]"]
    for status in _ORDER:
        if counts[status]:
            parts.append(
                f"[{STYLE[status]}]{counts[status]} {GLYPH[status]} {LABEL[status]}[/]"
            )
    return " \u00b7 ".join(parts)


def render_json(reports: list[RepoReport], *, root: str) -> str:
    counts = {status: 0 for status in Status}
    for report in reports:
        counts[report.status] += 1
    payload = {
        "tool": "isitbroken",
        "version": __version__,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "root": str(root),
        "summary": {"total": len(reports), **{s.value: counts[s] for s in Status}},
        "repos": [
            {
                "name": report.repo.name,
                "path": str(report.repo.path),
                "branch": report.branch,
                "status": report.status.value,
                "checks": [
                    {
                        "name": result.name,
                        "status": result.status.value,
                        "summary": result.summary,
                        "details": result.details,
                    }
                    for result in report.results
                ],
            }
            for report in reports
        ],
    }
    return json.dumps(payload, indent=2, default=str)
