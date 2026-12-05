"""Adapters: run a project's tests and record which lines each test executed.

Every adapter returns a ``Matrix``. To support a new test framework, either write an
adapter here, use the generic ``command`` adapter (one process per test, LCOV or Go
cover profiles), or produce a ``kiriwake.matrix/1`` file yourself.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from ..config import Config, detect_adapter
from ..errors import CollectError, ConfigError
from ..model import Matrix
from ._proc import reap_orphans

Collector = Callable[[Config, bool], Matrix]


def _pytest(cfg: Config, verbose: bool, in_process: bool = False) -> Matrix:
    from .pytest_adapter import collect

    return collect(cfg, verbose, in_process=in_process)


def _jest(cfg: Config, verbose: bool) -> Matrix:
    from .jest import collect

    return collect(cfg, verbose)


def _go(cfg: Config, verbose: bool) -> Matrix:
    from .command import collect_go

    return collect_go(cfg, verbose)


def _cargo(cfg: Config, verbose: bool) -> Matrix:
    from .cargo import collect

    return collect(cfg, verbose)


def _command(cfg: Config, verbose: bool) -> Matrix:
    from .command import collect_command

    return collect_command(cfg, verbose)


ADAPTERS: dict[str, Collector] = {"pytest": _pytest, "jest": _jest, "go": _go, "cargo": _cargo,
                                   "command": _command}


def collect(cfg: Config, verbose: bool = False, in_process: bool = False) -> Matrix:
    name = cfg.adapter or detect_adapter(cfg.root)
    if name is None:
        raise ConfigError(
            f"could not tell which test framework {cfg.root} uses",
            hint="pass --adapter (pytest, jest, go, cargo, command) or run `kiriwake init`",
        )
    if name not in ADAPTERS:
        raise ConfigError(f"unknown adapter {name!r}", hint=f"choose one of {', '.join(ADAPTERS)}")
    t0 = time.monotonic()
    with reap_orphans():  # what the tests leave running does not outlive the run
        m = _pytest(cfg, verbose, in_process=in_process) if name == "pytest" else ADAPTERS[name](cfg, verbose)
    m.meta["collect_seconds"] = round(time.monotonic() - t0, 2)
    if not m.tests:
        raise CollectError("the test run finished but no test results were recorded",
                           hint="check that tests are found when you run the framework by hand; use --verbose")
    if not m.files:
        raise CollectError(
            "tests ran but no coverage was recorded for the measured source",
            hint="check `source` (what to measure); paths are relative to the project root",
        )
    return m
