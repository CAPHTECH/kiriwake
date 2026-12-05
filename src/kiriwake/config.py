"""Project configuration.

Read from ``kiriwake.toml`` (top level) or ``pyproject.toml`` (``[tool.kiriwake]``) in the
project root. Command-line flags override the file. Every key is optional.

.. code-block:: toml

    adapter = "pytest"          # pytest | jest | go | cargo | command  (default: detected)
    source = ["src"]            # what to measure, relative to the root
    include = []                # analyse only files matching these globs
    exclude = ["*/migrations/*"]  # added to the default test-file excludes
    test_args = ["-x"]          # extra arguments for the test runner
    matrix = ".kiriwake/matrix.json"
    lang = "ja"                 # ja | en
    timeout = 1800              # seconds for the whole test run

    [command]                   # adapter = "command": any language, one process per test
    list = "..."                # prints one test id per line
    run = "... {test} ... {coverage_file}"
    format = "lcov"             # lcov | gocover
    jobs = 4

    [gate]                      # `kiriwake ci` fails (exit 1) when a limit is crossed
    max_ambiguous_groups = 20
    max_largest_group = 8
    min_ddu = 0.4
    max_groups_in_changed_files = 0
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import Any

from .errors import ConfigError

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

DEFAULT_EXCLUDE = [
    "tests/*", "test/*", "*/tests/*", "*/test/*", "__tests__/*", "*/__tests__/*",
    "test_*.py", "*/test_*.py", "*_test.py", "conftest.py", "*/conftest.py",
    "*.test.*", "*.spec.*", "*_test.go",
    "node_modules/*", "*/node_modules/*", "vendor/*", ".venv/*", "venv/*", "*/site-packages/*",
]

ADAPTERS = ("pytest", "jest", "go", "cargo", "command")
_KEYS = {"adapter", "source", "include", "exclude", "test_args", "matrix", "lang", "timeout",
         "command", "gate", "base_env", "use_default_excludes"}
_GATE_KEYS = {"max_ambiguous_groups", "max_largest_group", "min_ddu", "max_groups_in_changed_files",
              "max_blocks_in_ambiguous_groups"}


@dataclass
class CommandConfig:
    list: str = ""
    run: str = ""
    format: str = "lcov"
    jobs: int = 0  # 0 = number of CPUs


@dataclass
class Gate:
    max_ambiguous_groups: int | None = None
    max_largest_group: int | None = None
    max_blocks_in_ambiguous_groups: int | None = None
    min_ddu: float | None = None
    max_groups_in_changed_files: int | None = None


@dataclass
class Config:
    root: str
    adapter: str | None = None
    source: list[str] = field(default_factory=list)
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    use_default_excludes: bool = True
    test_args: list[str] = field(default_factory=list)
    matrix: str = ".kiriwake/matrix.json"
    lang: str | None = None
    timeout: float = 1800
    base_env: str | None = None  # jest: test environment to wrap (node, jsdom, or a module name)
    command: CommandConfig = field(default_factory=CommandConfig)
    gate: Gate = field(default_factory=Gate)
    origin: str | None = None  # file the config came from
    only: list[str] | None = None  # run just these test ids (set by `kiriwake next --run`, not from TOML)
    # seconds for running the tests once built; adapters that build first (cargo) start it after
    # the build. Set by `kiriwake probe` per change, not from TOML. None: only `timeout` applies.
    test_timeout: float | None = None

    @property
    def excludes(self) -> list[str]:
        return (DEFAULT_EXCLUDE if self.use_default_excludes else []) + self.exclude

    def matrix_path(self) -> str:
        return self.matrix if os.path.isabs(self.matrix) else os.path.join(self.root, self.matrix)


def _strs(v: Any, key: str, origin: str) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, list) and all(isinstance(x, str) for x in v):
        return list(v)
    raise ConfigError(f"{origin}: `{key}` must be a string or a list of strings")


def load_config(root: str = ".") -> Config:
    root = os.path.abspath(root)
    cfg = Config(root=root)
    raw: dict[str, Any] | None = None
    for name in ("kiriwake.toml", ".kiriwake.toml"):
        p = os.path.join(root, name)
        if os.path.exists(p):
            raw, cfg.origin = _read_toml(p), p
            break
    if raw is None:
        p = os.path.join(root, "pyproject.toml")
        if os.path.exists(p):
            data = _read_toml(p)
            tool = data.get("tool", {}).get("kiriwake")
            if tool is not None:
                raw, cfg.origin = tool, f"{p} [tool.kiriwake]"
    if raw:
        apply(cfg, raw, cfg.origin or "config")
    return cfg


def _read_toml(path: str) -> dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            data: dict[str, Any] = tomllib.load(fh)
            return data
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: invalid TOML ({e})") from e


def apply(cfg: Config, raw: dict[str, Any], origin: str) -> None:
    unknown = set(raw) - _KEYS
    if unknown:
        raise ConfigError(f"{origin}: unknown key(s): {', '.join(sorted(unknown))}",
                          hint=f"known keys: {', '.join(sorted(_KEYS))}")
    if "adapter" in raw:
        if raw["adapter"] not in ADAPTERS:
            raise ConfigError(f"{origin}: adapter must be one of {', '.join(ADAPTERS)}")
        cfg.adapter = raw["adapter"]
    for key in ("source", "include", "exclude", "test_args"):
        if key in raw:
            setattr(cfg, key, _strs(raw[key], key, origin))
    if "use_default_excludes" in raw:
        cfg.use_default_excludes = bool(raw["use_default_excludes"])
    if "matrix" in raw:
        cfg.matrix = str(raw["matrix"])
    if "lang" in raw:
        if raw["lang"] not in ("ja", "en"):
            raise ConfigError(f"{origin}: lang must be 'ja' or 'en'")
        cfg.lang = raw["lang"]
    if "timeout" in raw:
        try:
            cfg.timeout = float(raw["timeout"])
        except (TypeError, ValueError) as e:
            raise ConfigError(f"{origin}: timeout must be a number of seconds") from e
    if "base_env" in raw:
        cfg.base_env = str(raw["base_env"])
    if "command" in raw:
        c = raw["command"]
        if not isinstance(c, dict):
            raise ConfigError(f"{origin}: [command] must be a table")
        bad = set(c) - {"list", "run", "format", "jobs"}
        if bad:
            raise ConfigError(f"{origin}: unknown key(s) in [command]: {', '.join(sorted(bad))}")
        cfg.command = CommandConfig(
            list=str(c.get("list", "")), run=str(c.get("run", "")),
            format=str(c.get("format", "lcov")), jobs=int(c.get("jobs", 0)),
        )
        if cfg.command.format not in ("lcov", "gocover"):
            raise ConfigError(f"{origin}: [command] format must be 'lcov' or 'gocover'")
    if "gate" in raw:
        g = raw["gate"]
        if not isinstance(g, dict):
            raise ConfigError(f"{origin}: [gate] must be a table")
        bad = set(g) - _GATE_KEYS
        if bad:
            raise ConfigError(f"{origin}: unknown key(s) in [gate]: {', '.join(sorted(bad))}",
                              hint=f"known: {', '.join(sorted(_GATE_KEYS))}")
        for k, v in g.items():
            setattr(cfg.gate, k, float(v) if k == "min_ddu" else int(v))


def detect_adapter(root: str) -> str | None:
    """Guess the adapter from files in the project root."""
    j = os.path.join
    if os.path.exists(j(root, "go.mod")):
        return "go"
    if os.path.exists(j(root, "Cargo.toml")):
        return "cargo"
    pkg = j(root, "package.json")
    if os.path.exists(pkg):
        try:
            import json

            with open(pkg, encoding="utf-8") as fh:
                data = json.load(fh)
            deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
            if "jest" in deps or "jest" in data or "jest" in str(data.get("scripts", {})):
                return "jest"
        except (OSError, ValueError):
            pass
        if any(os.path.exists(j(root, f"jest.config.{e}")) for e in ("js", "cjs", "mjs", "ts", "json")):
            return "jest"
    for f in ("pytest.ini", "pyproject.toml", "setup.cfg", "setup.py", "tox.ini", "conftest.py"):
        if os.path.exists(j(root, f)):
            return "pytest"
    import glob

    if glob.glob(j(root, "test*", "**", "test_*.py"), recursive=True) or glob.glob(j(root, "test_*.py")):
        return "pytest"
    return None
