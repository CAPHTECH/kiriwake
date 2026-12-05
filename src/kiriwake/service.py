"""High-level operations shared by the CLI and the MCP server."""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from typing import Any

from .analysis import Analysis, compare
from .config import Config
from .errors import CollectError
from .model import Matrix
from .scope import changed_files


@dataclass
class Options:
    root: str | None = None
    lang: str | None = None


def analysis_from_matrix(cfg: Config, m: Matrix, lang: str | None = None) -> Analysis:
    root = cfg.root if os.path.isdir(cfg.root) and any(
        os.path.exists(os.path.join(cfg.root, f)) for f in m.files) else None
    return Analysis(m, root=root, include=cfg.include, exclude=cfg.excludes, lang=lang or cfg.lang)


def analysis_for(cfg: Config, matrix_path: str | None, lang: str | None = None) -> Analysis:
    return analysis_from_matrix(cfg, Matrix.load(matrix_path or cfg.matrix_path()), lang)


def source_digests(root: str, files: list[str]) -> dict[str, str]:
    """Content hash of each measured file, to notice later that the code changed."""
    out = {}
    for rel in files:
        try:
            with open(os.path.join(root, rel), "rb") as fh:
                out[rel] = hashlib.sha1(fh.read()).hexdigest()[:16]
        except OSError:
            continue
    return out


def collect_matrix(cfg: Config, out: str | None = None, verbose: bool = False,
                   merge: str | None = None, in_process: bool = False) -> tuple[str, Matrix]:
    """Run the tests and save the matrix. With ``merge``, the run (usually only some tests,
    via ``test_args``) is added to that matrix instead: results for the same test ids are
    replaced, the rest are kept. ``meta["stale_sources"]`` then lists measured files whose
    content changed since the merged matrix was taken: the kept tests' coverage may be out
    of date for them, so collect everything again."""
    from .adapters import collect

    m = collect(cfg, verbose, in_process=in_process)
    m.meta["sources"] = source_digests(m.root, sorted(m.files))
    if merge:
        base = Matrix.load(merge)
        old = base.meta.get("sources") or {}
        now = source_digests(base.root, sorted(set(base.files) | set(m.files)))
        stale = sorted(f for f, h in now.items() if f in old and old[f] != h)
        base.merge(m)
        base.meta["sources"] = {**old, **m.meta["sources"]}
        base.meta["stale_sources"] = stale
        base.meta["merged_tests"] = len(m.tests)
        m = base
    path = out or merge or cfg.matrix_path()
    m.save(path)
    return path, m


def next_plan(
    cfg: Config,
    matrix_path: str | None = None,
    baseline_path: str | None = None,
    q: float = 0.5,
    eps: float = 0.002,
    top: int = 5,
    run: int = 0,
    verbose: bool = False,
) -> dict[str, Any]:
    """`kiriwake next`: what to run or write next. With ``run`` > 0, run the best existing
    test (one at a time, re-planning after each), add it to the matrix and save it."""
    from .infogain import plan

    path = matrix_path or cfg.matrix_path()
    base = analysis_for(cfg, baseline_path, cfg.lang) if baseline_path else None
    an = analysis_for(cfg, path, cfg.lang)
    r = plan(an, base, q, eps, top)
    ran: list[str] = []
    for _ in range(max(0, run)):
        if not r["pool"] or r["state"].get("pool_exhausted"):
            break
        t = r["pool"][0]["test"]
        cfg.only = [t]
        from .adapters import collect

        extra = collect(cfg, verbose)
        cfg.only = None
        if not an.matrix.merge(extra, [t]):
            raise CollectError(f"the adapter did not report {t}", hint="is the test id still valid?")
        an.matrix.save(path)
        ran.append(t)
        an = analysis_for(cfg, path, cfg.lang)
        r = plan(an, base, q, eps, top)
    r["ran"] = ran
    r["matrix"] = path
    return r


def gate(cfg: Config, metrics: dict[str, Any], groups_in_changed: int | None) -> list[str]:
    """Return the list of violated limits (empty = pass)."""
    g = cfg.gate
    bad = []
    if g.max_ambiguous_groups is not None and metrics["ambiguous_groups"] > g.max_ambiguous_groups:
        bad.append(f"ambiguous groups {metrics['ambiguous_groups']} > {g.max_ambiguous_groups}")
    if g.max_largest_group is not None and metrics["largest_group"] > g.max_largest_group:
        bad.append(f"largest group {metrics['largest_group']} > {g.max_largest_group}")
    if (g.max_blocks_in_ambiguous_groups is not None
            and metrics["blocks_in_ambiguous_groups"] > g.max_blocks_in_ambiguous_groups):
        bad.append(f"blocks in ambiguous groups {metrics['blocks_in_ambiguous_groups']} > "
                   f"{g.max_blocks_in_ambiguous_groups}")
    if g.min_ddu is not None and metrics["DDU"] < g.min_ddu:
        bad.append(f"DDU {metrics['DDU']} < {g.min_ddu}")
    if (g.max_groups_in_changed_files is not None and groups_in_changed is not None
            and groups_in_changed > g.max_groups_in_changed_files):
        bad.append(f"ambiguous groups in changed files {groups_in_changed} > {g.max_groups_in_changed_files}")
    return bad


__all__ = [
    "Options",
    "analysis_for",
    "analysis_from_matrix",
    "changed_files",
    "collect_matrix",
    "compare",
    "gate",
    "next_plan",
]
