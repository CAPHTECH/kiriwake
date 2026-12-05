from __future__ import annotations

from pathlib import Path

import pytest

from kiriwake.config import detect_adapter, load_config
from kiriwake.errors import ConfigError


def test_defaults(tmp_path: Path) -> None:
    cfg = load_config(str(tmp_path))
    assert cfg.adapter is None or cfg.adapter == "auto" or isinstance(cfg.adapter, str)
    assert cfg.matrix_path().endswith(".kiriwake/matrix.json")
    assert any("node_modules" in p for p in cfg.excludes)


def test_kiriwake_toml(tmp_path: Path) -> None:
    (tmp_path / "kiriwake.toml").write_text(
        'adapter = "pytest"\nsource = ["src"]\n[gate]\nmax_largest_group = 5\n')
    cfg = load_config(str(tmp_path))
    assert cfg.adapter == "pytest" and cfg.source == ["src"]
    assert cfg.gate.max_largest_group == 5


def test_pyproject_section(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[tool.kiriwake]\nsource = ["pkg"]\n')
    assert load_config(str(tmp_path)).source == ["pkg"]


@pytest.mark.parametrize("body", ['adaptr = "pytest"\n', 'source = 3\n', '[gate]\nmax_big = 1\n',
                                  'adapter = "cobol"\n', "not toml ==="])
def test_bad_config_is_a_usage_error(tmp_path: Path, body: str) -> None:
    (tmp_path / "kiriwake.toml").write_text(body)
    with pytest.raises(ConfigError) as e:
        load_config(str(tmp_path))
    assert e.value.exit_code == 2


@pytest.mark.parametrize("files,expected", [
    ({"go.mod": "module x\n"}, "go"),
    ({"package.json": '{"devDependencies": {"jest": "^29"}}'}, "jest"),
    ({"pytest.ini": "[pytest]\n"}, "pytest"),
    ({"tests/test_a.py": "def test_a(): pass\n"}, "pytest"),
    ({"README": "hi"}, None),
])
def test_detect_adapter(tmp_path: Path, files: dict[str, str], expected: str | None) -> None:
    for name, body in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    assert detect_adapter(str(tmp_path)) == expected
