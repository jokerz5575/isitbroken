from __future__ import annotations

import io
import json
import shutil
import subprocess
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest
from conftest import git

from isitbroken.cache import Cache
from isitbroken.checks import CiCheck
from isitbroken.checks.base import Repo, Status
from isitbroken.checks.ci import (
    CiUnavailable,
    _Run,
    _age_days,
    _ago,
    _github_target,
    _remote_urls,
)


def head(repo) -> str:
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def iso(days_ago: float) -> str:
    when = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def make_run(sha: str, *, status="completed", conclusion="success", age=1.0,
             workflow="ci", url="https://github.com/acme/widgets/actions/runs/1"):
    return _Run(
        head_sha=sha,
        status=status,
        conclusion=conclusion,
        created_at=iso(age),
        workflow=workflow,
        url=url,
    )


class FakeCi(CiCheck):
    """CiCheck with the network seam stubbed out."""

    def __init__(self, *, runs=None, error: CiUnavailable | None = None,
                 cache: Cache | None = None) -> None:
        super().__init__(cache=cache)
        self._fake_runs = list(runs or [])
        self._error = error
        self.calls = 0

    def _runs(self, target: str, branch: str) -> list[_Run]:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return list(self._fake_runs)


def make_ci_repo(make_repo, name="repo", *, remote="git@github.com:acme/widgets.git"):
    repo = make_repo(name)
    if remote is not None:
        git(repo, "remote", "add", "origin", remote)
    workflows = repo / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("name: ci\non: push\n")
    return repo


def run_check(check: CiCheck, repo):
    return check.run(Repo(path=repo, name=repo.name))


# -- local gates (each a SKIP, never a guess) -------------------------------


def test_no_remote_skips(make_repo):
    repo = make_repo("plain")
    check = FakeCi()
    result = run_check(check, repo)
    assert result.status is Status.SKIP
    assert result.summary == "no remote"
    assert check.calls == 0


def test_non_github_remote_skips(make_repo):
    repo = make_repo("gitlab")
    git(repo, "remote", "add", "origin", "git@gitlab.com:acme/widgets.git")
    check = FakeCi()
    result = run_check(check, repo)
    assert result.status is Status.SKIP
    assert result.summary == "not on GitHub"
    assert check.calls == 0


def test_local_remote_is_not_github(make_repo):
    """A path remote (the test suite's own shape) must not reach the API."""
    repo = make_repo("local")
    git(repo, "remote", "add", "origin", "/srv/git/widgets")
    check = FakeCi()
    assert run_check(check, repo).summary == "not on GitHub"
    assert check.calls == 0


def test_no_workflows_skips_before_query(make_repo):
    repo = make_repo("no-ci")
    git(repo, "remote", "add", "origin", "https://github.com/acme/x.git")
    check = FakeCi()
    result = run_check(check, repo)
    assert result.status is Status.SKIP
    assert result.summary == "no GitHub Actions"
    assert check.calls == 0


def test_unborn_repo_skips(make_repo):
    repo = make_repo("fresh", commit=False)
    git(repo, "remote", "add", "origin", "https://github.com/acme/x.git")
    workflows = repo / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("on: push\n")
    check = FakeCi()
    result = run_check(check, repo)
    assert result.status is Status.SKIP
    assert result.summary == "no commits"
    assert check.calls == 0


def test_detached_head_skips(make_repo):
    repo = make_ci_repo(make_repo)
    git(repo, "checkout", "-q", "--detach")
    check = FakeCi()
    result = run_check(check, repo)
    assert result.status is Status.SKIP
    assert result.summary == "detached HEAD"
    assert check.calls == 0


def test_unreadable_workflows_dir_defers_to_api(make_repo):
    repo = make_ci_repo(make_repo)
    workflows = repo / ".github" / "workflows"
    workflows.chmod(0o000)
    try:
        check = FakeCi(runs=[make_run(head(repo))])
        result = run_check(check, repo)
    finally:
        workflows.chmod(0o755)
    assert check.calls == 1
    assert result.status is Status.PASS


# -- git failures become ERROR, like the git check -------------------------


class NoGitCi(FakeCi):
    def _git(self, repo, *args):
        raise FileNotFoundError


class HangGitCi(FakeCi):
    def _git(self, repo, *args):
        raise subprocess.TimeoutExpired(["git"], 15)


def test_git_missing_is_error(make_repo):
    assert run_check(NoGitCi(), make_repo("nogit")).status is Status.ERROR


def test_git_hang_is_error(make_repo):
    result = run_check(HangGitCi(), make_repo("hang"))
    assert result.status is Status.ERROR
    assert "timed out" in result.summary


def test_broken_git_errors(make_repo):
    repo = make_repo("broken")
    shutil.rmtree(repo / ".git")
    (repo / ".git").write_text("gitdir: /nonexistent/path\n")
    result = run_check(FakeCi(), repo)
    assert result.status is Status.ERROR
    assert result.summary  # git's own fatal message, shortened


# -- classification ---------------------------------------------------------


def test_green_run_passes(make_repo):
    repo = make_ci_repo(make_repo)
    check = FakeCi(runs=[make_run(head(repo), age=2.0)])
    result = run_check(check, repo)
    assert result.status is Status.PASS
    assert result.summary == "passed 2d ago"
    assert result.details["workflow"] == "ci"
    assert result.details["github"] == "acme/widgets"
    assert result.details["conclusion"] == "success"
    assert result.details["age_days"] == pytest.approx(2.0, abs=0.05)


def test_red_run_fails(make_repo):
    repo = make_ci_repo(make_repo)
    check = FakeCi(runs=[make_run(head(repo), conclusion="failure", age=0.5)])
    result = run_check(check, repo)
    assert result.status is Status.FAIL
    assert result.summary == "failed 12h ago"
    assert result.details["conclusion"] == "failure"


def test_timed_out_run_fails_with_its_own_verb(make_repo):
    repo = make_ci_repo(make_repo)
    check = FakeCi(runs=[make_run(head(repo), conclusion="timed_out")])
    assert run_check(check, repo).summary.startswith("timed out")


def test_startup_failure_fails(make_repo):
    repo = make_ci_repo(make_repo)
    check = FakeCi(runs=[make_run(head(repo), conclusion="startup_failure")])
    assert run_check(check, repo).status is Status.FAIL


def test_failure_beats_success_across_workflows(make_repo):
    """Worst verdict for the commit wins: one red workflow means red."""
    repo = make_ci_repo(make_repo)
    sha = head(repo)
    check = FakeCi(
        runs=[
            make_run(sha, workflow="lint"),
            make_run(sha, workflow="tests", conclusion="failure"),
        ]
    )
    result = run_check(check, repo)
    assert result.status is Status.FAIL
    assert result.details["workflow"] == "tests"


def test_in_progress_warns(make_repo):
    repo = make_ci_repo(make_repo)
    check = FakeCi(runs=[make_run(head(repo), status="in_progress", conclusion=None)])
    result = run_check(check, repo)
    assert result.status is Status.WARN
    assert result.summary == "run in progress"


def test_cancelled_warns(make_repo):
    repo = make_ci_repo(make_repo)
    check = FakeCi(runs=[make_run(head(repo), conclusion="cancelled")])
    result = run_check(check, repo)
    assert result.status is Status.WARN
    assert result.summary == "cancelled 1d ago"


def test_action_required_warns(make_repo):
    repo = make_ci_repo(make_repo)
    check = FakeCi(runs=[make_run(head(repo), conclusion="action_required")])
    assert run_check(check, repo).summary.startswith("action required")


def test_no_run_for_head_warns(make_repo):
    """CI ran — just not for this commit (unpushed / [skip ci] / behind)."""
    repo = make_ci_repo(make_repo)
    check = FakeCi(runs=[make_run("deadbeef" * 8, age=3.0)])
    result = run_check(check, repo)
    assert result.status is Status.WARN
    assert result.summary == "no run for HEAD"
    assert result.details["sha"] == "deadbeefdead"
    assert result.details["conclusion"] == "success"
    assert "different commit" in result.details["note"]


def test_no_runs_for_branch_skips(make_repo):
    repo = make_ci_repo(make_repo)
    check = FakeCi(runs=[])
    result = run_check(check, repo)
    assert result.status is Status.SKIP
    assert result.summary == "no runs for this branch"
    assert result.details["branch"] == "main"


def test_only_skipped_runs_skip(make_repo):
    """A commit where every workflow filtered itself out was never verified."""
    repo = make_ci_repo(make_repo)
    check = FakeCi(
        runs=[
            make_run(head(repo), conclusion="skipped"),
            make_run(head(repo), conclusion="neutral"),
        ]
    )
    result = run_check(check, repo)
    assert result.status is Status.SKIP
    assert result.summary == "runs skipped"


def test_success_beats_skipped_for_the_same_commit(make_repo):
    repo = make_ci_repo(make_repo)
    sha = head(repo)
    check = FakeCi(
        runs=[make_run(sha, conclusion="skipped"), make_run(sha, conclusion="success")]
    )
    assert run_check(check, repo).status is Status.PASS


# -- unavailability is SKIP with a reason -----------------------------------


def test_rate_limited_skips(make_repo):
    repo = make_ci_repo(make_repo)
    check = FakeCi(error=CiUnavailable("GitHub rate limited"))
    result = run_check(check, repo)
    assert result.status is Status.SKIP
    assert result.summary == "GitHub rate limited"


def test_offline_skips_with_details(make_repo):
    repo = make_ci_repo(make_repo)
    check = FakeCi(
        error=CiUnavailable("cannot reach GitHub", {"error": "Name or service not known"})
    )
    result = run_check(check, repo)
    assert result.status is Status.SKIP
    assert result.details["error"] == "Name or service not known"


def test_skip_is_never_cached(make_repo, tmp_path):
    """Rate limits and offline states must be re-asked, not remembered."""
    repo = make_ci_repo(make_repo)
    cache = Cache(tmp_path / "cache.sqlite3")
    check = FakeCi(error=CiUnavailable("GitHub rate limited"), cache=cache)
    run_check(check, repo)
    run_check(check, repo)
    assert check.calls == 2


def test_in_progress_is_never_cached(make_repo, tmp_path):
    """Same SHA, later verdict: the run finishing must be visible next scan."""
    repo = make_ci_repo(make_repo)
    cache = Cache(tmp_path / "cache.sqlite3")
    check = FakeCi(
        runs=[make_run(head(repo), status="in_progress", conclusion=None)], cache=cache
    )
    run_check(check, repo)
    run_check(check, repo)
    assert check.calls == 2


# -- caching ----------------------------------------------------------------


def test_conclusive_verdict_is_cached(make_repo, tmp_path):
    repo = make_ci_repo(make_repo)
    cache = Cache(tmp_path / "cache.sqlite3")
    check = FakeCi(runs=[make_run(head(repo))], cache=cache)
    first = run_check(check, repo)
    second = run_check(check, repo)
    assert check.calls == 1
    assert first.status is Status.PASS
    assert second.status is Status.PASS
    assert second.details["cached"] is True


def test_failure_is_cached_too(make_repo, tmp_path):
    repo = make_ci_repo(make_repo)
    cache = Cache(tmp_path / "cache.sqlite3")
    check = FakeCi(
        runs=[make_run(head(repo), conclusion="failure")], cache=cache
    )
    run_check(check, repo)
    second = run_check(check, repo)
    assert check.calls == 1
    assert second.status is Status.FAIL
    assert second.details["cached"] is True


def test_new_commit_invalidates_cache(make_repo, tmp_path):
    repo = make_ci_repo(make_repo)
    cache = Cache(tmp_path / "cache.sqlite3")
    check = FakeCi(runs=[make_run(head(repo))], cache=cache)
    run_check(check, repo)
    (repo / "more.txt").write_text("x\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "more")
    check._fake_runs = [make_run(head(repo))]
    run_check(check, repo)
    assert check.calls == 2  # a push is what triggers CI — new key


# -- URL parsing ------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/acme/widgets.git", "acme/widgets"),
        ("https://github.com/acme/widgets", "acme/widgets"),
        ("https://github.com/acme/widgets/", "acme/widgets"),
        ("http://github.com/acme/widgets.git", "acme/widgets"),
        ("git://github.com/acme/widgets.git", "acme/widgets"),
        ("git@github.com:acme/widgets.git", "acme/widgets"),
        ("ssh://git@github.com/acme/widgets.git", "acme/widgets"),
        ("ssh://github.com/acme/widgets.git", "acme/widgets"),
        ("https://user@github.com/acme/widgets.git", "acme/widgets"),
        ("https://github.com:8443/acme/widgets.git", "acme/widgets"),
        ("https://gitlab.com/acme/widgets.git", None),
        ("git@gitlab.com:acme/widgets.git", None),
        ("git@github.company.com:acme/widgets.git", None),  # enterprise = other API
        ("/srv/git/widgets", None),
        ("https://github.com/acme/widgets/extra", None),
        ("https://github.com/acme", None),
        ("git@github.com:acme", None),
        ("", None),
        ("not a url", None),
    ],
)
def test_github_target(url, expected):
    assert _github_target(url) == expected


def test_edge_urls_are_rejected():
    assert _github_target("git@github.com") is None  # scp-like, no colon
    assert _github_target("https://github.com/o/.git") is None  # empty repo name


def test_remote_urls_parses_and_dedupes():
    output = (
        "origin\thttps://github.com/acme/widgets.git (fetch)\n"
        "origin\thttps://github.com/acme/widgets.git (push)\n"
        "upstream\tgit@github.com:acme/other.git (fetch)\n"
        "not a remote line\n"
    )
    assert _remote_urls(output) == [
        "https://github.com/acme/widgets.git",
        "git@github.com:acme/other.git",
    ]
    assert _remote_urls("") == []


def test_github_remote_on_a_non_origin_remote(make_repo):
    """Remotes are scanned in `git remote` order; origin may not be the GitHub one."""
    repo = make_repo("multi")
    git(repo, "remote", "add", "origin", "/srv/git/widgets")
    git(repo, "remote", "add", "upstream", "https://github.com/acme/widgets.git")
    workflows = repo / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("on: push\n")
    check = FakeCi(runs=[make_run(head(repo))])
    result = run_check(check, repo)
    assert result.status is Status.PASS
    assert result.details["github"] == "acme/widgets"


# -- age formatting ---------------------------------------------------------


def test_ago_formats():
    assert _ago(0.01) == "<1h ago"
    assert _ago(0.5) == "12h ago"
    assert _ago(2.9) == "2d ago"
    assert _ago(None) == ""


def test_age_days_rejects_garbage():
    assert _age_days("not a timestamp") is None


# -- GitHub API seam (mocked HTTP) ------------------------------------------


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def payload(*runs) -> bytes:
    """Real-shaped GitHub JSON: the run's display name lives under 'name'."""
    return json.dumps(
        {
            "workflow_runs": [
                {
                    "head_sha": r.head_sha,
                    "status": r.status,
                    "conclusion": r.conclusion,
                    "created_at": r.created_at,
                    "name": r.workflow,
                    "html_url": r.url,
                }
                for r in runs
            ]
        }
    ).encode()


def test_runs_parses_and_queries_the_branch(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["auth"] = request.get_header("Authorization")
        return FakeResponse(payload(make_run("abc123")))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(
        "isitbroken.checks.ci.shutil.which", lambda name: None
    )  # anonymous: no gh, no token
    runs = CiCheck()._runs("acme/widgets", "feature/x")
    assert runs[0].head_sha == "abc123"
    assert runs[0].workflow == "ci"
    assert "/repos/acme/widgets/actions/runs?" in captured["url"]
    assert "branch=feature%2Fx" in captured["url"]
    assert captured["auth"] is None


def test_env_token_is_sent(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "sekrit")
    captured = {}

    def fake_urlopen(request, timeout):
        captured["auth"] = request.get_header("Authorization")
        return FakeResponse(payload())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    CiCheck()._runs("acme/widgets", "main")
    assert captured["auth"] == "Bearer sekrit"


def _raise_http(code, hdrs=None):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, code, "err", hdrs or {}, io.BytesIO(b"")
        )

    return fake_urlopen


def test_rate_limit_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        "urllib.request.urlopen", _raise_http(403, {"X-RateLimit-Remaining": "0"})
    )
    with pytest.raises(CiUnavailable, match="rate limited"):
        CiCheck()._runs("acme/widgets", "main")


def test_forbidden_without_rate_limit_is_an_api_error(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", _raise_http(403))
    with pytest.raises(CiUnavailable, match=r"\(403\)"):
        CiCheck()._runs("acme/widgets", "main")


def test_private_repo_404_is_unavailable(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", _raise_http(404))
    with pytest.raises(CiUnavailable, match="private"):
        CiCheck()._runs("acme/widgets", "main")


def test_server_error_is_unavailable(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", _raise_http(502))
    with pytest.raises(CiUnavailable, match=r"\(502\)"):
        CiCheck()._runs("acme/widgets", "main")


def test_offline_is_unavailable(monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.URLError("Name or service not known")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(CiUnavailable) as excinfo:
        CiCheck()._runs("acme/widgets", "main")
    assert str(excinfo.value) == "cannot reach GitHub"
    assert excinfo.value.details["error"] == "Name or service not known"


def test_html_response_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda request, timeout: FakeResponse(b"<html>gateway error</html>"),
    )
    with pytest.raises(CiUnavailable, match="bad response"):
        CiCheck()._runs("acme/widgets", "main")


def test_unexpected_payload_shape_is_unavailable(monkeypatch):
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda request, timeout: FakeResponse(b'{"message": "oops"}'),
    )
    with pytest.raises(CiUnavailable, match="bad response"):
        CiCheck()._runs("acme/widgets", "main")


# -- token resolution -------------------------------------------------------


def test_env_token_wins(monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "from-env")
    assert CiCheck()._auth_token() == "from-env"


def test_token_falls_back_to_gh_and_resolves_once(monkeypatch):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(
        "isitbroken.checks.ci.shutil.which", lambda name: "/usr/bin/gh"
    )
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="tok-from-gh\n", stderr="")

    monkeypatch.setattr("isitbroken.checks.ci.subprocess.run", fake_run)
    check = CiCheck()
    assert check._auth_token() == "tok-from-gh"
    assert check._auth_token() == "tok-from-gh"  # cached on the instance
    assert calls == [["gh", "auth", "token"]]


def test_gh_not_logged_in_is_anonymous(monkeypatch):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(
        "isitbroken.checks.ci.shutil.which", lambda name: "/usr/bin/gh"
    )

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="not logged in")

    monkeypatch.setattr("isitbroken.checks.ci.subprocess.run", fake_run)
    assert CiCheck()._auth_token() is None


def test_gh_hang_is_anonymous(monkeypatch):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(
        "isitbroken.checks.ci.shutil.which", lambda name: "/usr/bin/gh"
    )

    def fake_run(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 5)

    monkeypatch.setattr("isitbroken.checks.ci.subprocess.run", fake_run)
    assert CiCheck()._auth_token() is None


def test_no_token_no_gh_is_anonymous(monkeypatch):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr("isitbroken.checks.ci.shutil.which", lambda name: None)
    assert CiCheck()._auth_token() is None
