from __future__ import annotations

import json
from pathlib import Path

import pytest

from kiriwake.errors import MatrixFormatError
from kiriwake.model import Matrix


def test_round_trip(calc_matrix: Matrix, tmp_path: Path) -> None:
    p = tmp_path / "m.json"
    calc_matrix.save(str(p))
    m2 = Matrix.load(str(p))
    assert m2.test_ids() == ["t_plain", "t_member", "t_label"]
    assert m2.tests_at("calc.py", 4) == {"t_member"}
    assert m2.outcome("t_skip") == "skipped"
    assert m2.files["calc.py"].executable == {2, 3, 4, 5, 6, 10, 11, 12}
    assert m2.counts() == {"passed": 2, "failed": 1, "error": 0, "skipped": 1}


def test_absolute_paths_become_relative(calc_project: Path) -> None:
    m = Matrix(str(calc_project))
    m.add_test("t", "passed", {str(calc_project / "calc.py"): [2]})
    assert list(m.files) == ["calc.py"]


def test_readding_a_test_merges(calc_project: Path) -> None:
    m = Matrix(str(calc_project))
    m.add_test("t", "passed", {"calc.py": [2]})
    m.add_test("t", "failed", {"calc.py": [3]})
    assert m.outcome("t") == "failed"
    assert m.tests_at("calc.py", 2) == m.tests_at("calc.py", 3) == {"t"}


def test_bad_outcome(calc_project: Path) -> None:
    with pytest.raises(MatrixFormatError):
        Matrix(str(calc_project)).add_test("t", "exploded")


@pytest.mark.parametrize("raw", [
    [], {"schema": "kiriwake.matrix/1"}, {"schema": "other/9", "tests": [], "files": {}},
    {"schema": "kiriwake.matrix/1", "root": ".", "tests": [{"id": "a", "outcome": "passed"}],
     "files": {"x.py": {"lines": {"1": [5]}}}},
])
def test_invalid_matrices_are_rejected(raw: object) -> None:
    with pytest.raises(MatrixFormatError):
        Matrix.from_json(raw)


def test_load_prototype_format(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x = 1\n")
    a = str(tmp_path / "a.py")
    proto = {"outcomes": {"t1": "passed", "t2": "failed"},
             "files": {a: {"3": ["t1", "t2"], "4": ["t2"]}}}
    p = tmp_path / "old.json"
    p.write_text(json.dumps(proto))
    m = Matrix.load(str(p))
    assert m.tests_at("a.py", 4) == {"t2"}
    assert m.outcome("t2") == "failed"


def test_missing_file_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(MatrixFormatError) as e:
        Matrix.load(str(tmp_path / "nope.json"))
    assert e.value.exit_code == 2
