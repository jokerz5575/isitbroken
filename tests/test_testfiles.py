from __future__ import annotations

from pathlib import Path

from isitbroken.testfiles import find_test_files


def test_find_test_files_matches_gaps_signals(tmp_path):
    """The shared module carries gaps' two signals exactly: naming
    convention anywhere + source files under a test dir, minus fixtures
    and package scaffolding."""
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    (root / "tests" / "__init__.py").write_text("")
    (root / "tests" / "fixtures").mkdir()
    (root / "tests" / "fixtures" / "x.yaml").write_text("k: v\n")
    (root / "test").mkdir()
    (root / "test" / "visit_status_workflow.js").write_text("// test\n")

    found = {p.relative_to(root) for p in find_test_files(root)}
    assert found == {Path("tests/test_a.py"), Path("test/visit_status_workflow.js")}


def test_find_test_files_prunes_and_caps(tmp_path):
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    for i in range(5):
        (root / "tests" / f"test_{i}.py").write_text("x\n")
    (root / "node_modules" / "tests").mkdir(parents=True)
    (root / "node_modules" / "tests" / "test_junk.py").write_text("x\n")

    assert len(find_test_files(root, limit=2)) == 2  # cap stops the walk
    assert len(find_test_files(root)) == 5  # node_modules never searched
