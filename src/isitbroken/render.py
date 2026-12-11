"""Human (rich table) and machine (JSON) output."""

from __future__ import annotations

import io
import json
import re
from datetime import datetime, timezone

from rich import box
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from . import __version__
from .checks.base import CheckResult, RepoReport, Status
from .history import Change

GLYPH = {
    Status.PASS: "\u2713",
    Status.NOTE: "\u2139",
    Status.WARN: "\u26a0",
    Status.FAIL: "\u2717",
    Status.ERROR: "\u2717",
    Status.SKIP: "\u2013",
}
STYLE = {
    Status.PASS: "green",
    Status.NOTE: "dim cyan",
    Status.WARN: "yellow",
    Status.FAIL: "red",
    Status.ERROR: "bold red",
    Status.SKIP: "dim",
}
LABEL = {
    Status.PASS: "ok",
    Status.NOTE: "note",
    Status.WARN: "warn",
    Status.FAIL: "fail",
    Status.ERROR: "error",
    Status.SKIP: "skip",
}
_ORDER = (Status.PASS, Status.NOTE, Status.WARN, Status.FAIL, Status.ERROR, Status.SKIP)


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


def render_table(
    reports: list[RepoReport], *, title: str | None = None, width: int | None = None
) -> None:
    """Print the rich table; auto-selects compact layout on narrow terminals.

    The full 8-column table is only used when it *measures* to fit — otherwise
    rows would be ellipsis-crushed. `width` overrides terminal detection (tests).
    """
    console = Console(width=width) if width else Console()
    full = _build_full(reports, title)
    if _measure(full) <= console.width:
        console.print(full)
    else:
        console.print(_build_compact(reports, title, console.width))
    console.print(_summary_line(reports))


def _measure(table: Table) -> int:
    """Exact rendered width of a table when nothing wraps (no ANSI codes)."""
    buf = io.StringIO()
    probe = Console(width=10_000, file=buf, color_system=None)
    probe.print(table)
    return max((len(line) for line in buf.getvalue().splitlines()), default=0)


def _age_cell(git: CheckResult | None) -> str:
    age_days = git.details.get("age_days") if git else None
    cell = escape(_age(age_days))
    if git and git.details.get("stale"):
        return f"[dim cyan]{cell}[/]"
    return cell


def _build_full(reports: list[RepoReport], title: str | None) -> Table:
    check_names = _check_names(reports)

    table = Table(title=title, box=box.SIMPLE, header_style="bold")
    table.add_column("REPO", style="cyan", no_wrap=True, overflow="ellipsis")
    table.add_column("BRANCH", no_wrap=True, overflow="ellipsis")
    for name in check_names:
        table.add_column(name.upper(), no_wrap=True, overflow="ellipsis")
    table.add_column("AGE", justify="right", no_wrap=True)
    table.add_column("STATUS", no_wrap=True)

    for report in reports:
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
            _age_cell(report.get("git")),
            status_cell,
        )
    return table


def _build_compact(
    reports: list[RepoReport], title: str | None, console_width: int
) -> Table:
    """Narrow terminals: REPO · FINDINGS · AGE · STATUS, one line per repo."""
    # natural widths of the fixed columns — headers included, since rich
    # counts cell padding *inside* max_width
    repo_w = max(4, min(26, max((len(r.repo.name) for r in reports), default=4)))
    age_w = max(
        3,
        max(
            [
                len(_age(r.get("git").details.get("age_days") if r.get("git") else None))
                for r in reports
            ]
            or [3],
        ),
    )
    status_w = max(
        6,
        max((len(f"{GLYPH[r.status]} {LABEL[r.status]}") for r in reports), default=6),
    )
    padding = 2 * 4  # four columns, one space each side
    edge = 4  # table edge padding + slack so rich never has to squeeze

    def build(findings_w: int) -> Table:
        table = Table(title=title, box=box.SIMPLE, header_style="bold")
        table.add_column(
            "REPO", style="cyan", no_wrap=True, overflow="ellipsis", max_width=repo_w
        )
        table.add_column(
            "FINDINGS", no_wrap=True, overflow="ellipsis", max_width=findings_w
        )
        table.add_column("AGE", justify="right", no_wrap=True)
        table.add_column("STATUS", no_wrap=True)

        for report in reports:
            # notes and above rise to the compact view; skips and passes
            # are one keystroke away in --json or a wider terminal
            findings = [
                (r.status, r.summary or GLYPH[r.status])
                for r in report.results
                if r.status.rank >= Status.NOTE.rank
            ]
            if findings:
                cell = " \u00b7 ".join(
                    f"[{STYLE[status]}]{escape(text)}[/]" for status, text in findings
                )
            else:
                cell = "[dim]\u2014[/]"

            status = report.status
            table.add_row(
                escape(report.repo.name),
                cell,
                _age_cell(report.get("git")),
                f"[{STYLE[status]}]{GLYPH[status]} {LABEL[status]}[/]",
            )
        return table

    findings_w = max(
        30, console_width - repo_w - age_w - status_w - padding - edge
    )
    table = build(findings_w)
    # hand-budgeting is guesswork (rich shrinks proportionally when it must):
    # measure for real and take the excess out of FINDINGS
    excess = _measure(table) - console_width
    if excess > 0:
        table = build(max(30, findings_w - excess))
    return table


def _counts_by_status(reports: list[RepoReport]) -> dict[Status, int]:
    counts = {status: 0 for status in Status}
    for report in reports:
        counts[report.status] += 1
    return counts


def _summary_line(reports: list[RepoReport]) -> str:
    counts = _counts_by_status(reports)
    n = len(reports)
    parts = [f"[bold]{n} repo{'' if n == 1 else 's'}[/]"]
    for status in _ORDER:
        if counts[status]:
            parts.append(
                f"[{STYLE[status]}]{counts[status]} {GLYPH[status]} {LABEL[status]}[/]"
            )
    return " \u00b7 ".join(parts)


def build_payload(reports: list[RepoReport], root: str) -> dict:
    """The scan document both `render_json` and history snapshots store."""
    counts = _counts_by_status(reports)
    return {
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


def render_json(reports: list[RepoReport], *, root: str) -> str:
    return json.dumps(build_payload(reports, root), indent=2, default=str)


# -- changes: what moved -----------------------------------------------------

def _status_glyph(value: str | None) -> str:
    try:
        return GLYPH[Status(value)]
    except (ValueError, TypeError):
        return " "


def render_changes(changes: list[Change], unchanged: int, since_label: str) -> None:
    """One line per moved repo: `✗→✓ vigil  tests: fail → pass`."""
    console = Console()
    console.print(f"[bold]Changed[/] ({escape(since_label)})")
    for c in changes:
        parts = ([c.kind] if c.kind != "changed" else []) + list(c.lines)
        note = " · ".join(parts) or "(changed)"
        console.print(
            f"  {_status_glyph(c.before)}→{_status_glyph(c.after)} "
            f"{escape(c.repo)}  [dim]{escape(note)}[/]"
        )
    console.print(f"[dim]{unchanged} unchanged[/]")


# -- why: the evidence view --------------------------------------------------

_FAILED_TEST_RE = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.M)


def _failed_tests(output_tail: str, limit: int = 5) -> tuple[list[str], int]:
    """(capped failing test names, total found) from pytest summary lines."""
    names = _FAILED_TEST_RE.findall(output_tail)
    return names[:limit], len(names)


def _why_evidence(result: CheckResult) -> list[str]:
    """Extra facts behind one check's verdict (spec WP1 evidence rules).

    Evidence only — whatever is already collected. A check with nothing to
    add contributes nothing; the tail fallback shows raw output only when
    the verdict says something went wrong and no test name parses.
    """
    d = result.details
    if result.name == "tests":
        tail = str(d.get("output_tail") or "")
        names, total = _failed_tests(tail)
        if names:
            lines = list(names)
            if total > len(names):
                lines.append(f"…and {total - len(names)} more")
            return lines
        if tail and result.status in (Status.WARN, Status.FAIL, Status.ERROR):
            return tail.splitlines()[-5:]
        return []
    if result.name == "deps":
        lines = [str(v) for v in d.get("vulnerabilities") or []]
        if d.get("outdated_names"):
            lines.append("outdated: " + ", ".join(d["outdated_names"]))
        return lines
    if result.name == "ci":
        parts = [str(p) for p in (d.get("sha"), d.get("workflow"), d.get("url")) if p]
        return [" · ".join(parts)] if parts else []
    if result.name == "git":
        parts = [f"{k}: {d[k]}" for k in ("dirty", "ahead", "behind") if d.get(k) is not None]
        if d.get("age_days") is not None:
            parts.append(f"age: {d['age_days']:g}d")
        return [" · ".join(parts)] if parts else []
    return []


def render_why(report: RepoReport, *, width: int | None = None) -> None:
    """One repo, full evidence per check — the drill-down behind a verdict."""
    console = Console(width=width) if width else Console()
    status = report.status
    head = (
        f"[bold]{escape(report.repo.name)}[/]  "
        f"[{STYLE[status]}]{GLYPH[status]} {LABEL[status]}[/]"
    )
    bits = [
        b
        for b in (
            report.branch,
            _age(report.get("git").details.get("age_days") if report.get("git") else None),
        )
        if b != "—"
    ]
    if bits:
        head += "  " + " · ".join(bits)
    console.print(head)
    for result in report.results:
        line = (
            f"  {result.name:<7} [{STYLE[result.status]}]{GLYPH[result.status]}[/]  "
            f"{escape(result.summary or GLYPH[result.status])}"
        )
        if result.name == "tests" and result.details.get("duration_s") is not None:
            line += f" [dim]({result.details['duration_s']:g}s)[/]"
        console.print(line)
        for fact in _why_evidence(result):
            console.print(f"        [dim]{escape(fact)}[/]")
