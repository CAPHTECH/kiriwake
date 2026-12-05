"""`kiriwake probe`: find code that tests run but do not check.

A block can be run by tests and still be unchecked: change it and no test fails. Grouping
cannot see that (it only knows which tests ran the block), and fault localization cannot
help when nothing fails. For each chosen block, ``probe`` generates AST-verified mutations
(never mutating comments, docstrings, or string literals), runs only the tests that ran
that block (via a fast forked pytest worker with in-memory code patching, falling back to
disk mutation + pytest when needed), and reports any block whose change no test noticed.

Rust, Go, JavaScript and TypeScript (and Python under a non-pytest adapter) take the disk
path with the project's adapter: write the changed file, collect only the tests that run
the block (``cfg.only``), restore. A change that does not build (``BuildError``: cargo
cannot compile, `go test` reports ``[build failed]``, Jest cannot load the source) is
recorded as invalid, not as noticed, and the next change for the block is tried.

On the disk path a copy of the original file is kept under ``.kiriwake/probe-backup/``
and restored right after; an interrupted probe restores it the next time it starts.
"""

from __future__ import annotations

import ast
import copy
import json
import os
import shutil
import sys
import tempfile
from collections import defaultdict
from typing import Any

from .adapters._proc import python, run
from .analysis import Analysis
from .config import Config
from .errors import BuildError, CollectError
from .mutate import Mutant, mutant_for, mutants_for, mutants_for_source, supported

PROBE_SCHEMA = "kiriwake.probe/1"
# Changes whose going unnoticed is weak evidence of a test gap: in oritakuai, half of the dropped
# statements no test noticed changed nothing a test could see (a repeated close, a `return`
# before code that does the same).
WEAK_CHANGES = frozenset({"drop statement"})


def weak_change(desc: str) -> bool:
    return desc in WEAK_CHANGES

# Kept for backward compatibility / documentation of mutation families.
OPS: list[tuple[str, str]] = [
    (r" == ", " != "), (r" != ", " == "), (r" <= ", " > "), (r" >= ", " < "), (r" < ", " >= "),
    (r" > ", " <= "), (r" and ", " or "), (r" or ", " and "), (r"\bif not ", "if "),
    (r"\bTrue\b", "False"), (r"\bFalse\b", "True"), (r" \+ 1\b", " - 1"), (r" - 1\b", " + 1"),
    (r"\breturn (?!None\b)(\S.*)$", "return None"),
]


def _backup_dir(root: str) -> str:
    return os.path.join(root, ".kiriwake", "probe-backup")


def _est_timeout(cfg: Config, tests: list[str], dur_map: dict[str, float]) -> float:
    """Time allowed for running ``tests`` against a changed line: 10x their recorded time."""
    return min(cfg.timeout, max(5.0, sum(dur_map.get(t, 0.05) for t in tests) * 10.0 + 3.0))


def restore_backups(root: str) -> list[str]:
    """Put back files left changed by an interrupted probe. Returns their paths."""
    d = _backup_dir(root)
    restored: list[str] = []
    if not os.path.isdir(d):
        return restored
    for dirpath, _dirs, files in os.walk(d):
        for f in files:
            bak = os.path.join(dirpath, f)
            rel = os.path.relpath(bak, d)
            shutil.copy2(bak, os.path.join(root, rel))
            os.remove(bak)
            restored.append(rel)
    shutil.rmtree(d, ignore_errors=True)
    return restored


def _run_disk_fallback(
    cfg: Config,
    path: str,
    rel_file: str,
    lines: list[str],
    ln: int,
    new: str,
    tests: list[str],
    timeout: float,
    verbose: bool,
) -> tuple[str, int | None, str | None]:
    bak = os.path.join(_backup_dir(cfg.root), rel_file)
    os.makedirs(os.path.dirname(bak), exist_ok=True)
    shutil.copy2(path, bak)
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {
        "PYTHONPATH": os.pathsep.join(x for x in (here, os.environ.get("PYTHONPATH", "")) if x),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    cmd = [python(), "-m", "pytest", "-p", "no:cacheprovider", "-q", "-x", *cfg.test_args, *tests]
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join([*lines[: ln - 1], new, *lines[ln:]]))
        r = run(cmd, cfg.root, env, timeout, verbose)
    except CollectError as e:
        return "noticed", None, str(e).splitlines()[0]
    finally:
        shutil.copyfile(bak, path)
        os.remove(bak)
    if r.returncode == 0:
        return "unchecked", 0, None
    return "noticed", 1, None


def _run_disk_adapter(
    cfg: Config,
    path: str,
    rel_file: str,
    mutated_src: str,
    tests: list[str],
    test_timeout: float | None = None,
) -> tuple[str, int | None, str | None]:
    """Write the change, collect only ``tests`` with the project's adapter, restore.

    ``invalid`` when the changed code does not build (the adapter raises ``BuildError`` or
    marks the run ``build_failed``): no test ran, so nobody could notice. Any other
    collect error (a timeout, a crash before coverage was written) counts as noticed, as
    on the pytest path.
    """
    from .adapters import collect

    bak = os.path.join(_backup_dir(cfg.root), rel_file)
    os.makedirs(os.path.dirname(bak), exist_ok=True)
    shutil.copy2(path, bak)
    sub = copy.copy(cfg)
    sub.only = list(tests)
    sub.test_timeout = test_timeout
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(mutated_src)
        # Never verbose: the adapters read the runner's output to spot build failures.
        m = collect(sub, False)
    except BuildError as e:
        return "invalid", None, str(e).splitlines()[0]
    except CollectError as e:
        return "noticed", None, str(e).splitlines()[0]
    finally:
        shutil.copyfile(bak, path)
        os.remove(bak)
    if m.meta.get("build_failed"):
        return "invalid", None, "the changed code did not build"
    outcome = {t.id: t.outcome for t in m.tests}
    failed = sum(1 for t in tests if outcome.get(t) in ("failed", "error"))
    if failed:
        return "noticed", failed, None
    missing = [t for t in tests if t not in outcome]
    if missing:
        return "noticed", None, f"{len(missing)} test(s) did not report a result"
    return "unchecked", 0, None


def probe(
    cfg: Config,
    an: Analysis,
    block_ids: list[str],
    verbose: bool = False,
    max_per_block: int = 2,
    jobs: int = 0,
) -> dict[str, Any]:
    root = cfg.root
    restored = restore_backups(root)
    # Python blocks under pytest use the fast forked worker; everything else the adapter disk path.
    fast_python = cfg.adapter in (None, "pytest")

    # Pre-load and parse each Python source file once
    file_cache: dict[str, tuple[str, list[str], ast.AST | None]] = {}
    for bid in block_ids:
        b = an.by_id[bid]
        if not fast_python or not b.file.endswith(".py") or b.file in file_cache:
            continue
        path = os.path.join(root, b.file)
        with open(path, encoding="utf-8") as fh:
            orig = fh.read()
        try:
            tree: ast.AST | None = ast.parse(orig)
        except SyntaxError:
            tree = None
        file_cache[b.file] = (orig, orig.split("\n"), tree)

    dur_map = {t.id: (t.duration or 0.05) for t in an.matrix.tests}
    worker_jobs: list[dict[str, Any]] = []
    job_meta: dict[str, dict[str, Any]] = {}
    ordered_blocks: list[str] = []
    skipped_results: dict[str, dict[str, Any]] = {}
    disk_blocks: list[tuple[str, str, list[Mutant]]] = []  # (block, source, mutants) for the adapter path
    disk_sources: dict[str, str] = {}

    for bid in block_ids:
        b = an.by_id[bid]
        if not (fast_python and b.file.endswith(".py")):
            if not supported(b.file):
                skipped_results[bid] = {"block": bid, "status": "skipped", "reason": "unsupported language"}
                continue
            if b.file not in disk_sources:
                with open(os.path.join(root, b.file), encoding="utf-8") as fh:
                    disk_sources[b.file] = fh.read()
            dmuts = mutants_for_source(b.file, disk_sources[b.file], b.lines, limit=max(1, max_per_block))
            if not dmuts:
                skipped_results[bid] = {"block": bid, "status": "skipped", "reason": "no applicable change"}
                continue
            disk_blocks.append((bid, disk_sources[b.file], dmuts))
            continue
        _orig, lines, tree = file_cache[b.file]
        muts = mutants_for(lines, b.lines, _orig, tree=tree, limit=max(1, max_per_block))
        if not muts:
            skipped_results[bid] = {"block": bid, "status": "skipped", "reason": "no applicable change"}
            continue
        ordered_blocks.append(bid)
        tests = sorted(an.cover[bid], key=lambda t: (dur_map.get(t, 0.05), t))
        est_timeout = _est_timeout(cfg, tests, dur_map)
        abs_file = os.path.join(root, b.file)
        for idx, (ln, new, desc) in enumerate(muts):
            jid = f"{bid}#{idx}"
            mutated_src = "\n".join([*lines[: ln - 1], new, *lines[ln:]])
            worker_jobs.append({
                "id": jid, "abs_file": abs_file, "line": ln,
                "mutated_src": mutated_src, "tests": tests, "timeout": est_timeout,
            })
            job_meta[jid] = {
                "bid": bid, "b": b, "ln": ln, "new": new, "desc": desc,
                "before": lines[ln - 1].strip(), "tests": tests, "timeout": est_timeout,
            }

    raw_by_id: dict[str, dict[str, Any]] = {}
    if worker_jobs:
        workers = jobs or cfg.command.jobs or min(8, os.cpu_count() or 2)
        fd_req, req_path = tempfile.mkstemp(prefix="kiriwake-probe-req-", suffix=".json")
        fd_out, out_path = tempfile.mkstemp(prefix="kiriwake-probe-out-", suffix=".json")
        os.close(fd_req)
        os.close(fd_out)
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = {
        "PYTHONPATH": os.pathsep.join(x for x in (here, os.environ.get("PYTHONPATH", "")) if x),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
        try:
            with open(req_path, "w", encoding="utf-8") as fh:
                json.dump({"root": root, "test_args": cfg.test_args, "workers": workers, "jobs": worker_jobs}, fh)
            r = run([python(), "-m", "kiriwake._probe_worker", req_path, out_path],
                    root, env, cfg.timeout, verbose)
            if r.returncode == 0 and os.path.exists(out_path):
                with open(out_path, encoding="utf-8") as fh:
                    for item in json.load(fh):
                        raw_by_id[item["id"]] = item
        except CollectError:
            pass
        finally:
            for p in (req_path, out_path):
                if os.path.exists(p):
                    os.remove(p)

        # Fallback for any job the forked in-memory worker could not patch (module-level, non-POSIX, etc.)
        for jid, meta in job_meta.items():
            res = raw_by_id.get(jid)
            if res is None or res.get("status") == "fallback":
                b = meta["b"]
                _orig, lines, _tree = file_cache[b.file]
                st, failed, note = _run_disk_fallback(
                    cfg, os.path.join(root, b.file), b.file, lines,
                    meta["ln"], meta["new"], meta["tests"], meta["timeout"], verbose,
                )
                entry: dict[str, Any] = {"id": jid, "status": st, "failed": failed}
                if note:
                    entry["note"] = note
                raw_by_id[jid] = entry

    # Adapter disk path, one change at a time (they share the working tree). A change that
    # does not build is recorded and the block's next change is tried; an unnoticed change
    # settles the block, so its remaining changes are not run.
    for bid, src, dmuts in disk_blocks:
        b = an.by_id[bid]
        lines = src.split("\n")
        tests = sorted(an.cover[bid], key=lambda t: (dur_map.get(t, 0.05), t))
        est_timeout = _est_timeout(cfg, tests, dur_map)  # for the tests; the build is not counted
        for idx, (ln, new, desc) in enumerate(dmuts):
            jid = f"{bid}#{idx}"
            mutated_src = "\n".join([*lines[: ln - 1], new, *lines[ln:]])
            st, failed, note = _run_disk_adapter(cfg, os.path.join(root, b.file), b.file, mutated_src, tests,
                                             est_timeout)
            if verbose:
                print(f"[kiriwake] probe {bid} L{ln} {desc}: {st}", file=sys.stderr, flush=True)
            job_meta[jid] = {"bid": bid, "b": b, "ln": ln, "new": new, "desc": desc,
                             "before": lines[ln - 1].strip(), "tests": tests, "timeout": est_timeout}
            raw_by_id[jid] = {"id": jid, "status": st, "failed": failed, **({"note": note} if note else {})}
            if st == "unchecked":
                break

    shutil.rmtree(_backup_dir(root), ignore_errors=True)

    # Aggregate per block: if any mutation in the block is unchecked, report the block unchecked!
    per_block_jobs: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = defaultdict(list)
    for jid, meta in job_meta.items():
        per_block_jobs[meta["bid"]].append((meta, raw_by_id[jid]))

    results: list[dict[str, Any]] = []
    for bid in block_ids:
        if bid in skipped_results:
            results.append(skipped_results[bid])
            continue
        pairs = per_block_jobs[bid]
        valid = [(m, r) for m, r in pairs if r["status"] != "invalid"]
        chosen_meta, chosen_res = next(
            ((m, r) for m, r in valid if r["status"] == "unchecked"),
            valid[0] if valid else pairs[0],
        )
        b = chosen_meta["b"]
        rec: dict[str, Any] = {
            "block": bid, "func": b.func, "line": chosen_meta["ln"], "change": chosen_meta["desc"],
            "before": chosen_meta["before"], "after": chosen_meta["new"].strip(),
            "tests": len(chosen_meta["tests"]), "status": chosen_res["status"],
            "failed": chosen_res.get("failed"), "mutations_tried": len(pairs),
        }
        if rec["status"] == "unchecked" and weak_change(rec["change"]):
            rec["weak"] = True
        if chosen_res.get("note"):
            rec["note"] = chosen_res["note"]
        invalid = [(m, r) for m, r in pairs if r["status"] == "invalid"]
        if invalid:  # changes that did not build: not counted as noticed
            rec["invalid"] = [{"line": m["ln"], "change": m["desc"], "after": m["new"].strip(),
                               **({"note": r["note"]} if r.get("note") else {})} for m, r in invalid]
        results.append(rec)

    un = [r for r in results if r["status"] == "unchecked"]
    return {"schema": PROBE_SCHEMA,
            "probed": sum(1 for r in results if r["status"] not in ("skipped", "invalid")),
            "unchecked": len(un), "unchecked_weak": sum(1 for r in un if r.get("weak")),
            "invalid": sum(1 for r in results if r["status"] == "invalid"),
            "invalid_mutations": sum(len(r.get("invalid", ())) for r in results),
            "results": results, "restored_from_interrupted_run": restored}


def choose_blocks(an: Analysis, files: set[str] | None, top: int) -> list[str]:
    """Blocks to probe: in ``files`` if given.

    When ``top <= 0``, returns all eligible blocks (languages ``probe`` can change) (ordered fewest-tests first,
    largest group first). When ``top > 0``, round-robins across ambiguity groups so a
    small budget spreads across distinct untested groups instead of exhausting one group.
    """
    g = an.group_of()
    by_group: dict[frozenset[str], list[Any]] = defaultdict(list)
    for b in an.blocks:
        if supported(b.file) and (files is None or b.file in files):
            by_group[g[b.id]].append(b)
    if not by_group:
        return []
    ordered_groups = sorted(
        by_group.values(),
        key=lambda bs: (len(an.cover[bs[0].id]), -len(bs), bs[0].id),
    )
    for bs in ordered_groups:
        bs.sort(key=lambda b: b.id)
    if top <= 0:
        return [b.id for bs in ordered_groups for b in bs]
    out: list[str] = []
    idx = 0
    while len(out) < top:
        progressed = False
        for bs in ordered_groups:
            if idx < len(bs):
                out.append(bs[idx].id)
                progressed = True
                if len(out) >= top:
                    break
        if not progressed:
            break
        idx += 1
    return out


__all__ = ["PROBE_SCHEMA", "choose_blocks", "mutant_for", "mutants_for", "mutants_for_source", "probe",
           "restore_backups"]
