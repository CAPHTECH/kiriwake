"""Choose the next test by expected information gain, after a test has failed.

Model: exactly one block is faulty. The hypotheses are the blocks a failing test ran
(the suspects, a uniform prior) plus one aggregate hypothesis, "elsewhere", for a fault no
failing test ran (flakiness, or a fault outside the measured blocks), with the prior of one
block. A test that runs the faulty block fails with probability ``q``; a test that doesn't
fails with probability ``eps``. Lumping the unrun blocks into one hypothesis keeps hundreds
of them, each at ``eps``, from outweighing the few suspects and pulling the choice of the
next test away from them. The posterior over blocks after the
tests run so far says how uncertain we still are (its entropy, in bits; ``2**H`` is the
effective number of candidate blocks). A test's information gain is the expected drop in
that entropy from seeing whether it passes.

Two kinds of next test are scored:

* existing tests that have not run in this matrix but whose coverage is known from a
  baseline matrix (for example a nightly full run): ``pool``;
* tests not yet written that would run one block of a suspect group but not another:
  ``write``, each with a split hint and metamorphic relations for when the expected value
  is unknown.

Suspects are still ranked by Ochiai: in the study behind this module, choosing tests by
information gain and ranking by Ochiai narrowed candidates fastest (3 chosen tests took
the candidates from 6.1 to 3.8 blocks on average, against 5.5 for random choices).
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from .analysis import Analysis, needs_to_avoid
from .blocks import Block
from .metamorphic import relations

NEXT_SCHEMA = "kiriwake.next/1"
Q = 0.5
EPS = 0.002
ELSEWHERE = "<elsewhere>"
MIN_GAIN = 0.05  # bits


def _h2(p: float) -> float:
    return 0.0 if p <= 0 or p >= 1 else -(p * math.log2(p) + (1 - p) * math.log2(1 - p))


def entropy(dist: dict[str, float]) -> float:
    return -sum(p * math.log2(p) for p in dist.values() if p > 0)


class Diagnosis:
    """Posterior over blocks for the current matrix, plus the pool of unrun tests."""

    def __init__(self, current: Analysis, baseline: Analysis | None = None, q: float = Q, eps: float = EPS) -> None:
        if not (0 < eps < q < 1):
            raise ValueError("need 0 < eps < q < 1")
        self.a = current
        self.q, self.eps = q, eps
        self.blocks: dict[str, Block] = dict(current.by_id)
        self.cov: dict[str, set[str]] = defaultdict(set)  # test -> blocks it ran
        for bid, ts in current.cover.items():
            for t in ts:
                self.cov[t].add(bid)
        self.pool: dict[str, set[str]] = {}
        if baseline is not None:
            ran = set(current.tests)
            for bid, ts in baseline.cover.items():
                self.blocks.setdefault(bid, baseline.by_id[bid])
                for t in ts:
                    if t not in ran:
                        self.pool.setdefault(t, set()).add(bid)
        ran_by_failing = set().union(*(self.cov.get(t, set()) for t in current.failing)) if current.failing else set()
        self.suspects = [b for b in self.blocks if b in ran_by_failing]
        if not self.suspects and current.failing:
            # as in `localize`: the failing tests ran no block (their coverage was lost with their
            # process), so suspect the blocks of the files they ran lines of
            self.suspects = [b for b in self.blocks if current.fail_files.get(self.blocks[b].file, 0) > 0]
        self.suspects = self.suspects or list(self.blocks)
        self.q_pred: dict[str, float] = {}
        self.post = self._posterior()

    def _posterior(self) -> dict[str, float]:
        alpha = 2.0 * self.q
        beta = 2.0 * (1.0 - self.q)
        lbeta0 = math.lgamma(alpha) + math.lgamma(beta) - math.lgamma(alpha + beta)
        eps_miss = min(self.eps, 1e-4)
        le, l1e = math.log(eps_miss), math.log(1.0 - eps_miss)
        lp: dict[str, float] = {}
        failing = self.a.failing
        n_f = len(failing)
        n_p = len(self.a.tests) - n_f
        for bid in self.suspects:
            ef = 0
            ep = 0
            for t in self.a.tests:
                if bid in self.cov.get(t, ()):
                    if t in failing:
                        ef += 1
                    else:
                        ep += 1
            nf = n_f - ef
            np_ = n_p - ep
            lbeta = math.lgamma(ef + alpha) + math.lgamma(ep + beta) - math.lgamma(ef + ep + alpha + beta) - lbeta0
            # Mild tie-breaker/prior for failing tracebacks (does not override missing failing tests)
            trace_bonus = 0.25 * math.log1p(self.a.trace_hits.get(bid, 0))
            lp[bid] = lbeta + nf * le + np_ * l1e + trace_bonus
            self.q_pred[bid] = (ef + alpha) / (ef + ep + alpha + beta)
        if len(self.suspects) < len(self.blocks):
            lp[ELSEWHERE] = n_f * le + n_p * l1e
            self.q_pred[ELSEWHERE] = eps_miss
        mx = max(lp.values(), default=0.0)
        z = sum(math.exp(v - mx) for v in lp.values()) or 1.0
        return {b: math.exp(v - mx) / z for b, v in lp.items()}

    def score(self, covers: set[str]) -> dict[str, float]:
        """Information gain of a test that runs ``covers``, and what is left after each outcome."""
        pf = 0.0
        cond = 0.0
        post_f: dict[str, float] = {}
        post_p: dict[str, float] = {}
        eps = min(self.eps, 1e-4)
        for b, p in self.post.items():
            lik = self.q_pred.get(b, self.q) if b != ELSEWHERE and b in covers else eps
            pf += p * lik
            cond += p * _h2(lik)
            post_f[b] = p * lik
            post_p[b] = p * (1 - lik)

        def norm(d: dict[str, float]) -> dict[str, float]:
            z = sum(d.values()) or 1.0
            return {k: v / z for k, v in d.items()}

        return {"gain": _h2(pf) - cond, "p_fail": pf,
                "eff_if_fail": 2 ** entropy(norm(post_f)), "eff_if_pass": 2 ** entropy(norm(post_p))}

    def state(self) -> dict[str, Any]:
        h = entropy(self.post)
        sc = self.a.ochiai()
        top = max(sc.values(), default=0.0)
        tied = sum(1 for v in sc.values() if top > 0 and abs(v - top) <= 1e-12)
        return {"failing": len(self.a.failing), "entropy_bits": round(h, 3), "effective_candidates": round(2 ** h, 2),
                "top_tied": tied}


def _r(x: float, n: int = 3) -> float:
    return round(x, n)


def plan(current: Analysis, baseline: Analysis | None = None, q: float = Q, eps: float = EPS,
         top: int = 5) -> dict[str, Any]:
    """What to run or write next. JSON-ready; see docs/agents.md for the fields."""
    a = current
    out: dict[str, Any] = {"schema": NEXT_SCHEMA, "q": q, "eps": eps, "pool": [], "write": [], "candidates": [],
                           "warnings": list(a.warnings)}
    if not a.failing:
        out["state"] = {"failing": 0}
        return out
    d = Diagnosis(a, baseline, q, eps)
    out["state"] = d.state()
    sc = a.ochiai()
    g = a.group_of()
    callers = a.callers()
    # candidates by posterior: in the mutation benchmark (bench/), once a test or two more
    # had run it put the faulty block higher than Ochiai did
    susp = a.suspicion()
    ranked = sorted(a.blocks, key=lambda b: (-d.post.get(b.id, 0.0), *(-x for x in susp[b.id]), b.id))
    for b in ranked[:top]:
        if sc[b.id] <= 0 or d.post.get(b.id, 0.0) <= 0:
            break
        out["candidates"].append({"block": b.id, "func": b.func, "lines": b.span(), "ochiai": _r(sc[b.id]),
                                  "posterior": _r(d.post.get(b.id, 0.0)),
                                  "same_group": sum(1 for x in a.blocks if g[x.id] == g[b.id]),
                                  "code": a.snippet(b, 2)})
    for t, covers in d.pool.items():
        s = d.score(covers)
        if s["gain"] > 1e-6:
            out["pool"].append({"test": t, "gain": _r(s["gain"]), "p_fail": _r(s["p_fail"]),
                                "eff_if_fail": _r(s["eff_if_fail"], 2), "eff_if_pass": _r(s["eff_if_pass"], 2)})
    out["pool"].sort(key=lambda x: (-x["gain"], x["test"]))
    out["pool"] = out["pool"][:top]
    best = out["pool"][0]["gain"] if out["pool"] else 0.0
    out["state"]["best_pool_gain"] = _r(best)
    # below this, running more existing tests hardly narrows anything: write a test instead
    out["state"]["pool_exhausted"] = best < MIN_GAIN
    # tests to write: split the suspect groups (those run by a failing test), weighted by posterior mass
    groups = [(ts, bs) for ts, bs in a.groups() if ts & a.failing and len(bs) >= 2]
    groups.sort(key=lambda kv: -sum(d.post.get(b.id, 0.0) for b in kv[1]))
    writes: list[dict[str, Any]] = []
    for _ts, bs in groups[:3]:
        bs = sorted(bs, key=lambda b: (b.file, b.first))
        for i in range(len(bs)):
            for j in range(len(bs)):
                if i == j:
                    continue
                x, y = bs[i], bs[j]
                covers = {z.id for z in bs if z.id == x.id or not needs_to_avoid(z, y, x)}
                if y.id in covers or covers == {z.id for z in bs}:
                    continue
                s = d.score(covers)
                writes.append({"runs": x.id, "skips": y.id, "group_size": len(bs), "gain": _r(s["gain"]),
                               "eff_if_fail": _r(s["eff_if_fail"], 2), "eff_if_pass": _r(s["eff_if_pass"], 2),
                               "covers": sorted(covers), "hints": a.split_hint(x, y, callers),
                               "relations": _pair_relations(bs, x, y, a)})
    writes.sort(key=lambda w: (-w["gain"], w["runs"], w["skips"]))
    seen: set[frozenset[str]] = set()
    for w in writes:  # one test per distinct coverage
        key = frozenset(w["covers"])
        if key in seen:
            continue
        seen.add(key)
        out["write"].append(w)
        if len(out["write"]) >= top:
            break
    return out


def _pair_relations(bs: list[Block], x: Block, y: Block, a: Analysis) -> list[dict[str, Any]]:
    """Relations that tell ``x`` from ``y``: the follow-up run treats exactly one of them differently."""
    rels = relations(bs, a.src, a.msg, limit=8, focus=[x, y])
    keep = [r for r in rels if (x.id in r["separates"]) != (y.id in r["separates"])]
    return (keep or rels)[:2]


__all__ = ["ELSEWHERE", "NEXT_SCHEMA", "Diagnosis", "entropy", "plan"]
