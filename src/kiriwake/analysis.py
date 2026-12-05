"""Language-independent analysis: ambiguity groups, diagnosability metrics, fault
localization and test-writing suggestions.

Input: a ``Matrix`` (which test ran which line) plus the source files, which are cut into
blocks by the builder for their language. Output: plain dicts with a stable shape, so the
CLI, the MCP server and CI reports all show the same data.
"""

from __future__ import annotations

import fnmatch
import math
import os
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from .blocks import Block, PathElem, builder_for, language_of
from .blocks.lines import line_runs
from .i18n import Messages
from .metamorphic import relations
from .model import Matrix

SUGGESTIONS_SCHEMA = "kiriwake.suggestions/1"


def _path_json(e: PathElem) -> dict[str, Any]:
    return {"kind": e.kind, "line": e.line, "text": e.text, "branch": e.branch}


def needs_to_avoid(z: Block, y: Block, x: Block) -> bool:
    """Would a test that avoids ``y`` (but runs ``x``) also have to avoid ``z``? A rough,
    static answer: ``z`` sits under the conditions that lead to ``y`` but not to ``x``, or
    in ``y``'s function when ``y`` is that function's entry."""
    if z.id == y.id:
        return True
    if not (z.exact and y.exact):
        return False
    if z.func == y.func:
        only_y = [e for e in y.path if e not in x.path]
        if not y.path and x.func != y.func:
            return True  # avoid calling y's function at all
        return bool(only_y) and all(e in z.path for e in only_y)
    return False


LARGE_GROUP = 10


_ESCAPE_RE = None


def _has_escape_text(lines: list[str], block: Block) -> bool:
    for ln in block.lines:
        if 0 < ln <= len(lines):
            s = lines[ln - 1].strip()
            if s.startswith(("return", "raise", "break", "continue", "throw")) or "panic(" in s:
                return True
    return False


def _partition_gain(parts: list[set[str]], covers: frozenset[str], n: int) -> float:
    gain = 0.0
    for p in parts:
        m = len(p)
        if m <= 1:
            continue
        k = len(p & covers)
        if 0 < k < m:
            q = k / m
            gain += (m / n) * (-(q * math.log2(q) + (1.0 - q) * math.log2(1.0 - q)))
    return gain


class Analysis:
    """Blocks + per-block test sets for one matrix."""

    def __init__(
        self,
        matrix: Matrix,
        root: str | None = None,
        include: Iterable[str] = (),
        exclude: Iterable[str] = (),
        lang: str | None = None,
    ) -> None:
        self.matrix = matrix
        self.msg = Messages(lang)
        self.root = self._resolve_root(matrix, root)
        self.tests = matrix.test_ids(("passed", "failed"))
        self.failing = {t for t in self.tests if matrix.outcome(t) == "failed"}
        self.warnings: list[str] = []
        self.blocks: list[Block] = []
        self.unreached: list[Block] = []  # blocks of measured files that no test ran
        self.cover: dict[str, frozenset[str]] = {}
        self.src: dict[str, list[str]] = {}
        self.languages: dict[str, str] = {}
        inc, exc = list(include), list(exclude)
        tested = set(self.tests)
        for rel in sorted(matrix.files):
            if inc and not any(fnmatch.fnmatch(rel, p) for p in inc):
                continue
            if any(fnmatch.fnmatch(rel, p) for p in exc):
                continue
            self._add_file(rel, tested)
        self.by_id = {b.id: b for b in self.blocks}
        self.project_names = self._project_names()
        self.changed: set[str] = set()  # files changed in the work under test (--changed-since)
        self.trace_hits, self.trace_depth = self._trace_hits()
        # Per file: how many failing tests ran any of its lines, blocks or not (a test module
        # in the same file counts). The last tie-break: when a failure kills the process the
        # failing test's coverage of the code may be lost, and this is all that is left.
        self.fail_files = self._fail_files()

    def _fail_files(self) -> dict[str, int]:
        idx = {i for i, t in enumerate(self.matrix.tests) if t.id in self.failing}
        out: dict[str, int] = {}
        for rel, fc in self.matrix.files.items():
            ran: set[int] = set()
            for ix in fc.lines.values():
                ran |= idx & set(ix)
            if ran:
                out[rel] = len(ran)
        return out

    def _trace_hits(self) -> tuple[dict[str, int], dict[str, int]]:
        """Per block: how many failing tests' tracebacks pass through it, and depth weight."""
        where: dict[str, set[int]] = defaultdict(set)
        for t in self.matrix.tests:
            if t.id in self.failing and t.trace:
                for loc in t.trace:
                    f, _, ln = loc.rpartition(":")
                    if ln.isdigit():
                        where[f].add(int(ln))
        hits: dict[str, int] = {}
        depth: dict[str, int] = {}
        if not where:
            return hits, depth
        at: dict[tuple[str, int], Block] = {(b.file, ln): b for b in self.blocks for ln in b.lines}
        for t in self.matrix.tests:
            if t.id not in self.failing or not t.trace:
                continue
            credited: set[str] = set()
            w: dict[str, int] = {}
            frames = [x.rpartition(":") for x in t.trace]
            n_frames = len(frames)
            for idx, (f, _, ln) in enumerate(frames):
                b = at.get((f, int(ln))) if ln.isdigit() else None
                if b is None:
                    continue
                credited.add(b.id)
                fw = 3 if idx == n_frames - 1 else 2
                if fw > w.get(b.id, 0):
                    w[b.id] = fw
                # an exception raised in a branch is often caused by the condition that led
                # there: credit the blocks holding the conditions on its path too
                for e in b.path:
                    hb = at.get((b.file, e.line))
                    if hb is not None:
                        credited.add(hb.id)
                        if w.get(hb.id, 0) < 1:
                            w[hb.id] = 1
            for bid in credited:
                hits[bid] = hits.get(bid, 0) + 1
                depth[bid] = depth.get(bid, 0) + w.get(bid, 1)
        return hits, depth

    def barinel_loglik(self, eps: float = 1e-4) -> dict[str, float]:
        """Beta-Binomial marginal log-likelihood per block (uniform Beta(1, 1) failure rate
        when covered, small noise ``eps`` when missed). Equivalent to Ochiai for a single
        failing test, and avoids ranking ``ef < tf`` blocks above ``ef == tf`` blocks."""
        tf = len(self.failing)
        tp = len(self.tests) - tf
        le = math.log(eps)
        l1e = math.log(1.0 - eps)
        out: dict[str, float] = {}
        for b in self.blocks:
            ts = self.cover[b.id]
            ef = len(ts & self.failing)
            if tf == 0 or ef == 0:
                out[b.id] = -1e18
                continue
            ep = len(ts) - ef
            nf = tf - ef
            np_ = tp - ep
            lbeta = math.lgamma(ef + 1.0) + math.lgamma(ep + 1.0) - math.lgamma(ef + ep + 2.0)
            out[b.id] = lbeta + nf * le + np_ * l1e
        return out

    def suspicion(self) -> dict[str, tuple[float, int, int, int, int]]:
        """Ranking key per block: Beta-Binomial marginal log-likelihood, then failing
        traceback hit count, traceback depth weight, ``--changed-since`` flag, and how many
        failing tests ran any line of the block's file."""
        ll = self.barinel_loglik()
        return {
            b.id: (
                round(ll[b.id], 9),
                self.trace_hits.get(b.id, 0),
                self.trace_depth.get(b.id, 0),
                int(b.file in self.changed),
                self.fail_files.get(b.file, 0),
            )
            for b in self.blocks
        }

    @staticmethod
    def _resolve_root(matrix: Matrix, root: str | None) -> str:
        if root:
            return os.path.abspath(root)
        if os.path.isdir(matrix.root) and any(os.path.exists(os.path.join(matrix.root, f)) for f in matrix.files):
            return matrix.root
        return os.getcwd()

    def _add_file(self, rel: str, tested: set[str]) -> None:
        fc = self.matrix.files[rel]
        line_tests: dict[int, frozenset[str]] = {}
        for ln, idxs in fc.lines.items():
            hit = frozenset(self.matrix.tests[i].id for i in idxs) & tested
            if hit:
                line_tests[ln] = hit
        if not line_tests:
            return
        path = os.path.join(self.root, rel)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                src = fh.read()
        except OSError:
            self.warnings.append(f"source not found, skipped: {rel} (looked in {self.root}; use --root)")
            return
        self.src[rel] = src.splitlines()
        build = builder_for(rel)
        blocks: list[Block] | None = None
        if build is not None:
            try:
                blocks = build(rel, src)
                self.languages[rel] = language_of(rel) or "?"
            except (SyntaxError, ValueError, RecursionError) as e:
                self.warnings.append(f"could not parse {rel} ({e.__class__.__name__}); using line runs")
        elif language_of(rel):
            self.warnings.append(
                f"no parser for {language_of(rel)} installed; {rel} uses line runs "
                "(install with: pip install 'kiriwake[treesitter]')"
            )
        if blocks is None:
            blocks = line_runs(rel, line_tests, fc.executable)
            self.languages[rel] = "lines"
        seen: set[str] = {b.id for b in self.blocks}
        for b in blocks:
            if b.id in seen:  # builders should not produce this; keep ids unique regardless
                continue
            seen.add(b.id)
            ts: set[str] = set()
            for ln in b.lines:
                ts.update(line_tests.get(ln, ()))
            if ts:
                self.blocks.append(b)
                self.cover[b.id] = frozenset(ts)
            elif b.exact:
                self.unreached.append(b)

    # ---- groups -------------------------------------------------------
    def groups(self) -> list[tuple[frozenset[str], list[Block]]]:
        g: dict[frozenset[str], list[Block]] = defaultdict(list)
        for b in self.blocks:
            g[self.cover[b.id]].append(b)
        return sorted(g.items(), key=lambda kv: (-len(kv[1]), len(kv[0]), kv[1][0].id))

    def group_of(self) -> dict[str, frozenset[str]]:
        return {b.id: ts for ts, bs in self.groups() for b in bs}

    # ---- metrics ------------------------------------------------------
    def metrics(self) -> dict[str, Any]:
        n, m = len(self.tests), len(self.blocks)
        base: dict[str, Any] = {"tests": n, "failing": len(self.failing), "blocks": m,
                                "files": len(self.src), "unreached_blocks": len(self.unreached)}
        if n == 0 or m == 0:
            return {**base, "groups": 0, "ambiguous_groups": 0, "blocks_in_ambiguous_groups": 0,
                    "largest_group": 0, "mean_group_size_per_block": 0.0, "density": 0.0,
                    "diversity": 0.0, "uniqueness": 0.0, "DDU": 0.0}
        groups = self.groups()
        ones = sum(len(ts) for ts in self.cover.values())
        rho = ones / (n * m)
        density = 1 - abs(1 - 2 * rho)
        rows: dict[frozenset[str], int] = defaultdict(int)
        per_test: dict[str, set[str]] = defaultdict(set)
        for bid, ts in self.cover.items():
            for t in ts:
                per_test[t].add(bid)
        for t in self.tests:
            rows[frozenset(per_test.get(t, ()))] += 1
        diversity = 1.0 if n < 2 else 1 - sum(c * (c - 1) for c in rows.values()) / (n * (n - 1))
        uniqueness = len(groups) / m
        multi = [bs for _, bs in groups if len(bs) > 1]
        return {
            **base,
            "groups": len(groups),
            "ambiguous_groups": len(multi),
            "blocks_in_ambiguous_groups": sum(len(bs) for bs in multi),
            "largest_group": max(len(bs) for _, bs in groups),
            "mean_group_size_per_block": round(sum(len(bs) ** 2 for _, bs in groups) / m, 3),
            "density": round(density, 3),
            "diversity": round(diversity, 3),
            "uniqueness": round(uniqueness, 3),
            "DDU": round(density * diversity * uniqueness, 3),
        }

    # ---- fault localization -------------------------------------------
    def ochiai(self) -> dict[str, float]:
        tf = len(self.failing)
        scores: dict[str, float] = {}
        for b in self.blocks:
            ts = self.cover[b.id]
            ef = len(ts & self.failing)
            ep = len(ts) - ef
            scores[b.id] = 0.0 if tf == 0 or ef == 0 else ef / math.sqrt(tf * (ef + ep))
        return scores

    def block_at(self, rel: str, line: int) -> Block | None:
        for b in self.blocks:
            if b.file == rel and line in b.lines:
                return b
        return None

    def rank(self, rel: str, line: int) -> dict[str, Any] | None:
        """Where the block holding ``rel:line`` lands in the Ochiai ranking (ties broken
        at random, so ``expected`` is the mean position)."""
        b = self.block_at(rel, line)
        if b is None:
            return None
        s = self.suspicion()
        mine = s[b.id]
        higher = sum(1 for v in s.values() if v > mine)
        tied = sum(1 for v in s.values() if v == mine)
        return {"block": b.id, "score": round(mine[0], 3), "best": higher + 1, "worst": higher + tied,
                "expected": higher + (tied + 1) / 2, "exam": (higher + (tied + 1) / 2) / len(self.blocks),
                "tied_with": tied - 1}

    def localize(self, top: int = 10) -> dict[str, Any]:
        sc = self.ochiai()
        key = self.suspicion()
        g = self.group_of()
        size = {ts: sum(1 for x in self.blocks if self.cover[x.id] == ts) for ts in set(g.values())}
        pool = [b for b in self.blocks if sc[b.id] > 0]
        # No failing test ran a measured block (its process died before writing coverage,
        # say): fall back to the blocks of the files the failing tests did run.
        fallback = not pool and bool(self.failing)
        if fallback:
            pool = [b for b in self.blocks if self.fail_files.get(b.file, 0) > 0]
        ranked = sorted(pool, key=lambda b: (tuple(-x for x in key[b.id]), b.id))[:top]
        return {
            "failing_tests": sorted(self.failing),
            "by_file_only": fallback,
            "ranking": [
                {"block": b.id, "file": b.file, "lines": b.span(), "func": b.func, "score": round(sc[b.id], 3),
                 "in_traceback": self.trace_hits.get(b.id, 0), "changed": b.file in self.changed,
                 "same_group": size[g[b.id]], "exact": b.exact, "code": self.snippet(b)}
                for b in ranked
            ],
        }

    # ---- suggestions --------------------------------------------------
    def callers(self) -> dict[str, list[tuple[Block, int, str]]]:
        idx: dict[str, list[tuple[Block, int, str]]] = defaultdict(list)
        for b in self.blocks:
            for name, ln, qual in b.calls:
                idx[name].append((b, ln, qual))
        return idx

    def _project_names(self) -> set[str]:
        names: set[str] = set()
        for rel in self.matrix.files:
            for part in rel.replace("\\", "/").split("/"):
                names.add(os.path.splitext(part)[0])
        return names

    def call_sites(self, callers: dict[str, list[tuple[Block, int, str]]], callee: Block) -> list[tuple[Block, int]]:
        """Blocks that may call ``callee``'s function. Calls are matched by name, then
        dropped when they cannot be this function: a call into an imported library
        (``json.load`` for a project ``load``), a call from outside the function a nested
        function is defined in, or a call site no test ran together with ``callee``."""
        parts = callee.func.split(".")
        fname = parts[-1]
        if fname == "__init__" and len(parts) >= 2:  # constructed by calling the class
            fname = parts[-2]
        mine = self.cover.get(callee.id, frozenset())
        out = []
        for blk, ln, qual in callers.get(fname, []):
            if qual.startswith("module:") and qual[7:].split(".")[0] not in self.project_names:
                continue
            if callee.local_to and not (blk.func == callee.local_to or blk.func.startswith(callee.local_to + ".")):
                continue
            if mine and not (self.cover.get(blk.id, frozenset()) & mine):
                continue
            out.append((blk, ln))
        return out

    def snippet(self, b: Block, maxlines: int = 4) -> str:
        src = self.src.get(b.file, [])
        out = []
        lines = sorted(set(b.lines))
        for ln in lines[:maxlines]:
            if 0 < ln <= len(src):
                out.append(f"{ln:>5}| {src[ln - 1].rstrip()}")
        if len(lines) > maxlines:
            out.append("  ...")
        return "\n".join(out)

    def _cond_text(self, e: PathElem) -> str:
        if e.kind in ("if", "elif", "ternary") and e.branch in ("true", "false"):
            flipped = PathElem(e.kind, e.line, e.text, "false" if e.branch == "true" else "true")
            return self.msg.negation(flipped)
        return e.describe()

    def _escape_conds_between(self, a: Block, b: Block) -> list[PathElem]:
        """Branch conditions of intermediate blocks between ``a`` and ``b`` that exit early."""
        lo, hi = min(a.first, b.first), max(a.first, b.first)
        src = self.src.get(a.file, [])
        a_set = set(a.path)
        out: list[PathElem] = []
        for k in self.blocks:
            if k.file != a.file or k.func != a.func or k.id in (a.id, b.id):
                continue
            if not (lo <= k.first <= hi):
                continue
            if not (_has_escape_text(src, k) or any(e.kind == "except" for e in k.path)):
                continue
            for e in k.path:
                if e not in a_set and e not in out:
                    out.append(e)
        return out

    def _func_entries(self) -> dict[str, Block]:
        entries: dict[str, Block] = {}
        for b in self.blocks:
            if b.func == "<module>":
                continue
            prev = entries.get(b.func)
            if prev is None or (not b.path and prev.path) or b.first < prev.first:
                entries[b.func] = b
        return entries

    def _ancestors(
        self, callers: dict[str, list[tuple[Block, int, str]]], target: Block, max_depth: int = 3
    ) -> list[tuple[str, Block, int, str]]:
        """BFS callers up to ``max_depth`` hops from ``target``:
        returns ``[(caller_func, call_site_block, call_line, direct_callee_name), ...]``."""
        entries = self._func_entries()
        out: list[tuple[str, Block, int, str]] = []
        seen_funcs = {target.func}
        frontier: list[Block] = [target]
        for _ in range(max_depth):
            nxt: list[Block] = []
            for cur in frontier:
                cname = cur.func.split(".")[-1]
                for blk, ln in self.call_sites(callers, cur):
                    if blk.func == cur.func or blk.func == "<module>":
                        continue
                    out.append((blk.func, blk, ln, cname))
                    if blk.func not in seen_funcs and blk.func in entries:
                        seen_funcs.add(blk.func)
                        nxt.append(entries[blk.func])
            if not nxt:
                break
            frontier = nxt
        return out

    def _is_concrete_hint(self, txt: str) -> bool:
        return (
            "being called" not in txt
            and "always calls" not in txt
            and "never reaches" not in txt
            and "early return" not in txt
            and "not checked statically" not in txt
            and "呼ぶ。" not in txt
            and "呼ぶ." not in txt
            and "呼ばれない形で" not in txt
            and "達しない入力" not in txt
            and "早期 return/raise/break" not in txt
            and "静的に確かめていない" not in txt
        )

    def split_hint(self, a: Block, b: Block, callers: dict[str, list[tuple[Block, int, str]]]) -> list[str]:
        """Ways to run ``a`` without ``b``."""
        m = self.msg
        if not (a.exact and b.exact):
            return [m("hint.inexact", a=a.id, b=b.id)]
        hints: list[str] = []
        if a.func == b.func:
            only_b = [e for e in b.path if e not in a.path]
            for e in only_b:
                hints.append(m("hint.same_func", func=a.func, neg=m.negation(e), a=a.id, b=b.id))
            if not only_b and not [e for e in a.path if e not in b.path]:
                esc = self._escape_conds_between(a, b)
                if esc:
                    for e in esc:
                        hints.append(m("hint.early_exit_cond", func=a.func, cond=self._cond_text(e), a=a.id, b=b.id))
                else:
                    hints.append(m("hint.early_exit", a=a.id, b=b.id))
            return hints
        fname = b.func.split(".")[-1]
        sites = [(blk, ln) for blk, ln in self.call_sites(callers, b) if blk.func == a.func]
        if sites:
            for blk, ln in sites:
                conds = [e for e in blk.path if e not in a.path]
                if conds:
                    for e in conds:
                        hints.append(m("hint.caller_cond", func=a.func, neg=m.negation(e), line=ln, callee=fname))
                elif blk.id == a.id:
                    if b.path:
                        for e in b.path:
                            hints.append(m("hint.caller_callee_cond", func=a.func, line=ln, callee=fname,
                                           bfunc=b.func, neg=m.negation(e)))
                    else:
                        hints.append(m("hint.always_calls", func=a.func, line=ln, callee=fname, b=b.id, bfunc=b.func))
                else:
                    esc = self._escape_conds_between(a, blk)
                    if esc:
                        for e in esc:
                            hints.append(m("hint.early_exit_cond", func=a.func, cond=self._cond_text(e),
                                           a=a.id, b=b.id))
                    else:
                        hints.append(m("hint.not_reach_call", func=a.func, line=ln, callee=fname))
        else:
            # 1) 2-3 hop call path from a.func -> ... -> b.func
            anc_b = self._ancestors(callers, b, max_depth=3)
            chain_conds = [(fn, blk, ln, cn, e) for fn, blk, ln, cn in anc_b if fn == a.func
                           for e in blk.path if e not in a.path]
            if not chain_conds:
                # intermediate hop conditional site on a path reachable from a.func
                b_callers = {fn for fn, _blk, _ln, _cn in anc_b}
                entries = self._func_entries()
                via_a = {fn for fn in b_callers if fn in entries and any(
                    afn == a.func for afn, *_ in self._ancestors(callers, entries[fn], max_depth=2)
                )} | ({a.func} if a.func in b_callers else set())
                chain_conds = [(fn, blk, ln, cn, e) for fn, blk, ln, cn in anc_b if fn in via_a and blk.path
                               for e in blk.path]
            if chain_conds:
                seen_h: set[tuple[str, int, str]] = set()
                for fn, _blk, ln, cn, e in chain_conds:
                    key = (fn, ln, e.describe())
                    if key not in seen_h:
                        seen_h.add(key)
                        hints.append(m("hint.caller_cond", func=fn, neg=m.negation(e), line=ln, callee=cn))
            else:
                # 2) common caller reaching both a.func and b.func under different branches
                anc_a = self._ancestors(callers, a, max_depth=2)
                by_caller_a: dict[str, list[Block]] = defaultdict(list)
                for fn, blk, _ln, _cn in anc_a:
                    by_caller_a[fn].append(blk)
                sib_added = False
                for fn, sb, _ln, _cn in anc_b:
                    for sa in by_caller_a.get(fn, ()):
                        diff = [e for e in sb.path if e not in sa.path]
                        for e in diff:
                            hints.append(m("hint.sibling_cond", caller=fn, neg=m.negation(e),
                                           a_func=a.func, b_func=b.func))
                            sib_added = True
                        if sib_added:
                            break
                    if sib_added:
                        break
                if not sib_added:
                    hints.append(m("hint.direct", func=a.func, bfunc=b.func))
        for e in b.path:
            h = m("hint.or_callee", bfunc=b.func, neg=m.negation(e))
            if not (sites and any(blk.id == a.id for blk, _ in sites)):
                hints.append(h)
        return hints

    def cuts(self, bs: list[Block], callers: dict[str, list[tuple[Block, int, str]]],
             top: int = 3) -> list[dict[str, Any]]:
        """The tests to write that split a group most evenly and orthogonally: one that runs
        ``x`` but avoids ``y`` also avoids every block under ``y``'s extra conditions (and
        intra-group callees whose only callers in the group are avoided). Concrete hints
        are preferred, and top cuts are picked greedily for orthogonal partition coverage."""
        n = len(bs)
        bs_ids = {b.id for b in bs}
        by_func: dict[str, list[Block]] = defaultdict(list)
        for b in bs:
            by_func[b.func].append(b)
        intra_callers: dict[str, set[str]] = defaultdict(set)
        for b in bs:
            if not b.path and b.exact and b.func != "<module>":
                for blk, _ in self.call_sites(callers, b):
                    if blk.id in bs_ids and blk.func != b.func:
                        intra_callers[b.func].add(blk.id)

        found: dict[frozenset[str], tuple[int, Block, Block]] = {}
        for x in bs:
            for y in bs:
                if x.id == y.id:
                    continue
                avoided = {z.id for z in bs if z.id != x.id and needs_to_avoid(z, y, x)}
                # Propagate along intra-group call graph when all group callers of a function are avoided
                changed = True
                while changed:
                    changed = False
                    for fn, cids in intra_callers.items():
                        if fn != x.func and cids and cids <= avoided:
                            for z in by_func[fn]:
                                if z.id != x.id and z.id not in avoided:
                                    avoided.add(z.id)
                                    changed = True
                covers = frozenset(bs_ids - avoided)
                if y.id in covers or len(covers) == n:
                    continue
                small = min(len(covers), n - len(covers))
                if covers not in found or small > found[covers][0]:
                    found[covers] = (small, x, y)

        if not found:
            return []
        scored: list[tuple[frozenset[str], int, Block, Block, list[str], bool]] = []
        for cov, (small, x, y) in found.items():
            hs = self.split_hint(x, y, callers)
            concrete = any(self._is_concrete_hint(t) for t in hs)
            scored.append((cov, small, x, y, hs, concrete))

        parts: list[set[str]] = [set(bs_ids)]
        picked: list[dict[str, Any]] = []
        remaining = list(scored)
        for _ in range(top):
            if not remaining:
                break
            best_idx = max(
                range(len(remaining)),
                key=lambda i: (
                    round(_partition_gain(parts, remaining[i][0], n), 9),
                    1 if remaining[i][5] else 0,
                    remaining[i][1],
                ),
            )
            if not remaining[best_idx][5]:
                max_g = _partition_gain(parts, remaining[best_idx][0], n)
                conc_cands = [
                    i for i, item in enumerate(remaining)
                    if item[5] and _partition_gain(parts, item[0], n) >= max_g * 0.80
                ]
                if conc_cands:
                    best_idx = max(
                        conc_cands,
                        key=lambda i: (_partition_gain(parts, remaining[i][0], n), remaining[i][1]),
                    )
            cov, _small, x, y, hs, _conc = remaining.pop(best_idx)
            if _partition_gain(parts, cov, n) <= 0 and picked:
                break
            picked.append({"runs": x.id, "skips": y.id, "splits": [len(cov), n - len(cov)], "hints": hs})
            new_parts: list[set[str]] = []
            for p in parts:
                a_p, b_p = p & cov, p - cov
                if a_p:
                    new_parts.append(a_p)
                if b_p:
                    new_parts.append(b_p)
            parts = new_parts
        return picked

    def entry_functions(self, bs: list[Block], callers: dict[str, list[tuple[Block, int, str]]]) -> list[str]:
        """Functions whose entry is in the group but which no block of the group calls:
        the places to test directly when a few broad tests run the whole group."""
        ids = {b.id for b in bs}
        out = []
        for b in bs:
            if b.path or b.func in out or b.func == "<module>":
                continue
            if not any(blk.id in ids and blk.func != b.func for blk, _ in self.call_sites(callers, b)):
                out.append(b.func)
        return out

    def _block_json(self, b: Block, callers: dict[str, list[tuple[Block, int, str]]]) -> dict[str, Any]:
        call_sites = []
        if not b.path and b.exact:
            call_sites = [
                {"at": f"{blk.file}:{ln}", "func": blk.func, "path": [e.describe() for e in blk.path]}
                for blk, ln in self.call_sites(callers, b) if blk.func != b.func
            ][:5]
        return {
            "block": b.id, "file": b.file, "lines": b.span(), "func": b.func, "exact": b.exact,
            "path": [_path_json(e) for e in b.path],
            "path_text": [e.describe() for e in b.path] or [self.msg("entry")],
            "called_from": call_sites,
            "code": self.snippet(b),
        }

    def suggest(
        self,
        top: int = 5,
        min_size: int = 2,
        files: Iterable[str] | None = None,
        failing_only: bool = False,
    ) -> dict[str, Any]:
        """Groups worth splitting, most valuable first, with hints for each adjacent pair.

        ``files``: only groups with a block in one of these files (e.g. a PR's changed
        files). ``failing_only``: only groups run by a failing test, ordered by suspicion
        (the "before fixing a bug" use).
        """
        callers = self.callers()
        want = set(files) if files is not None else None
        groups = self.groups()
        if failing_only:
            sc = self.ochiai()
            groups = [(ts, bs) for ts, bs in groups if ts & self.failing]
            groups.sort(key=lambda kv: (-max(sc[b.id] for b in kv[1]), -len(kv[1])))
        out: list[dict[str, Any]] = []
        for ts, bs in groups:
            if len(bs) < min_size:
                continue
            if want is not None and not any(b.file in want for b in bs):
                continue
            bs = sorted(bs, key=lambda b: (b.file, b.first))
            hints = []
            for i in range(len(bs) - 1):
                a, c = bs[i], bs[i + 1]
                hints.append({"pair": [a.id, c.id], "a_without_b": self.split_hint(a, c, callers),
                              "b_without_a": self.split_hint(c, a, callers)})
            notes = []
            if len(ts) == 1 and len(bs) >= 3:
                notes.append(self.msg("md.single_test"))
            entries: list[str] = []
            if len(bs) >= LARGE_GROUP and len(ts) <= 5:
                entries = self.entry_functions(bs, callers)
                if entries:
                    notes.append(self.msg("md.entries", ntests=len(ts), funcs=", ".join(f"{f}()" for f in entries[:8])))
            out.append({
                "rank": len(out) + 1, "size": len(bs), "exact": all(b.exact for b in bs),
                "tests": sorted(ts), "blocks": [self._block_json(b, callers) for b in bs],
                "hints": hints, "notes": notes, "relations": relations(bs, self.src, self.msg),
                "cuts": self.cuts(bs, callers) if len(bs) >= 3 else [], "entry_functions": entries,
            })
            if len(out) >= top:
                break
        return {"schema": SUGGESTIONS_SCHEMA, "metrics": self.metrics(), "groups": out,
                "warnings": list(self.warnings), "filtered_to_files": sorted(want) if want is not None else None}


def compare(before: Analysis, after: Analysis) -> dict[str, Any]:
    """Which ambiguity groups of ``before`` are split in ``after`` (blocks matched by id,
    so both matrices should be taken on the same source code)."""
    ga = after.group_of()
    res = []
    for _ts, bs in before.groups():
        if len(bs) < 2:
            continue
        after_groups = {ga.get(b.id) for b in bs}
        res.append({"blocks": [b.id for b in bs], "split": len(after_groups) > 1, "pieces": len(after_groups)})
    gb = before.group_of()
    new = []
    for _ts, bs in after.groups():
        if len(bs) < 2:
            continue
        origins = {gb.get(b.id) for b in bs}
        if len(origins) > 1 or None in origins:
            new.append([b.id for b in bs])
    return {"before": before.metrics(), "after": after.metrics(), "groups": res,
            "split": sum(r["split"] for r in res), "of": len(res), "new_groups": new}
