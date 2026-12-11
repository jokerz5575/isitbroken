from __future__ import annotations

import os

from isitbroken.cache import Cache
from isitbroken.checks import TestsCheck
from isitbroken.checks.base import Repo, Status


def run_check(path, cache: Cache | None = None, timeout: float = 120.0) -> object:
    return TestsCheck(cache=cache, timeout=timeout).run(
        Repo(path=path, name=path.name)
    )


def test_no_tests_detected(make_repo):
    repo = make_repo("plain")
    result = run_check(repo)
    assert result.status is Status.SKIP
    assert "no tests" in result.summary


def test_make_recipe_missing_command_is_warn_not_fail(make_repo):
    """`make test` whose command isn't on PATH dies with Error 127 before any
    test runs — that's "can't verify" (warn), not "tests are broken" (fail).

    Reproduced live against vigil: `$(PYTEST)` unresolvable → make exit 2 →
    reported as FAIL "failed (exit 2)".
    """
    repo = make_repo("make-missing")
    (repo / "Makefile").write_text("test:\n\tdefinitely_not_a_command_xyz\n")
    result = run_check(repo)
    assert result.status is Status.WARN
    assert "definitely_not_a_command_xyz not installed" in result.summary


def test_passing_pytest_suite(make_repo):
    repo = make_repo("tested")
    (repo / "test_ok.py").write_text("def test_ok():\n    assert 1 == 1\n")
    result = run_check(repo)
    assert result.status is Status.PASS
    assert result.details["runner"] == "pytest"
    assert "1 passed" in result.summary


def test_failing_pytest_suite(make_repo):
    repo = make_repo("broken")
    (repo / "test_bad.py").write_text("def test_bad():\n    assert False\n")
    result = run_check(repo)
    assert result.status is Status.FAIL
    assert result.details["exit_code"] != 0
    assert "failed" in result.summary


def test_tox_preferred_over_pytest(make_repo):
    repo = make_repo("toxed")
    (repo / "tox.ini").write_text("[tox]\nenvlist = py311\n")
    (repo / "test_a.py").write_text("def test_a():\n    pass\n")
    result = run_check(repo)
    # tox not installed -> WARN "tox not installed", but detection picked tox
    assert result.details["runner"] == "tox"


def test_cache_hit_skips_rerun(make_repo, tmp_path):
    repo = make_repo("cached")
    (repo / "test_c.py").write_text("def test_c():\n    assert True\n")
    cache = Cache(tmp_path / "cache.sqlite3")

    first = run_check(repo, cache=cache)
    assert first.status is Status.PASS
    assert first.details["cached"] is False

    second = run_check(repo, cache=cache)
    assert second.status is Status.PASS
    assert second.details["cached"] is True
    assert second.summary == first.summary


def test_timeout_budget_is_part_of_cache_key(make_repo, tmp_path):
    """A verdict computed under one --timeout must not be served to another.

    The summary embeds the budget ("timed out after 1s"), so serving it to a
    patient run both lies about the verdict and about the number.
    """
    repo = make_repo("slow")
    (repo / "test_slow.py").write_text(
        "import time\n\n\ndef test_slow():\n    time.sleep(3)\n"
    )
    cache = Cache(tmp_path / "cache.sqlite3")

    impatient = run_check(repo, cache=cache, timeout=1)
    assert impatient.status is Status.FAIL
    assert "timed out after 1s" in impatient.summary
    assert impatient.details["cached"] is False

    patient = run_check(repo, cache=cache, timeout=10)
    assert patient.details["cached"] is False  # key must differ by timeout
    assert patient.status is Status.PASS
    assert "timed out" not in patient.summary


def test_env_dependent_warn_is_never_cached(make_repo, tmp_path, monkeypatch):
    """'pytest not installed' describes this machine, not the commit.

    A scan from an environment without pytest must not poison later scans
    from healthy environments (organic repro: stripped-PATH run, then a
    normal run served the WARN with cached: True).
    """
    repo = make_repo("envful")
    (repo / "test_env.py").write_text("def test_env():\n    assert True\n")
    cache = Cache(tmp_path / "cache.sqlite3")

    with monkeypatch.context() as m:
        m.setattr(
            TestsCheck,
            "_detect",
            lambda self, root: ("pytest", ["no-such-runner-for-isitbroken"]),
        )
        first = run_check(repo, cache=cache)
    assert first.status is Status.WARN
    assert "not installed" in first.summary
    assert first.details["cached"] is False

    second = run_check(repo, cache=cache)  # healthy env: pytest really exists
    assert second.details["cached"] is False  # WARN must not have been stored
    assert second.status is Status.PASS


def test_modified_tracked_file_invalidates_cache(make_repo, tmp_path):
    """Editing a COMMITTED file without committing must not serve the stale pass.

    The untracked-file and commit-change paths are pinned elsewhere; this
    covers the third fingerprint input: `git diff HEAD` for tracked edits.
    """
    from conftest import git

    repo = make_repo("tracked")
    (repo / "test_t.py").write_text("def test_t():\n    assert True\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "tests")
    cache = Cache(tmp_path / "cache.sqlite3")

    first = run_check(repo, cache=cache)
    assert first.status is Status.PASS
    assert first.details["cached"] is False

    (repo / "test_t.py").write_text("def test_t():\n    assert False\n")  # uncommitted edit
    second = run_check(repo, cache=cache)
    assert second.details["cached"] is False  # diff-HEAD fingerprint must invalidate
    assert second.status is Status.FAIL


def test_edit_invalidates_cache(make_repo, tmp_path):
    repo = make_repo("edited")
    (repo / "test_e.py").write_text("def test_e():\n    assert True\n")
    cache = Cache(tmp_path / "cache.sqlite3")

    first = run_check(repo, cache=cache)
    assert first.details["cached"] is False

    (repo / "test_e.py").write_text("def test_e():\n    assert False\n")
    second = run_check(repo, cache=cache)
    assert second.details["cached"] is False
    assert second.status is Status.FAIL


def test_commit_invalidates_cache(make_repo, tmp_path):
    from conftest import git

    repo = make_repo("committed")
    (repo / "test_k.py").write_text("def test_k():\n    assert True\n")
    cache = Cache(tmp_path / "cache.sqlite3")

    first = run_check(repo, cache=cache)
    assert first.details["cached"] is False

    git(repo, "add", ".")
    git(repo, "commit", "-qm", "add tests")
    second = run_check(repo, cache=cache)
    assert second.details["cached"] is False


def test_untracked_source_change_invalidates(make_repo, tmp_path):
    repo = make_repo("untracked")
    (repo / "test_u.py").write_text("def test_u():\n    assert True\n")
    cache = Cache(tmp_path / "cache.sqlite3")

    first = run_check(repo, cache=cache)
    assert first.details["cached"] is False

    # new untracked test file -> must not reuse the old verdict
    (repo / "test_new.py").write_text("def test_new():\n    assert False\n")
    second = run_check(repo, cache=cache)
    assert second.details["cached"] is False
    assert second.status is Status.FAIL


def test_missing_dependency_is_warn_not_fail(make_repo):
    """Fresh clone without `pip install -e .`: collection dies on import."""
    repo = make_repo("needs-deps")
    (repo / "test_dep.py").write_text(
        "import totally_missing_module_xyz\n\ndef test_x():\n    pass\n"
    )
    result = run_check(repo)
    assert result.status is Status.WARN
    assert "deps not installed" in result.summary
    assert "totally_missing_module_xyz" in result.summary


def test_broken_test_is_still_fail(make_repo):
    """A plain assertion failure must never be soft-pedalled as WARN."""
    repo = make_repo("broken-assert")
    (repo / "test_b.py").write_text("def test_b():\n    assert 1 == 2\n")
    result = run_check(repo)
    assert result.status is Status.FAIL


def test_suite_timeout_is_fail(make_repo):
    from isitbroken.checks import TestsCheck
    from isitbroken.checks.base import Repo

    repo = make_repo("slow")
    (repo / "test_slow.py").write_text(
        "import time\n\ndef test_slow():\n    time.sleep(30)\n"
    )
    result = TestsCheck(timeout=1.0).run(Repo(path=repo, name=repo.name))
    assert result.status is Status.FAIL
    assert "timed out" in result.summary


def test_no_tests_collected_is_warn(make_repo):
    """pytest exit code 5 = nothing collected: not broken, not verified."""
    repo = make_repo("hollow")
    (repo / "test_hollow.py").write_text("def helper():\n    return 1\n")
    result = run_check(repo)
    assert result.status is Status.WARN
    assert result.summary == "no tests collected"


def test_error_is_never_cached(make_repo, tmp_path, monkeypatch):
    """An ERROR describes a broken invocation or moment, not the commit.

    Same contract as the env-dependent WARNs above (and the run() comment):
    only PASS/FAIL/SKIP may be stored, or a one-off spawn failure would be
    served to later scans as the commit's verdict.
    """
    from isitbroken.checks import tests as tests_mod

    repo = make_repo("errored")
    (repo / "test_err.py").write_text("def test_err():\n    assert True\n")
    cache = Cache(tmp_path / "cache.sqlite3")
    real_run = tests_mod.subprocess.run

    def flaky(*args, **kwargs):
        if args[0][0] == "git":
            return real_run(*args, **kwargs)
        raise OSError("cannot spawn")

    with monkeypatch.context() as m:
        m.setattr(tests_mod.subprocess, "run", flaky)
        first = run_check(repo, cache=cache)
    assert first.status is Status.ERROR
    assert first.details["cached"] is False

    second = run_check(repo, cache=cache)  # healthy invocation
    assert second.details["cached"] is False  # ERROR must not have been stored
    assert second.status is Status.PASS


def test_tests_details_carry_failed_and_passed_counts(make_repo):
    """Structured counts ride in details (evidence for `why`, counters for
    `changes`) alongside the human summary."""
    repo = make_repo("counts")
    (repo / "test_c.py").write_text("def test_c():\n    assert False\n")
    result = run_check(repo)
    assert result.details["failed"] == 1
    assert result.details["passed"] == 0

    (repo / "test_c.py").write_text("def test_c():\n    assert True\n")
    result = run_check(repo)
    assert result.details["failed"] == 0
    assert result.details["passed"] == 1


def test_no_runner_with_test_material_is_warn_not_skip(make_repo):
    """Test files with nothing to run them is unverifiable (warn), not
    "no tests detected" (skip) — the gap this campaign closes."""
    repo = make_repo("js-tests")
    (repo / "test").mkdir()
    (repo / "test" / "visit_status_workflow.js").write_text("// t\n")

    result = run_check(repo)
    assert result.status is Status.WARN
    assert result.summary == "tests found (1 file) but no runner"
    assert result.details["test_files"] == 1


def test_no_material_no_runner_stays_skip(make_repo):
    """The WARN only fires when test material exists — a plain repo keeps
    the honest "no tests detected" skip."""
    repo = make_repo("plain")
    result = run_check(repo)
    assert result.status is Status.SKIP
    assert "no tests detected" in result.summary
    assert result.details.get("test_files") is None


def test_npm_declared_script_selects_npm(make_repo):
    repo = make_repo("npmrepo")
    (repo / "package.json").write_text('{"scripts": {"test": "jest"}}')
    assert TestsCheck()._detect(repo) == ("npm", ["npm", "test"])


def test_npm_placeholder_is_not_a_suite(make_repo):
    """`npm init`'s boilerplate declares no suite — a JS repo whose only
    "test" is the placeholder must not report `fail` (Review Focus 2)."""
    repo = make_repo("placeholder")
    (repo / "package.json").write_text(
        '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}'
    )
    (repo / "test").mkdir()
    (repo / "test" / "x.test.js").write_text("it('x', () => {});\n")

    assert TestsCheck()._detect(repo) is None  # falls through
    result = run_check(repo)
    assert result.status is Status.WARN
    assert "but no runner" in result.summary


def test_composer_and_phpunit_selection(make_repo):
    composer = make_repo("composer")
    (composer / "composer.json").write_text('{"scripts": {"test": "phpunit"}}')
    assert TestsCheck()._detect(composer) == ("composer", ["composer", "test"])

    phpunit = make_repo("phpunit")
    (phpunit / "phpunit.xml").write_text("<phpunit/>\n")
    assert TestsCheck()._detect(phpunit) == ("phpunit", ["phpunit"])

    vendored = make_repo("vendored")
    (vendored / "phpunit.xml.dist").write_text("<phpunit/>\n")
    (vendored / "vendor" / "bin").mkdir(parents=True)
    local = vendored / "vendor" / "bin" / "phpunit"
    local.write_text("#!/bin/sh\n")
    local.chmod(0o755)  # a runnable file — see test_phpunit_vendor_needs_an_executable_file
    assert TestsCheck()._detect(vendored) == (
        "phpunit",
        [str(vendored / "vendor" / "bin" / "phpunit")],
    )


def test_composer_without_script_or_config_falls_through(make_repo):
    """Bare composer.json never runs bare phpunit on nothing (resolution 2)."""
    repo = make_repo("bare-composer")
    (repo / "composer.json").write_text('{"name": "x/y"}')
    (repo / "tests").mkdir()
    (repo / "tests" / "FooTest.php").write_text("<?php\n")

    assert TestsCheck()._detect(repo) is None
    result = run_check(repo)
    assert result.status is Status.WARN
    assert "but no runner" in result.summary


def test_go_mod_selects_go_test(make_repo):
    repo = make_repo("gorepo")
    (repo / "go.mod").write_text("module example.com/x\n")
    assert TestsCheck()._detect(repo) == ("go", ["go", "test", "./..."])


def test_malformed_manifest_never_crashes_detection(make_repo):
    repo = make_repo("broken-json")
    (repo / "package.json").write_text("{not json")
    (repo / "test").mkdir()
    (repo / "test" / "x.test.js").write_text("x\n")

    assert TestsCheck()._detect(repo) is None
    assert run_check(repo).status is Status.WARN  # WP1 verdict, no exception


def test_make_still_beats_ecosystem_runners(make_repo):
    """Declared intent wins: a Makefile test target beats package.json."""
    repo = make_repo("mixed")
    (repo / "Makefile").write_text("test:\n\ttrue\n")
    (repo / "package.json").write_text('{"scripts": {"test": "jest"}}')
    assert TestsCheck()._detect(repo)[0] == "make"


def _stub_runner(tmp_path, monkeypatch, name: str, script: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    stub = bin_dir / name
    stub.write_text(f"#!/bin/sh\n{script}\n")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")


def test_phpunit_empty_suite_is_warn_not_pass(make_repo, tmp_path, monkeypatch):
    """phpunit exits 0 on "No tests executed!" — a suite that verified
    nothing must never report PASS (Review Focus 3)."""
    _stub_runner(tmp_path, monkeypatch, "phpunit", 'echo "No tests executed!"; exit 0')
    repo = make_repo("empty-phpunit")
    (repo / "phpunit.xml").write_text("<phpunit/>\n")

    result = run_check(repo)
    assert result.status is Status.WARN
    assert result.summary == "no tests collected"


def test_jest_no_tests_found_exit_1_is_warn_not_fail(make_repo, tmp_path, monkeypatch):
    """"No tests found" with exit 1 is unverifiable, not broken."""
    _stub_runner(tmp_path, monkeypatch, "npm", 'echo "No tests found"; exit 1')
    repo = make_repo("jest-none")
    (repo / "package.json").write_text('{"scripts": {"test": "jest"}}')

    result = run_check(repo)
    assert result.status is Status.WARN
    assert result.summary == "no tests collected"


def test_go_no_test_files_is_warn(make_repo, tmp_path, monkeypatch):
    _stub_runner(tmp_path, monkeypatch, "go", 'echo "?   pkg [no test files]"; exit 0')
    repo = make_repo("go-none")
    (repo / "go.mod").write_text("module example.com/x\n")

    result = run_check(repo)
    assert result.status is Status.WARN
    assert result.summary == "no tests collected"


def test_go_mixed_monorepo_is_not_empty(make_repo, tmp_path, monkeypatch):
    """[no test files] for one package alongside real results is NOT an
    empty run — tests ran and passed."""
    _stub_runner(
        tmp_path,
        monkeypatch,
        "go",
        'printf "?   a [no test files]\\nok  b  0.01s\\n"; exit 0',
    )
    repo = make_repo("go-mixed")
    (repo / "go.mod").write_text("module example.com/x\n")

    assert run_check(repo).status is Status.PASS


def test_real_suite_results_unchanged(make_repo, tmp_path, monkeypatch):
    """Counts in the output mean tests ran: exit-code verdicts stand."""
    _stub_runner(tmp_path, monkeypatch, "npm", 'echo "3 passed"; exit 0')
    ok = make_repo("npm-ok")
    (ok / "package.json").write_text('{"scripts": {"test": "jest"}}')
    assert run_check(ok).status is Status.PASS

    _stub_runner(tmp_path, monkeypatch, "npm", 'echo "1 failed"; exit 1')
    bad = make_repo("npm-bad")
    (bad / "package.json").write_text('{"scripts": {"test": "jest"}}')
    result = run_check(bad)
    assert result.status is Status.FAIL
    assert "1 failed" in result.summary


def test_wrong_shaped_scripts_key_never_crashes(make_repo):
    """`scripts` as a string/list is valid JSON — it must select nothing,
    never raise (Check contract) and never report error (gate)."""
    for i, body in enumerate(('{"scripts": "jest"}', '{"scripts": ["test"]}')):
        npm = make_repo(f"npm-bad-{i}")
        (npm / "package.json").write_text(body)
        assert TestsCheck()._detect(npm) is None

        composer = make_repo(f"composer-bad-{i}")
        (composer / "composer.json").write_text(body)
        assert TestsCheck()._detect(composer) is None


def test_phpunit_vendor_needs_an_executable_file(make_repo):
    """A directory or non-executable at vendor/bin/phpunit is functionally
    a missing runner: fall back to PATH phpunit, never error."""
    dirmode = make_repo("phpunit-dir")
    (dirmode / "phpunit.xml").write_text("<phpunit/>\n")
    (dirmode / "vendor" / "bin" / "phpunit").mkdir(parents=True)
    assert TestsCheck()._detect(dirmode) == ("phpunit", ["phpunit"])

    noexec = make_repo("phpunit-noexec")
    (noexec / "phpunit.xml").write_text("<phpunit/>\n")
    (noexec / "vendor" / "bin").mkdir(parents=True)
    (noexec / "vendor" / "bin" / "phpunit").write_text("#!/bin/sh\n")
    assert TestsCheck()._detect(noexec) == ("phpunit", ["phpunit"])


def test_mocha_counts_are_evidence_tests_ran(make_repo, tmp_path, monkeypatch):
    """'5 passing' plus content that merely PRINTS 'No tests found' is a
    passing suite — mocha counts must keep it out of the empty-suite warn."""
    _stub_runner(
        tmp_path,
        monkeypatch,
        "npm",
        'printf "No tests found for config\\n5 passing (10ms)\\n"; exit 0',
    )
    repo = make_repo("mocha")
    (repo / "package.json").write_text('{"scripts": {"test": "mocha"}}')

    result = run_check(repo)
    assert result.status is Status.PASS
    assert "5 passing" in result.summary
