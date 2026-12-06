"""Dependency audit: pip-audit vulnerabilities + outdated packages in the repo venv.

The vulnerability result is cached (keyed on requirements file content) so
repeated scans don't re-hit the OSV database; the outdated scan is local and
cheap, so it always re-runs.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

from ..cache import Cache
from .base import Check, CheckResult, Repo, Status

# Bump when audit invocation or result semantics change.
# v2: parser read the wrong JSON key ("vulnerabilities" vs "vulns")
CACHE_VERSION = "deps-v2"

REQ_NAMES = ("requirements.txt",)
AUDIT_TIMEOUT = 120.0


class AuditError(RuntimeError):
    """pip-audit could not produce a parseable result."""


class DepsCheck(Check):
    """FAIL on known vulnerabilities, WARN on outdated packages."""

    name = "deps"

    def __init__(self, cache: Cache | None = None, timeout: float = AUDIT_TIMEOUT) -> None:
        self.cache = cache
        self.timeout = timeout

    def run(self, repo: Repo) -> CheckResult:
        req = next((repo.path / n for n in REQ_NAMES if (repo.path / n).is_file()), None)
        outdated = self._outdated(repo)
        details: dict = {}
        if outdated is not None:
            details["outdated"] = len(outdated)

        if req is None and outdated is None:
            return CheckResult(self.name, Status.SKIP, "no Python deps detected", details)

        vulns: list[str] | None = None
        audit_error: str | None = None

        if req is not None:
            if not self._pip_audit_available():
                audit_error = "pip-audit not installed"
            else:
                try:
                    vulns = self._cached_audit(repo, req)
                except AuditError as exc:
                    audit_error = str(exc)
                details["requirements"] = req.name
        if vulns is not None:
            details["vulnerabilities"] = vulns

        # Verdict: vulnerabilities beat everything.
        if vulns:
            return CheckResult(
                self.name, Status.FAIL, f"{len(vulns)} vulnerabilities", details
            )
        if audit_error and not outdated:
            return CheckResult(self.name, Status.SKIP, audit_error, details)
        if outdated:
            if audit_error:
                details["audit_skipped"] = audit_error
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

    def _cached_audit(self, repo: Repo, req: Path) -> list[str] | None:
        key = hashlib.sha256(CACHE_VERSION.encode() + b"\0" + req.read_bytes()).hexdigest()
        if self.cache is not None:
            hit = self.cache.get(str(repo.path), key)
            if hit is not None:
                vulns = hit.details.get("vulnerabilities")
                if vulns is not None:
                    return list(vulns)
        vulns = self._audit(req)
        if self.cache is not None:
            self.cache.put(
                str(repo.path), key, "pass", "audited", {"vulnerabilities": vulns}
            )
        return vulns

    def _audit(self, req: Path) -> list[str]:
        cmd = self._pip_audit_cmd()
        if cmd is None:  # guarded by _pip_audit_available, but be safe
            raise AuditError("pip-audit not installed")
        proc = self._run(
            cmd,
            "-r",
            str(req),
            "--format",
            "json",
            "--progress-spinner",
            "off",
            cwd=req.parent,
        )
        # pip-audit may exit non-zero when vulns are found; trust stdout first.
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            err = (proc.stderr or proc.stdout or "no output").strip()
            raise AuditError(f"pip-audit failed: {err.splitlines()[0][:100]}") from None
        return _vuln_names(payload)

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
        return sorted(str(item.get("name", "?")) for item in data)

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


def _vuln_names(payload: object) -> list[str]:
    """pip-audit JSON: a list of deps, or {"dependencies": [...]} in newer versions.

    Each dep uses "vulnerabilities" (some versions) or "vulns" (others).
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
    return names
