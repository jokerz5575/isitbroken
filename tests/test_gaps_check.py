from __future__ import annotations

from isitbroken.checks import GapsCheck
from isitbroken.checks.base import Repo, Status


def run_check(path) -> object:
    return GapsCheck().run(Repo(path=path, name=path.name))


def test_complete_repo_passes(make_repo):
    repo = make_repo("full")
    (repo / "README.md").write_text("# hi\n")
    (repo / "LICENSE").write_text("Apache-2.0\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_x.py").write_text("def test_x(): pass\n")
    result = run_check(repo)
    assert result.status is Status.PASS
    assert result.summary == "complete"
    assert result.details["missing"] == []


def test_missing_everything_notes(make_repo):
    repo = make_repo("bare")
    result = run_check(repo)
    assert result.status is Status.NOTE
    assert result.details["missing"] == ["readme", "license", "tests"]
    assert "missing: readme, license, tests" == result.summary


def test_partial_gaps(make_repo):
    repo = make_repo("partial")
    (repo / "README.rst").write_text("hi\n")
    result = run_check(repo)
    assert result.status is Status.NOTE
    assert result.details["present"]["readme"] is True
    assert result.details["missing"] == ["license", "tests"]


def test_root_level_test_files_count(make_repo):
    repo = make_repo("flat")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    (repo / "test_thing.py").write_text("def test_x(): pass\n")
    assert run_check(repo).status is Status.PASS


def test_readme_any_variant_counts(make_repo):
    repo = make_repo("readme-txt")
    (repo / "README.txt").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_y.py").write_text("def test_y(): pass\n")
    assert run_check(repo).status is Status.PASS


def test_empty_tests_dir_does_not_count(make_repo):
    repo = make_repo("empty-tests")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    (repo / "tests").mkdir()  # declared but empty -> not actually tested
    result = run_check(repo)
    assert result.status is Status.NOTE
    assert result.details["missing"] == ["tests"]


def test_nested_test_layout_counts(make_repo):
    """src/pkg/tests/test_x.py — common layout, must be found (with pruning)."""
    repo = make_repo("nested")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    pkg = repo / "src" / "pkg" / "tests"
    pkg.mkdir(parents=True)
    (pkg / "test_nested.py").write_text("def test_n(): pass\n")
    assert run_check(repo).status is Status.PASS


def test_tests_in_junk_dirs_do_not_count(make_repo):
    """A test file inside .venv or node_modules must not satisfy the check."""
    repo = make_repo("junk-tests")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    venv_tests = repo / ".venv" / "lib" / "site-packages"
    venv_tests.mkdir(parents=True)
    (venv_tests / "test_foo.py").write_text("def test_f(): pass\n")
    result = run_check(repo)
    assert result.details["missing"] == ["tests"]


# -- cross-language detection --------------------------------------------
# The old check only matched test_*.py / *_test.py, so a repo with real tests
# in another convention was reported as "missing: tests".


def test_python_test_py_in_test_dir_counts(make_repo):
    """ShieldCrypt layout: test/test.py — matches neither glob, must count."""
    repo = make_repo("py-test-dir")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    d = repo / "ShieldCrypt" / "test"
    d.mkdir(parents=True)
    (d / "test.py").write_text("def test_x(): pass\n")
    assert run_check(repo).status is Status.PASS


def test_javascript_tests_in_test_dir_count(make_repo):
    """demo_clinvio_hu layout: test/visit_status_workflow.js."""
    repo = make_repo("js-tests")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    d = repo / "test"
    d.mkdir()
    (d / "visit_status_workflow.js").write_text("test('ok', () => {})\n")
    assert run_check(repo).status is Status.PASS


def test_java_tests_in_src_test_count(make_repo):
    """nucleus layout: src/test/java/.../FooTest.java."""
    repo = make_repo("java-tests")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    d = repo / "src" / "test" / "java" / "hu" / "clinvio"
    d.mkdir(parents=True)
    (d / "AutoConfigurationTest.java").write_text("class T {}\n")
    assert run_check(repo).status is Status.PASS


def test_js_test_naming_convention_counts_anywhere(make_repo):
    """*.spec.ts at any depth — jest/vitest style, no test dir needed."""
    repo = make_repo("spec-ts")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    pkg = repo / "src" / "widget"
    pkg.mkdir(parents=True)
    (pkg / "widget.spec.ts").write_text("it('works', () => {})\n")
    assert run_check(repo).status is Status.PASS


def test_go_and_ruby_test_naming_count(make_repo):
    repo = make_repo("go-rb")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    (repo / "parser_test.go").write_text("func TestParse(t *testing.T) {}\n")
    assert run_check(repo).status is Status.PASS


def test_fixtures_in_tests_dir_do_not_count(make_repo):
    """vigil-action layout: tests/fixtures/permissive-policy.yaml is a fixture,
    not a test — a data file under tests/ must not satisfy the check."""
    repo = make_repo("fixtures-only")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    d = repo / "tests" / "fixtures"
    d.mkdir(parents=True)
    (d / "permissive-policy.yaml").write_text("rules: []\n")
    result = run_check(repo)
    assert result.details["missing"] == ["tests"]


def test_init_py_alone_in_tests_dir_does_not_count(make_repo):
    """A tests/ package with only __init__.py has no tests in it."""
    repo = make_repo("init-only")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    d = repo / "tests"
    d.mkdir()
    (d / "__init__.py").write_text("")
    result = run_check(repo)
    assert result.details["missing"] == ["tests"]


def test_readme_in_tests_dir_does_not_count(make_repo):
    """Non-source files under tests/ (docs, data) must not count either."""
    repo = make_repo("docs-in-tests")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    d = repo / "tests"
    d.mkdir()
    (d / "README.md").write_text("how to run\n")
    (d / "sample.json").write_text("{}\n")
    assert run_check(repo).details["missing"] == ["tests"]


def test_junk_dirs_still_pruned_for_cross_language(make_repo):
    """A JS test under node_modules/ must not satisfy the check."""
    repo = make_repo("js-junk")
    (repo / "README.md").write_text("hi\n")
    (repo / "LICENSE").write_text("x\n")
    d = repo / "node_modules" / "some-pkg" / "test"
    d.mkdir(parents=True)
    (d / "index.js").write_text("test('x', () => {})\n")
    assert run_check(repo).details["missing"] == ["tests"]
