"""Persistent pytest worker for ``kiriwake probe``: boots pytest once, then forks
per-mutant workers that patch functions in memory (falling back to disk+subprocess
for module-level or closure-shape-changing edits).
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import signal
import sys
import time
import types
from typing import Any


def _preimport_targets(jobs: list[dict[str, Any]]) -> None:
    """Ensure lazily-imported target modules are loaded before fork so ``fn.__code__``
    patching works without falling back to disk subprocesses."""
    loaded = {
        os.path.realpath(str(m.__file__))
        for m in list(sys.modules.values())
        if m is not None and getattr(m, "__file__", None)
    }
    search = [os.path.realpath(p) for p in sys.path if p and os.path.isdir(p)]
    search.sort(key=len, reverse=True)
    for target in sorted({os.path.realpath(j["abs_file"]) for j in jobs}):
        if target in loaded or not target.endswith(".py"):
            continue
        for base in search:
            prefix = base.rstrip(os.sep) + os.sep
            if target.startswith(prefix):
                rel = target[len(prefix):-3]
                parts = rel.split(os.sep)
                if parts[-1] == "__init__":
                    parts = parts[:-1]
                if parts and all(p.isidentifier() for p in parts):
                    with contextlib.suppress(Exception):
                        importlib.import_module(".".join(parts))
                        loaded.add(target)
                break


def _index_codes(code: types.CodeType, out: dict[tuple[str, int], list[types.CodeType]]) -> None:
    out.setdefault((code.co_name, code.co_firstlineno), []).append(code)
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            _index_codes(const, out)


def _match_code(
    old: types.CodeType,
    by_key: dict[tuple[str, int], list[types.CodeType]],
) -> types.CodeType | None:
    cands = by_key.get((old.co_name, old.co_firstlineno))
    if not cands:
        return None
    for c in cands:
        if (
            c.co_freevars == old.co_freevars
            and c.co_cellvars == old.co_cellvars
            and c.co_argcount == old.co_argcount
            and c.co_kwonlyargcount == old.co_kwonlyargcount
            and c.co_posonlyargcount == old.co_posonlyargcount
        ):
            return c
    return None


def _patch_module(abs_file: str, mutated_src: str, line_no: int) -> bool:
    """Compile ``mutated_src`` and swap matching live function ``__code__`` objects.
    Returns True only if at least one function covering ``line_no`` was patched."""
    real_target = os.path.realpath(abs_file)
    mods = [
        m
        for m in list(sys.modules.values())
        if m is not None and getattr(m, "__file__", None) and os.path.realpath(str(m.__file__)) == real_target
    ]
    if not mods:
        return False
    try:
        top_code = compile(mutated_src, abs_file, "exec")
    except SyntaxError:
        return False
    by_key: dict[tuple[str, int], list[types.CodeType]] = {}
    _index_codes(top_code, by_key)

    patched_covering = False
    visited: set[int] = set()

    def try_patch_fn(fn: Any) -> None:
        nonlocal patched_covering
        if not isinstance(fn, types.FunctionType):
            return
        old = fn.__code__
        if old.co_filename and os.path.realpath(old.co_filename) != real_target:
            return
        new_c = _match_code(old, by_key)
        if new_c is None:
            return
        if new_c.co_code != old.co_code or new_c.co_consts != old.co_consts or new_c.co_names != old.co_names:
            fn.__code__ = new_c
            first = old.co_firstlineno
            last = max((ln for _, _, ln in old.co_lines() if ln is not None), default=first)
            if first <= line_no <= last:
                patched_covering = True

    def scan_obj(obj: Any, depth: int = 0) -> None:
        if depth > 4:
            return
        oid = id(obj)
        if oid in visited:
            return
        visited.add(oid)
        if isinstance(obj, types.FunctionType):
            try_patch_fn(obj)
        elif isinstance(obj, (staticmethod, classmethod)):
            try_patch_fn(obj.__func__)
        elif isinstance(obj, property):
            for acc in (obj.fget, obj.fset, obj.fdel):
                if acc is not None:
                    try_patch_fn(acc)
        elif isinstance(obj, type) and getattr(obj, "__module__", None) in {m.__name__ for m in mods}:
            for val in obj.__dict__.values():
                scan_obj(val, depth + 1)

    for mod in mods:
        for val in list(mod.__dict__.values()):
            scan_obj(val, 0)
    return patched_covering


class _ProbePlugin:
    def __init__(self, jobs: list[dict[str, Any]], max_workers: int) -> None:
        self.jobs = jobs
        self.max_workers = max(1, max_workers)
        self.results: list[dict[str, Any]] = []

    def pytest_runtestloop(self, session: Any) -> bool:
        _preimport_targets(self.jobs)
        by_id = {item.nodeid: item for item in session.items}
        if hasattr(os, "fork"):
            self.results = self._run_forked(session, by_id)
        else:
            self.results = [{"id": j["id"], "status": "fallback"} for j in self.jobs]
        return True

    def _run_one_child(self, job: dict[str, Any], session: Any, by_id: dict[str, Any]) -> dict[str, Any]:
        abs_file = job["abs_file"]
        line_no = int(job["line"])
        if not _patch_module(abs_file, job["mutated_src"], line_no):
            return {"id": job["id"], "status": "fallback"}
        items = [by_id[tid] for tid in job["tests"] if tid in by_id]
        if not items:
            return {"id": job["id"], "status": "fallback"}

        failed = 0
        # Attach a minimal fail-fast collector plugin for this child only
        reports: list[Any] = []

        class _FailWatcher:
            @staticmethod
            def pytest_runtest_logreport(report: Any) -> None:
                if report.failed:
                    reports.append(report)

        session.config.pluginmanager.register(_FailWatcher(), "kiriwake_probe_watcher")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            for idx, item in enumerate(items):
                nxt = items[idx + 1] if idx + 1 < len(items) else None
                item.ihook.pytest_runtest_protocol(item=item, nextitem=nxt)
                if reports:
                    failed += 1
                    break
        if failed:
            return {"id": job["id"], "status": "noticed", "failed": failed}
        return {"id": job["id"], "status": "unchecked", "failed": 0}

    def _run_forked(self, session: Any, by_id: dict[str, Any]) -> list[dict[str, Any]]:
        pending = list(self.jobs)
        out: list[dict[str, Any]] = []
        active: dict[int, tuple[dict[str, Any], int, float]] = {}  # pid -> (job, r_fd, deadline)

        def spawn(job: dict[str, Any]) -> None:
            r_fd, w_fd = os.pipe()
            pid = os.fork()
            if pid == 0:
                os.close(r_fd)
                try:
                    res = self._run_one_child(job, session, by_id)
                except BaseException as e:  # pragma: no cover
                    res = {"id": job["id"], "status": "noticed", "failed": None, "note": f"{e.__class__.__name__}: {e}"}
                payload = json.dumps(res, ensure_ascii=False).encode("utf-8")
                with os.fdopen(w_fd, "wb") as wf:
                    wf.write(payload)
                os._exit(0)
            os.close(w_fd)
            timeout = float(job.get("timeout", 8.0))
            active[pid] = (job, r_fd, time.monotonic() + timeout)

        while pending or active:
            while pending and len(active) < self.max_workers:
                spawn(pending.pop(0))
            if not active:
                break
            now = time.monotonic()
            for pid, (job, r_fd, deadline) in list(active.items()):
                if now >= deadline:
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(pid, signal.SIGKILL)
                    with contextlib.suppress(ChildProcessError):
                        os.waitpid(pid, 0)
                    os.close(r_fd)
                    del active[pid]
                    out.append({"id": job["id"], "status": "noticed", "failed": None, "note": "timeout"})
            if not active:
                continue
            finished = False
            for pid, (job, r_fd, _dl) in list(active.items()):
                wpid, status = os.waitpid(pid, os.WNOHANG)
                if wpid == 0:
                    continue
                finished = True
                del active[pid]
                try:
                    with os.fdopen(r_fd, "rb") as rf:
                        raw = rf.read().decode("utf-8", "replace")
                    if raw.strip():
                        out.append(json.loads(raw))
                    elif os.WIFSIGNALED(status):
                        out.append({"id": job["id"], "status": "noticed", "failed": None,
                                    "note": f"signal {os.WTERMSIG(status)}"})
                    else:
                        out.append({"id": job["id"], "status": "fallback"})
                except Exception:
                    out.append({"id": job["id"], "status": "fallback"})
            if not finished:
                time.sleep(0.003)
        return out


def main(argv: list[str] | None = None) -> int:
    sys.dont_write_bytecode = True
    import pytest

    args = argv if argv is not None else sys.argv[1:]
    req_path, out_path = args[0], args[1]
    with open(req_path, encoding="utf-8") as fh:
        req = json.load(fh)
    test_args = list(req.get("test_args") or [])
    jobs = list(req.get("jobs") or [])
    workers = int(req.get("workers") or 4)
    if req.get("root") and req["root"] not in sys.path:
        sys.path.insert(0, req["root"])
    plugin = _ProbePlugin(jobs, workers)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        pytest.main(["-p", "no:cacheprovider", "-q", *test_args], plugins=[plugin])
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(plugin.results, fh, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
