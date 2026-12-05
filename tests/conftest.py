from __future__ import annotations

import os
import shutil
import textwrap
from pathlib import Path

import pytest

from kiriwake.model import Matrix

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parent / "examples"

CALC = textwrap.dedent('''\
    def price(qty, member):
        total = qty * 100
        if member:
            total -= 10
            total = max(total, 0)
        return total


    def label(n):
        if n > 3:
            return "many"
        return "few"
''')


@pytest.fixture
def calc_project(tmp_path: Path) -> Path:
    """A tiny project and a hand-made matrix: t_member runs the member branch, and
    nothing separates line 4 from line 5 (one ambiguity group)."""
    (tmp_path / "calc.py").write_text(CALC)
    return tmp_path


@pytest.fixture
def calc_matrix(calc_project: Path) -> Matrix:
    m = Matrix(str(calc_project), adapter="test")
    m.add_test("t_plain", "passed", {"calc.py": [2, 3, 6]})
    m.add_test("t_member", "failed", {"calc.py": [2, 3, 4, 5, 6]})
    m.add_test("t_label", "passed", {"calc.py": [10, 11, 12]})
    m.add_test("t_skip", "skipped", {})
    m.add_executable("calc.py", [2, 3, 4, 5, 6, 10, 11, 12])
    return m


def copy_example(name: str, dst: Path) -> Path:
    out = dst / name
    shutil.copytree(EXAMPLES / name, out, ignore=shutil.ignore_patterns(
        ".kiriwake", "node_modules", "__pycache__", ".pytest_cache", "target"))
    return out


def has(tool: str) -> bool:
    return shutil.which(tool) is not None


os.environ.pop("KIRIWAKE_LANG", None)
