from __future__ import annotations

import json
from pathlib import Path

import pytest

from kiriwake.cli import main
from kiriwake.model import Matrix


def _run(args: list[str], capsys) -> tuple[int, str, str]:  # type: ignore[no-untyped-def]
    code = main(args)
    out, err = capsys.readouterr()
    return code, out, err


def test_version(capsys) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0


def test_suggest_json_and_gate(calc_project: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    m = Matrix(str(calc_project))
    m.add_test("t1", "passed", {"calc.py": [2, 3, 6, 10, 12]})
    m.save(str(calc_project / ".kiriwake" / "matrix.json"))
    code, out, _ = _run(["suggest", "--root", str(calc_project), "--format", "json"], capsys)
    assert code == 0 and json.loads(out)["groups"]
    code, out, _ = _run(["metrics", "--root", str(calc_project), "--format", "json"], capsys)
    assert code == 0 and json.loads(out)["tests"] == 1
    (calc_project / "kiriwake.toml").write_text("[gate]\nmax_largest_group = 1\n")
    code, out, err = _run(["ci", "--root", str(calc_project), "--matrix",
                           str(calc_project / ".kiriwake" / "matrix.json"), "--no-annotations"], capsys)
    assert code == 1, err


def test_check_require_split(calc_project: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    b = Matrix(str(calc_project))
    b.add_test("t1", "passed", {"calc.py": [2, 3, 6, 10, 12]})
    a = Matrix(str(calc_project))
    a.add_test("t1", "passed", {"calc.py": [2, 3, 6, 10, 12]})
    b.save(str(calc_project / "before.json"))
    a.save(str(calc_project / "after.json"))
    code, _, _ = _run(["check", str(calc_project / "before.json"), str(calc_project / "after.json"),
                       "--require-split", "1", "--root", str(calc_project)], capsys)
    assert code == 1
    a.add_test("t2", "passed", {"calc.py": [10, 12]})
    a.save(str(calc_project / "after.json"))
    code, _, _ = _run(["check", str(calc_project / "before.json"), str(calc_project / "after.json"),
                       "--require-split", "1", "--root", str(calc_project)], capsys)
    assert code == 0


def test_errors_map_to_exit_codes(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    code, _, err = _run(["suggest", "--root", str(tmp_path)], capsys)
    assert code == 2 and err.strip()
    (tmp_path / "kiriwake.toml").write_text("bogus = 1\n")
    code, _, err = _run(["metrics", "--root", str(tmp_path)], capsys)
    assert code == 2 and "bogus" in err


def test_init_writes_config(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    (tmp_path / "go.mod").write_text("module x\n")
    code, _, _ = _run(["init", "--root", str(tmp_path)], capsys)
    assert code == 0
    assert 'adapter = "go"' in (tmp_path / "kiriwake.toml").read_text()
    code, _, _ = _run(["init", "--root", str(tmp_path)], capsys)
    assert code == 2


def test_next_markdown_and_bad_model(calc_matrix: Matrix, calc_project: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    calc_matrix.save(str(calc_project / ".kiriwake" / "matrix.json"))
    code, out, _ = _run(["next", "--root", str(calc_project), "--lang", "en"], capsys)
    assert code == 0 and "information gain" in out and "calc.py:4" in out
    code, out, _ = _run(["next", "--root", str(calc_project), "--format", "json"], capsys)
    assert code == 0 and json.loads(out)["state"]["failing"] == 1
    code, _, err = _run(["next", "--root", str(calc_project), "--q", "0.001"], capsys)
    assert code == 2 and "eps" in err


def test_skill_install(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    code, _, _ = _run(["skill", "--root", str(tmp_path)], capsys)
    skill = tmp_path / ".claude" / "skills" / "kiriwake"
    assert code == 0 and (skill / "SKILL.md").read_text().startswith("---\nname: kiriwake")
    assert (skill / "references" / "metamorphic-tests.md").exists()
    code, _, err = _run(["skill", "--root", str(tmp_path)], capsys)
    assert code == 2 and "--force" in err
