"""Dependency audit: pip-audit vulnerabilities + outdated packages in the repo venv.

Supports requirements.txt (`-r`) and project-level audits (pip-audit reads
pyproject.toml / Pipfile / poetry.lock from the project path). The audit
result is cached (keyed on the content of every dependency manifest found)
so repeated scans don't re-hit the OSV database; the outdated scan is local
and cheap, so it always re-runs.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from ..cache import Cache
from .base import Check, CheckResult, MAX_SUMMARY_LEN, Repo, Status

# Bump whenever key derivation or result semantics change.
# v4: an audit we could not perform is a WARN, not a SKIP — v3 cached those
#     as "skip" and would keep reporting them as nothing-to-check.
# v5: details carry outdated_names (why evidence, changes counters).
CACHE_VERSION = "deps-v5"

# pip-audit logs failures as "ERROR:pip_audit._cli:<message>"
_LOGGER_PREFIX = re.compile(r"^ERROR:pip_audit\.\w+:")

# Files that declare dependencies, in the order they are preferred.
MANIFESTS = (
    "requirements.txt",
    "pyproject.toml",
    "Pipfile",
    "poetry.lock",
    "setup.py",
    "setup.cfg",
)
AUDIT_TIMEOUT = 120.0


class AuditError(RuntimeError):
    """pip-audit could not produce a parseable result.

    ``nothing_to_audit`` marks the case where the manifest genuinely declares
    no dependencies (a tool-config-only pyproject, say). That is a SKIP — the
    check does not apply — unlike a real failure, which is a WARN.
    """

    def __init__(self, message: str, *, nothing_to_audit: bool = False) -> None:
        super().__init__(message)
        self.nothing_to_audit = nothing_to_audit


class DepsCheck(Check):
    """FAIL on known vulnerabilities, WARN on outdated packages."""

    name = "deps"

    def __init__(self, cache: Cache | None = None, timeout: float = AUDIT_TIMEOUT) -> None:
        self.cache = cache
        self.timeout = timeout

    def run(self, repo: Repo) -> CheckResult:
        manifests = [repo.path / n for n in MANIFESTS if (repo.path / n).is_file()]
        outdated = self._outdated(repo)
        details: dict = {}
        if outdated is not None:
            details["outdated"] = len(outdated)
            details["outdated_names"] = outdated

        if not manifests and outdated is None:
            return CheckResult(self.name, Status.SKIP, "no Python deps detected", details)

        vulns: list[str] | None = None
        audited: int | None = None
        audit_error: str | None = None
        nothing_to_audit = False

        if manifests:
            if not self._pip_audit_available():
                audit_error = "pip-audit not installed"
            else:
                try:
                    vulns, audited = self._cached_audit(repo, manifests)
                    details["manifest"] = manifests[0].name
                except AuditError as exc:
                    audit_error = str(exc)
                    nothing_to_audit = exc.nothing_to_audit
        if vulns is not None:
            details["vulnerabilities"] = vulns
            details["audited"] = audited

        # Verdict: vulnerabilities beat everything; an empty audit is honest
        # "we couldn't check", not "no known vulnerabilities".
        if vulns:
            return CheckResult(
                self.name, Status.FAIL, f"{len(vulns)} vulnerabilities", details
            )
        empty = vulns is not None and not audited
        if empty and outdated:
            details["audit_note"] = "no auditable dependencies"
            return CheckResult(
                self.name, Status.WARN, f"{len(outdated)} outdated", details
            )
        if empty:
            return CheckResult(
                self.name, Status.SKIP, "no auditable dependencies", details
            )
        if audit_error:
            # Manifests exist but pip-audit could not read them: "we should
            # have checked and couldn't" is a WARN, not "nothing to check".
            # The one exception is a manifest that declares no dependencies
            # at all — there genuinely is nothing to audit.
            if nothing_to_audit:
                return CheckResult(self.name, Status.SKIP, audit_error, details)
            details["audit_error"] = audit_error
            if outdated:
                details["audit_skipped"] = audit_error
                return CheckResult(
                    self.name, Status.WARN, f"{len(outdated)} outdated", details
                )
            return CheckResult(
                self.name, Status.WARN, f"can't audit ({audit_error})", details
            )
        if outdated:
            return CheckResult(
                self.name, Status.WARN, f"{len(outdated)} outdated", details
            )
        return CheckResult(self.name, Status.PASS, "no known vulnerabilities", details)

    # -- vulnerability audit ----------------------------------------------

    def _pip_audit_cmd(self) -> str | None:
        """Locate pip-audit: prefer the sibling of the running interpreter.

        `uv tool install` / venv installs put pip-audit in the same bin dir
        as the isitbroken script, but that dir is not necessarily on $PATH.
        """
        # no .resolve(): venv pythons are symlinks to a base interpreter,
        # and the sibling console scripts live next to the venv path
        sibling = Path(sys.executable).parent / "pip-audit"
        if sibling.exists():
            return str(sibling)
        return shutil.which("pip-audit")

    def _pip_audit_available(self) -> bool:
        return self._pip_audit_cmd() is not None

    @staticmethod
    def _key(manifests: list[Path]) -> str:
        digest = hashlib.sha256(CACHE_VERSION.encode())
        for manifest in manifests:
            digest.update(b"\0" + manifest.name.encode() + b"\0")
            try:
                digest.update(manifest.read_bytes())
            except OSError:
                digest.update(b"unreadable")
        return digest.hexdigest()

    def _cached_audit(self, repo: Repo, manifests: list[Path]) -> tuple[list[str], int]:
        key = self._key(manifests)
        if self.cache is not None:
            hit = self.cache.get(str(repo.path), key)
            if hit is not None and "audited" in hit.details:
                return list(hit.details.get("vulnerabilities") or []), int(
                    hit.details["audited"]
                )
        vulns, audited = self._audit(repo, manifests)
        if self.cache is not None:
            # payload storage, not a verdict row: the read side uses only
            # details["audited"] / details["vulnerabilities"]
            self.cache.put(
                str(repo.path),
                key,
                "pass",
                "audited",
                {"vulnerabilities": vulns, "audited": audited},
            )
        return vulns, audited

    def _audit(self, repo: Repo, manifests: list[Path]) -> tuple[list[str], int]:
        cmd = self._pip_audit_cmd()
        if cmd is None:  # guarded by _pip_audit_available, but be safe
            raise AuditError("pip-audit not installed")
        primary = manifests[0]
        if primary.name == "requirements.txt":
            target = ["-r", str(primary)]
        else:
            # project mode: pip-audit reads pyproject.toml/Pipfile/poetry.lock
            # (setup.py-only projects fall through to whatever it can parse)
            target = [str(repo.path)]
        proc = self._run(
            cmd,
            *target,
            "--format",
            "json",
            "--progress-spinner",
            "off",
            cwd=repo.path,
        )
        # pip-audit may exit non-zero when vulns are found; trust stdout first.
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            err = (proc.stderr or proc.stdout or "no output").strip()
            first = err.splitlines()[0] if err else "no output"
            first = _LOGGER_PREFIX.sub("", first).strip()  # ERROR:pip_audit._cli:
            if "find a supported project file" in err:
                # deps are declared (setup.py install_requires) but unreadable
                raise AuditError(f"{primary.name}-only project") from None
            if "does not contain" in first and "project" in first:
                # tool-config-only root pyproject (monorepos, hatch workspaces):
                # it declares no dependencies at all, so nothing is unverified
                raise AuditError(
                    "pyproject.toml has no [project] section",
                    nothing_to_audit=True,
                ) from None
            raise AuditError(first[:MAX_SUMMARY_LEN]) from None
        names, audited = _vuln_names(payload)
        return names, audited

    # -- outdated packages -------------------------------------------------

    def _outdated(self, repo: Repo) -> list[str] | None:
        pip = repo.path / ".venv" / "bin" / "pip"
        if not pip.exists():
            return None
        proc = self._run(
            str(pip), "list", "--outdated", "--format=json", cwd=repo.path
        )
        if proc.returncode != 0:
            return None
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, list):
            return None
        parsed = [item for item in data if isinstance(item, dict)]
        if data and not parsed:
            return None  # payload isn't what pip usually prints — don't claim zero
        return sorted(str(item.get("name", "?")) for item in parsed)

    # -- subprocess seam (tests override this) -----------------------------

    def _run(self, *cmd: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(cmd),
            cwd=cwd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=self.timeout,
        )


def _vuln_names(payload: object) -> tuple[list[str], int]:
    """pip-audit JSON: a list of deps, or {"dependencies": [...]} in newer versions.

    Each dep uses "vulnerabilities" (some versions) or "vulns" (others).
    Returns (label list, number of dependencies audited).
    """
    if isinstance(payload, dict):
        deps = payload.get("dependencies", [])
    elif isinstance(payload, list):
        deps = payload
    else:
        raise AuditError("unexpected pip-audit JSON shape")
    names: list[str] = []
    for dep in deps:
        if not isinstance(dep, dict):
            continue
        dep_name = dep.get("name", "?")
        entries = dep.get("vulnerabilities") or dep.get("vulns") or []
        for vuln in entries:
            if not isinstance(vuln, dict):
                continue
            alias = vuln.get("aliases") or []
            vid = vuln.get("id") or (alias[0] if alias else "?")
            label = f"{dep_name}: {vid}"
            if label not in names:
                names.append(label)
    return names, len(deps)
