"""pytest plugin: per-test line coverage and outcome, written as a kiriwake matrix.

Loaded by ``kiriwake collect`` with ``-p kiriwake.adapters.pytest_plugin``. Inert unless
``KIRIWAKE_OUT`` is set. ``KIRIWAKE_SOURCE`` / ``KIRIWAKE_OMIT``: comma-separated lists
passed to coverage.py's ``source`` and ``omit``; ``KIRIWAKE_ROOT``: project root.

On Python 3.12+, uses ``sys.monitoring`` (with ``DISABLE`` per executed line) unless
``KIRIWAKE_COV_BACKEND=coverage`` or another tool already holds ``COVERAGE_ID``, falling
back to ``coverage.py`` otherwise.
"""

from __future__ import annotations

import contextlib
import fnmatch
import os
import sys
import time
from typing import Any

import pytest

_cov: Any = None
_out: str | None = None
_last_matrix: Any = None
_outcomes: dict[str, str] = {}
_durations: dict[str, float] = {}
_t0: dict[str, float] = {}
_traces: dict[str, list[tuple[str, int]]] = {}


class _SysMonCollector:
    """Lightweight per-test line coverage via PEP 669 ``sys.monitoring``."""

    def __init__(self, root: str, sources: list[str], omits: list[str]) -> None:
        self.root = os.path.realpath(root)
        self.sources = [os.path.realpath(s) for s in sources]
        self.omits = omits
        self._wanted_cache: dict[str, bool] = {}
        self._per_test: dict[str, dict[str, set[int]]] = {}
        self._cur: dict[str, set[int]] | None = None
        mon: Any = getattr(sys, "monitoring", None)
        assert mon is not None
        self._mon: Any = mon
        self._tid = mon.COVERAGE_ID

    def is_wanted(self, filename: str) -> bool:
        hit = self._wanted_cache.get(filename)
        if hit is not None:
            return hit
        if not filename or filename.startswith("<"):
            self._wanted_cache[filename] = False
            return False
        real = os.path.realpath(filename)
        if self.sources:
            ok = any(
                real == s or (os.path.isdir(s) and real.startswith(s.rstrip(os.sep) + os.sep))
                for s in self.sources
            )
            if not ok:
                self._wanted_cache[filename] = False
                return False
        if self.omits:
            abs_p = os.path.abspath(filename)
            rel = os.path.relpath(real, self.root).replace(os.sep, "/")
            for pat in self.omits:
                if fnmatch.fnmatch(abs_p, pat) or fnmatch.fnmatch(real, pat) or fnmatch.fnmatch(rel, pat):
                    self._wanted_cache[filename] = False
                    return False
        self._wanted_cache[filename] = True
        return True

    def _on_py_start(self, code: Any, _offset: int) -> Any:
        if self.is_wanted(code.co_filename):
            self._mon.set_local_events(self._tid, code, self._mon.events.LINE)
        return self._mon.DISABLE

    def _on_line(self, code: Any, lineno: int) -> Any:
        cur = self._cur
        if cur is not None:
            fn = code.co_filename
            s = cur.get(fn)
            if s is None:
                cur[fn] = {lineno}
            else:
                s.add(lineno)
        return self._mon.DISABLE

    def start(self) -> None:
        mon = self._mon
        mon.use_tool_id(self._tid, "kiriwake")
        mon.register_callback(self._tid, mon.events.PY_START, self._on_py_start)
        mon.register_callback(self._tid, mon.events.LINE, self._on_line)
        mon.set_events(self._tid, mon.events.PY_START)

    def switch_context(self, nodeid: str) -> None:
        if nodeid:
            d = self._per_test.get(nodeid)
            if d is None:
                d = {}
                self._per_test[nodeid] = d
            self._cur = d
            self._mon.restart_events()
        else:
            self._cur = None

    def stop(self) -> None:
        mon = self._mon
        try:
            mon.set_events(self._tid, 0)
            mon.register_callback(self._tid, mon.events.PY_START, None)
            mon.register_callback(self._tid, mon.events.LINE, None)
        finally:
            with contextlib.suppress(Exception):
                mon.free_tool_id(self._tid)

    def populate(self, m: Any, outcomes: dict[str, str], durations: dict[str, float],
                 traces: dict[str, list[tuple[str, int]]]) -> None:
        rel_cache: dict[str, str] = {}
        for nid, oc in outcomes.items():
            covered: dict[str, set[int]] = {}
            for fn, lines in self._per_test.get(nid, {}).items():
                if not lines:
                    continue
                rel = rel_cache.get(fn)
                if rel is None:
                    rel = m.relpath(fn)
                    rel_cache[fn] = rel
                covered.setdefault(rel, set()).update(lines)
            trace = [
                f"{rel_cache.setdefault(f, m.relpath(f))}:{ln}"
                for f, ln in traces.get(nid, ())
                if self.is_wanted(f)
            ]
            m.add_test(nid, oc, covered, duration=durations.get(nid), trace=trace or None)


def _start_collector(root: str, src: list[str], omit: list[str]) -> Any:
    mon: Any = getattr(sys, "monitoring", None)
    if (
        sys.version_info >= (3, 12)
        and os.environ.get("KIRIWAKE_COV_BACKEND") != "coverage"
        and mon is not None
        and mon.get_tool(mon.COVERAGE_ID) is None
    ):
        try:
            col = _SysMonCollector(root, src, omit)
            col.start()
            return col
        except ValueError:
            pass
    import coverage

    cov = coverage.Coverage(data_file=None, source=src or None, omit=omit or None, branch=False,
                            config_file=False)
    cov.start()
    return cov


def pytest_configure(config: Any) -> None:
    global _cov, _out, _last_matrix
    _out = os.environ.get("KIRIWAKE_OUT")
    if not _out or _cov is not None:
        return
    _last_matrix = None
    _outcomes.clear()
    _durations.clear()
    _t0.clear()
    _traces.clear()
    src = [s for s in os.environ.get("KIRIWAKE_SOURCE", "").split(",") if s]
    omit = [s for s in os.environ.get("KIRIWAKE_OMIT", "").split(",") if s]
    root = os.environ.get("KIRIWAKE_ROOT") or os.getcwd()
    _cov = _start_collector(root, src, omit)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: Any, nextitem: Any) -> Any:
    if _cov is None:
        yield
        return
    _cov.switch_context(item.nodeid)
    _t0[item.nodeid] = time.monotonic()
    yield
    _durations[item.nodeid] = time.monotonic() - _t0.pop(item.nodeid, time.monotonic())
    _cov.switch_context("")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: Any, call: Any) -> Any:
    yield
    if _cov is None or call.when != "call" or call.excinfo is None:
        return
    with contextlib.suppress(Exception):  # the frames the failure passed through: (file, 1-based line)
        _traces[item.nodeid] = [(str(e.path), e.lineno + 1) for e in call.excinfo.traceback]


def pytest_runtest_logreport(report: Any) -> None:
    if _cov is None:
        return
    nid = report.nodeid
    if report.when == "setup":
        if report.failed:
            _outcomes[nid] = "error"
        elif report.skipped:
            _outcomes[nid] = "skipped"
    elif report.when == "call":
        if hasattr(report, "wasxfail"):
            _outcomes[nid] = "skipped"
        elif report.passed:
            _outcomes.setdefault(nid, "passed")
        elif report.skipped:
            _outcomes[nid] = "skipped"
        else:
            _outcomes[nid] = "failed"
    elif report.when == "teardown" and report.failed and _outcomes.get(nid) == "passed":
        _outcomes[nid] = "error"


def pytest_unconfigure(config: Any) -> None:
    global _cov, _last_matrix
    if _cov is None or not _out:
        return
    from kiriwake.model import Matrix

    _cov.stop()
    root = os.environ.get("KIRIWAKE_ROOT") or os.getcwd()
    m = Matrix(root, adapter="pytest")
    if isinstance(_cov, _SysMonCollector):
        _cov.populate(m, _outcomes, _durations, _traces)
    else:
        data = _cov.get_data()
        rel_cache: dict[str, str] = {}
        covered: dict[str, dict[str, list[int]]] = {nid: {} for nid in _outcomes}
        for f in data.measured_files():
            rel = m.relpath(f)
            rel_cache[f] = rel
            for ln, ctxs in data.contexts_by_lineno(f).items():
                for c in ctxs:
                    if c and c in covered:
                        covered[c].setdefault(rel, []).append(ln)
            # Executable lines only feed the line-run fallback for files with no block builder;
            # Python files always have one (the stdlib ast), and re-analysing them is costly.
            if not f.endswith(".py"):
                try:
                    _, statements, _, _, _ = _cov.analysis2(f)
                    m.add_executable(rel, statements)
                except Exception:
                    pass
        measured = {os.path.abspath(f) for f in data.measured_files()}
        for nid, oc in _outcomes.items():
            trace = [
                f"{rel_cache.setdefault(f, m.relpath(f))}:{ln}"
                for f, ln in _traces.get(nid, ())
                if os.path.abspath(f) in measured
            ]
            m.add_test(nid, oc, covered[nid], duration=_durations.get(nid), trace=trace or None)
    if _out == "__memory__":
        _last_matrix = m
    else:
        m.save(_out)
    _outcomes.clear()
    _durations.clear()
    _t0.clear()
    _traces.clear()
    _cov = None
