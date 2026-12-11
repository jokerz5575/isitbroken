from __future__ import annotations

import subprocess
from pathlib import Path

from isitbroken.cache import Cache
from isitbroken.checks import DepsCheck
from isitbroken.checks.base import Repo, Status
from isitbroken.checks.deps import _vuln_names


class FakeDeps(DepsCheck):
    """DepsCheck with the network seams stubbed out."""

    def __init__(
        self,
        *,
        vulns: list[str] | None = None,
        audited: int = 2,
        audit_error: Exception | None = None,
        outdated: list[str] | None = None,
        pip_audit: bool = True,
        cache: Cache | None = None,
        audit_calls: list | None = None,
    ) -> None:
        super().__init__(cache=cache)
        self._vulns = vulns
        self._audited = audited
        self._audit_error = audit_error
        self._outdated_list = outdated
        self._pip_audit = pip_audit
        self.audit_calls = audit_calls if audit_calls is not None else []

    def _pip_audit_available(self) -> bool:
        return self._pip_audit

    def _audit(self, repo: Repo, manifests: list[Path]) -> tuple[list[str], int]:
        self.audit_calls.append(manifests[0] if manifests else None)
        if self._audit_error is not None:
            raise self._audit_error
        return list(self._vulns or []), self._audited

    def _outdated(self, repo: Repo) -> list[str] | None:
        return None if self._outdated_list is None else list(self._outdated_list)


def run_check(path, **kwargs) -> object:
    return FakeDeps(**kwargs).run(Repo(path=path, name=path.name))


def test_no_deps_anywhere_skips(make_repo):
    repo = make_repo("empty")
    assert run_check(repo).status is Status.SKIP


def test_venv_only_project_with_nothing_outdated_passes(make_repo):
    repo = make_repo("venv-ok")
    (repo / ".venv" / "bin").mkdir(parents=True)
    result = run_check(repo, outdated=[])
    assert result.status is Status.PASS
    assert result.details["outdated"] == 0


def test_clean_audit_passes(make_repo):
    repo = make_repo("audited")
    (repo / "requirements.txt").write_text("rich==15.0.0\n")
    result = run_check(repo, vulns=[])
    assert result.status is Status.PASS
    assert result.summary == "no known vulnerabilities"
    assert result.details["manifest"] == "requirements.txt"
    assert result.details["audited"] == 2


def test_vulnerabilities_fail(make_repo):
    repo = make_repo("vuln")
    (repo / "requirements.txt").write_text("requests==2.19.0\n")
    result = run_check(repo, vulns=["requests: CVE-2018-18074"])
    assert result.status is Status.FAIL
    assert result.summary == "1 vulnerabilities"
    assert result.details["vulnerabilities"] == ["requests: CVE-2018-18074"]


def test_vulnerabilities_beat_outdated(make_repo):
    repo = make_repo("both")
    (repo / "requirements.txt").write_text("requests==2.19.0\n")
    result = run_check(repo, vulns=["requests: CVE-1"], outdated=["rich"])
    assert result.status is Status.FAIL


def test_missing_pip_audit_warns(make_repo):
    """Deps are declared but the auditor is missing: we should have checked
    and couldn't — a WARN, not 'nothing to check'."""
    repo = make_repo("no-tool")
    (repo / "requirements.txt").write_text("rich\n")
    result = run_check(repo, pip_audit=False)
    assert result.status is Status.WARN
    assert result.summary == "can't audit (pip-audit not installed)"


def test_empty_audit_is_honest_skip(make_repo):
    """Dynamic-deps projects audit to 0 packages — not 'no known vulnerabilities'."""
    repo = make_repo("dynamic")
    (repo / "pyproject.toml").write_text("[project]\nname='x'\n")
    result = run_check(repo, vulns=[], audited=0)
    assert result.status is Status.SKIP
    assert result.summary == "no auditable dependencies"


def test_empty_audit_with_outdated_warns(make_repo):
    repo = make_repo("dynamic-old")
    (repo / "pyproject.toml").write_text("[project]\nname='x'\n")
    (repo / ".venv" / "bin").mkdir(parents=True)
    result = run_check(repo, vulns=[], audited=0, outdated=["rich"])
    assert result.status is Status.WARN
    assert result.details["audit_note"] == "no auditable dependencies"


def test_outdated_warns(make_repo):
    repo = make_repo("stale-deps")
    (repo / ".venv" / "bin").mkdir(parents=True)
    result = run_check(repo, outdated=["rich", "pip"])
    assert result.status is Status.WARN
    assert result.summary == "2 outdated"
    assert result.details["outdated"] == 2


def test_audit_error_with_outdated_warns(make_repo):
    from isitbroken.checks.deps import AuditError

    repo = make_repo("err")
    (repo / "requirements.txt").write_text("???not-a-req\n")
    (repo / ".venv" / "bin").mkdir(parents=True)
    result = run_check(
        repo, audit_error=AuditError("pip-audit failed: bad req"), outdated=["rich"]
    )
    assert result.status is Status.WARN
    assert result.details["audit_skipped"] == "pip-audit failed: bad req"


def test_audit_error_alone_warns(make_repo):
    """A failed audit on a repo that declares deps is unverified, not clean."""
    from isitbroken.checks.deps import AuditError

    repo = make_repo("err-only")
    (repo / "requirements.txt").write_text("x\n")
    result = run_check(repo, audit_error=AuditError("boom"))
    assert result.status is Status.WARN
    assert result.summary == "can't audit (boom)"
    assert result.details["audit_error"] == "boom"


def test_audit_cached_across_runs(make_repo, tmp_path):
    repo = make_repo("cached-deps")
    (repo / "requirements.txt").write_text("rich==15.0.0\n")
    cache = Cache(tmp_path / "cache.sqlite3")
    calls: list = []

    first = run_check(repo, vulns=[], cache=cache, audit_calls=calls)
    assert first.status is Status.PASS
    assert len(calls) == 1

    second = run_check(repo, vulns=["should-not-be-used"], cache=cache, audit_calls=calls)
    assert second.status is Status.PASS  # served from cache, _audit not called
    assert len(calls) == 1


def test_editing_requirements_invalidates_audit_cache(make_repo, tmp_path):
    repo = make_repo("edited-deps")
    req = repo / "requirements.txt"
    req.write_text("rich==15.0.0\n")
    cache = Cache(tmp_path / "cache.sqlite3")
    calls: list = []

    run_check(repo, vulns=[], cache=cache, audit_calls=calls)
    req.write_text("rich==15.0.0\nrequests==2.19.0\n")
    run_check(repo, vulns=["requests: CVE-1"], cache=cache, audit_calls=calls)
    assert len(calls) == 2


def test_requirements_wins_over_pyproject(make_repo):
    """requirements.txt is audited with -r; pyproject-only projects use project mode."""
    seen: list[list[str]] = []

    class CaptureDeps(DepsCheck):
        def _pip_audit_cmd(self) -> str | None:
            return "pip-audit"

        def _run(self, *cmd: str, cwd) -> subprocess.CompletedProcess:
            seen.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout='{"dependencies": []}', stderr="")

    repo = make_repo("both-manifests")
    (repo / "requirements.txt").write_text("rich\n")
    (repo / "pyproject.toml").write_text("[project]\nname='x'\n")
    CaptureDeps().run(Repo(path=repo, name=repo.name))
    assert "-r" in seen[0]
    assert str(repo) not in seen[0]  # not project mode


def test_pyproject_uses_project_mode(make_repo):
    seen: list[list[str]] = []

    class CaptureDeps(DepsCheck):
        def _pip_audit_cmd(self) -> str | None:
            return "pip-audit"

        def _run(self, *cmd: str, cwd) -> subprocess.CompletedProcess:
            seen.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 0, stdout='{"dependencies": []}', stderr="")

    repo = make_repo("pyproject-only")
    (repo / "pyproject.toml").write_text("[project]\nname='x'\n")
    CaptureDeps().run(Repo(path=repo, name=repo.name))
    assert "-r" not in seen[0]
    assert seen[0][1] == str(repo)  # positional project path


def test_vuln_names_parses_new_shape():
    payload = {
        "dependencies": [
            {
                "name": "requests",
                "vulnerabilities": [
                    {"id": "CVE-2018-18074", "aliases": ["GHSA-x84v-xcm2-8pfy"]},
                    {"id": None, "aliases": ["PYSEC-123"]},
                ],
            },
            {"name": "rich", "vulnerabilities": []},
        ]
    }
    names, audited = _vuln_names(payload)
    assert names == [
        "requests: CVE-2018-18074",
        "requests: PYSEC-123",
    ]
    assert audited == 2


def test_vuln_names_parses_old_list_shape():
    payload = [
        {"name": "django", "vulnerabilities": [{"id": "CVE-2020-9402"}]},
    ]
    names, audited = _vuln_names(payload)
    assert names == ["django: CVE-2020-9402"]
    assert audited == 1


def test_vuln_names_parses_real_pip_audit_shape():
    """Real pip-audit output uses the 'vulns' key inside each dependency."""
    payload = {
        "dependencies": [
            {
                "name": "requests",
                "version": "2.19.0",
                "vulns": [
                    {
                        "id": "PYSEC-2018-28",
                        "aliases": ["CVE-2018-18074"],
                        "description": "...",
                    },
                    {"id": "PYSEC-2018-28", "aliases": ["CVE-2018-18074"]},
                ],
            },
            {"name": "chardet", "version": "3.0.4", "vulns": []},
        ],
        "fixes": [],
    }
    # duplicate PYSEC ids collapse to one label per dep/id
    names, audited = _vuln_names(payload)
    assert names == ["requests: PYSEC-2018-28"]
    assert audited == 2


def test_vuln_names_dedupes():
    payload = [
        {
            "name": "django",
            "vulnerabilities": [
                {"id": "CVE-1", "aliases": []},
                {"id": "CVE-1", "aliases": []},
            ],
        }
    ]
    names, audited = _vuln_names(payload)
    assert names == ["django: CVE-1"]
    assert audited == 1


def test_outdated_uses_venv_pip_output(make_repo, monkeypatch):
    """The real _outdated parses `pip list --outdated --format=json`."""
    repo = make_repo("venv-real")
    pip = repo / ".venv" / "bin" / "pip"
    pip.parent.mkdir(parents=True)
    pip.write_text("#!/bin/sh\necho '[{\"name\": \"Rich\"}]'\n")
    pip.chmod(0o755)

    captured: list[str] = []

    def fake_run(*cmd, cwd=None):
        captured.append(cmd[0])
        return subprocess.CompletedProcess(cmd, 0, stdout='[{"name": "Rich"}]', stderr="")

    check = DepsCheck()
    monkeypatch.setattr(check, "_run", fake_run)
    result = check._outdated(Repo(path=repo, name=repo.name))
    assert result == ["Rich"]
    assert captured == [str(pip)]


def test_pip_audit_found_next_to_interpreter(tmp_path, monkeypatch):
    """venv installs put pip-audit beside the isitbroken script, often off $PATH."""
    from isitbroken.checks.deps import DepsCheck as RealDeps

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "pip-audit"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setattr("isitbroken.checks.deps.sys.executable", str(bin_dir / "python"))
    monkeypatch.setattr("shutil.which", lambda name: None)  # not on PATH

    assert RealDeps()._pip_audit_cmd() == str(fake)
    assert RealDeps()._pip_audit_available() is True


def test_pip_audit_missing_everywhere(tmp_path, monkeypatch):
    from isitbroken.checks.deps import DepsCheck as RealDeps

    bin_dir = tmp_path / "empty-bin"
    bin_dir.mkdir()
    monkeypatch.setattr("isitbroken.checks.deps.sys.executable", str(bin_dir / "python"))
    monkeypatch.setattr("shutil.which", lambda name: None)

    assert RealDeps()._pip_audit_cmd() is None
    assert RealDeps()._pip_audit_available() is False


def test_setup_py_only_error_is_translated(make_repo):
    """pip-audit's raw 'find a supported project file' wall of text gets a clear message."""
    from isitbroken.checks.deps import AuditError

    class ErrDeps(DepsCheck):
        def _pip_audit_cmd(self) -> str | None:
            return "pip-audit"

        def _run(self, *cmd: str, cwd) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr="ERROR: find a supported project file in /tmp/x",
            )

    repo = make_repo("setup-only")
    (repo / "setup.py").write_text("from setuptools import setup\nsetup()\n")
    result = ErrDeps().run(Repo(path=repo, name=repo.name))  # must not raise
    # install_requires is declared but unreadable -> unverified, not clean
    assert result.status is Status.WARN
    assert result.summary == "can't audit (setup.py-only project)"


def test_pyproject_without_project_section_is_translated(make_repo):
    """Monorepo root pyprojects (tool config only) get a readable message,
    not pip-audit's raw 'ERROR:pip_audit._cli:...' logger line."""
    from isitbroken.checks.deps import DepsCheck as RealDeps

    class NoProjectDeps(RealDeps):
        def _pip_audit_cmd(self) -> str | None:
            return "pip-audit"

        def _run(self, *cmd: str, cwd) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr=(
                    "ERROR:pip_audit._cli:pyproject file /x/pyproject.toml "
                    "does not contain `project` section\n"
                ),
            )

    repo = make_repo("monorepo-root")
    (repo / "pyproject.toml").write_text("[tool.ruff]\nline-length = 100\n")
    result = NoProjectDeps().run(Repo(path=repo, name=repo.name))
    # tool-config-only pyproject declares nothing: genuinely nothing to audit
    assert result.status is Status.SKIP
    assert result.summary == "pyproject.toml has no [project] section"
    assert "ERROR:pip_audit" not in result.summary  # logger prefix stripped


def test_generic_audit_error_strips_logger_prefix(make_repo):
    from isitbroken.checks.deps import DepsCheck as RealDeps

    class GenericErr(RealDeps):
        def _pip_audit_cmd(self) -> str | None:
            return "pip-audit"

        def _run(self, *cmd: str, cwd) -> subprocess.CompletedProcess:
            return subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr="ERROR:pip_audit._cli:some odd failure\n"
            )

    repo = make_repo("generic-err")
    (repo / "requirements.txt").write_text("rich\n")
    result = GenericErr().run(Repo(path=repo, name=repo.name))
    assert result.status is Status.WARN
    assert result.summary == "can't audit (some odd failure)"


def test_outdated_tolerates_unexpected_pip_json_shape(make_repo, monkeypatch):
    """Malformed `pip list --format=json` output degrades to "no data",
    never a crash out of the check (the runner would report an
    AttributeError as ERROR)."""
    repo = make_repo("weird-pip")
    pip = repo / ".venv" / "bin" / "pip"
    pip.parent.mkdir(parents=True)
    pip.write_text("")

    check = DepsCheck()
    for weird in ('{"unexpected": true}', "[1, 2]", "null"):

        def fake_run(*cmd, cwd=None, _out=weird):
            return subprocess.CompletedProcess(cmd, 0, stdout=_out, stderr="")

        monkeypatch.setattr(check, "_run", fake_run)
        assert check._outdated(Repo(path=repo, name=repo.name)) is None


def test_deps_details_carry_outdated_names(make_repo):
    """The outdated package names ride in details so `why` can list them."""
    result = run_check(make_repo("names"), outdated=["rich", "pip"])
    assert result.details["outdated_names"] == ["rich", "pip"]


def test_json_contract_still_has_outdated_count(make_repo):
    """Additive-only guard: `outdated` stays the int count."""
    result = run_check(make_repo("count-guard"), outdated=["rich", "pip"])
    assert result.details["outdated"] == 2
    assert isinstance(result.details["outdated"], int)
