"""Mutation experiment: does kiriwake localize injected single-line faults, and does
`next` (information gain) narrow candidates faster than running tests in order / at random?

usage: python bench/mutation.py PROJECT_DIR N_MUTANTS OUT_JSON [--src-glob 'src/**/*.py']

PROJECT_DIR must have a kiriwake config and a passing test suite. Its source files are
mutated in place, one at a time, and restored after each run: point it at a COPY of the
project (a killed run can leave one mutated line behind). Python (regex operators below,
unchanged so results stay comparable) and Rust / Go / JavaScript / TypeScript (operators
from kiriwake.mutate). A mutant that does not build gets status "invalid" and does not
count toward N_MUTANTS. See bench/README.md.
"""
from __future__ import annotations

import ast
import glob
import json
import math
import os
import random
import re
import subprocess
import sys
import time

from kiriwake.analysis import Analysis
from kiriwake.blocks import language_of
from kiriwake.config import load_config
from kiriwake.errors import BuildError, KiriwakeError
from kiriwake.infogain import Diagnosis
from kiriwake.model import Matrix
from kiriwake.mutate import TEXT_LANGUAGES, line_candidates
from kiriwake.service import collect_matrix

OPS = [
    (r" == ", " != "), (r" != ", " == "), (r" < ", " >= "), (r" > ", " <= "), (r" <= ", " > "),
    (r" >= ", " < "), (r" and ", " or "), (r" or ", " and "), (r"\bif not ", "if "),
    (r" \+ 1\b", " - 1"), (r" - 1\b", " + 1"), (r"\bTrue\b", "False"), (r"\bFalse\b", "True"),
    (r"\breturn (?!None\b)(\S.*)$", "return None"),
]
root, n_mut, out = os.path.abspath(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
src_glob = sys.argv[sys.argv.index("--src-glob") + 1] if "--src-glob" in sys.argv else "src/**/*.py"
cli = os.path.join(os.path.dirname(sys.executable), "kiriwake")
cfg = load_config(root)


def analysis(m: Matrix) -> Analysis:
    return Analysis(m, root=root, include=cfg.include, exclude=cfg.excludes, lang="en")


def collect(path: str) -> tuple[Matrix | None, float]:
    t = time.time()
    r = subprocess.run([cli, "collect", "--root", root, "-o", path], capture_output=True, text=True, timeout=300)
    dt = time.time() - t
    if not os.path.exists(path):
        return None, dt
    return Matrix.load(path), dt


def collect_built(path: str) -> tuple[Matrix | None, float, bool]:
    """Non-Python mutants: collect in process, to tell "did not build" (BuildError) apart."""
    t = time.time()
    try:
        _p, m = collect_matrix(cfg, out=path)
    except BuildError:
        return None, time.time() - t, True
    except KiriwakeError:
        return None, time.time() - t, False
    return m, time.time() - t, bool(m.meta.get("build_failed"))


def post_rank(post: dict, bid: str):
    if bid not in post:
        return None
    mine = post[bid]
    vals = [v for k, v in post.items() if not k.startswith("<")]
    higher = sum(1 for v in vals if v > mine * (1 + 1e-9))
    tied = sum(1 for v in vals if abs(v - mine) <= mine * 1e-9)
    return higher + (tied + 1) / 2


def sub(full: Matrix, ids: list[str]) -> Matrix:
    m = Matrix(full.root, full.adapter)
    m.merge(full, ids)
    return m


t0 = time.time()
base_path = os.path.join(root, ".kiriwake", "base.json")
base, base_dt = collect(base_path)
assert base is not None
A0 = analysis(base)
assert not A0.failing, f"baseline has failing tests: {A0.failing}"

# mutation sites: covered lines that sit in a block. Python: (file, line, index into OPS);
# other languages: (file, line, index into text_cands[(file, line)]).
sites = []
text_cands: dict[tuple[str, int], list[tuple[str, str]]] = {}
for f in sorted(glob.glob(os.path.join(root, src_glob), recursive=True)):
    rel = os.path.relpath(f, root)
    if rel not in base.files:
        continue
    lang = language_of(rel)
    if lang != "python" and lang not in TEXT_LANGUAGES:
        continue
    src = open(f, encoding="utf-8").read()
    lines = src.split("\n")
    ok_lines = []
    for i, text in enumerate(lines, 1):
        s = text.strip()
        if not s or s.startswith("#") or not base.tests_at(rel, i) or A0.block_at(rel, i) is None:
            continue
        if lang != "python":
            ok_lines.append(i)
            continue
        for k, (pat, rep) in enumerate(OPS):
            if re.search(pat, text):
                sites.append((rel, i, k))
    if lang != "python":
        for i, cands in sorted(line_candidates(lang, src, set(ok_lines)).items()):
            text_cands[(rel, i)] = cands
            sites.extend((rel, i, k) for k in range(len(cands)))
random.Random(0).shuffle(sites)

results = []
tried = 0
counted = 0  # results that count toward N (all but "invalid")
for rel, ln, k in sites:
    if counted >= n_mut:
        break
    path = os.path.join(root, rel)
    orig = open(path, encoding="utf-8").read()
    lines = orig.split("\n")
    is_py = (rel, ln) not in text_cands
    if is_py:
        pat, rep = OPS[k]
        lines[ln - 1] = re.sub(pat, rep, lines[ln - 1], count=1)
        mutated = "\n".join(lines)
        try:
            ast.parse(mutated)
        except SyntaxError:
            continue
        op = f"{pat} -> {rep}"
    else:  # already known to parse (tree-sitter) when the extra is installed
        lines[ln - 1], op = text_cands[(rel, ln)][k]
        mutated = "\n".join(lines)
    tried += 1
    invalid = False
    try:
        open(path, "w", encoding="utf-8").write(mutated)
        mpath = os.path.join(root, ".kiriwake", "mut.json")
        if os.path.exists(mpath):
            os.remove(mpath)
        if is_py:
            mm, dt = collect(mpath)
        else:
            mm, dt, invalid = collect_built(mpath)
    finally:
        open(path, "w", encoding="utf-8").write(orig)
    rec = {"site": f"{rel}:{ln}", "op": op, "line": lines[ln - 1].strip(), "collect_s": round(dt, 2)}
    if invalid:  # the mutant did not build: no test ran, so it says nothing either way
        rec["status"] = "invalid"
        results.append(rec)
        print(f"[invalid] {rec['site']} {op}", file=sys.stderr, flush=True)
        continue
    counted += 1
    if mm is None:
        rec["status"] = "collect_failed"
        results.append(rec)
        continue
    counts = mm.counts()
    rec["outcomes"] = counts
    A = analysis(mm)
    if not A.failing:
        rec["status"] = "survived" if counts.get("error", 0) == 0 else "errors_only"
        results.append(rec)
        continue
    rec["status"] = "killed"
    rk = A.rank(rel, ln)
    if rk is None:  # faulty line not covered in the mutant run (e.g. crash before it)
        rec["rank"] = None
        results.append(rec)
        continue
    g = A.group_of()
    fb = A.block_at(rel, ln)
    rec["rank"] = rk
    rec["blocks"] = len(A.blocks)
    rec["group_size"] = sum(1 for b in A.blocks if g[b.id] == g[fb.id])
    rec["failing"] = len(A.failing)
    d = Diagnosis(A)
    rec["full_eff_candidates"] = round(2 ** -sum(p * math.log2(p) for p in d.post.values() if p > 0), 2)
    rec["full_posterior_fault"] = round(d.post.get(fb.id, 0.0), 4)
    rec["full_post_rank"] = post_rank(d.post, fb.id)

    # `next` simulation: fail-fast run up to the first failure, then pick K more tests
    order = [t.id for t in mm.tests if t.outcome in ("passed", "failed")]
    first = next(i for i, t in enumerate(order) if t in A.failing)
    start = order[: first + 1]
    rest = [t for t in order[first + 1:] if t in set(base.test_ids())]

    def measure(ids: list[str]) -> dict:
        a = analysis(sub(mm, ids))
        r = a.rank(rel, ln)
        dd = Diagnosis(a, A0)
        h = -sum(p * math.log2(p) for p in dd.post.values() if p > 0)
        return {"expected_rank": r["expected"] if r else None, "eff": round(2 ** h, 2),
                "p_fault": round(dd.post.get(fb.id, 0.0), 4), "post_rank": post_rank(dd.post, fb.id)}

    K = 5
    sim = {}
    # information gain
    ids, curve = list(start), [measure(start)]
    for _ in range(K):
        a = analysis(sub(mm, ids))
        dd = Diagnosis(a, A0)
        cand = [(dd.score(cov)["gain"], t) for t, cov in dd.pool.items() if t in rest]
        if not cand:
            break
        best = max(cand, key=lambda x: (x[0], x[1]))[1]
        ids.append(best)
        curve.append(measure(ids))
    sim["infogain"] = curve
    ids, curve = list(start), [measure(start)]
    for t in rest[:K]:
        ids.append(t)
        curve.append(measure(ids))
    sim["in_order"] = curve
    rnd_curves = []
    for seed in range(10):
        rr = random.Random(seed).sample(rest, min(K, len(rest)))
        ids, curve = list(start), [measure(start)]
        for t in rr:
            ids.append(t)
            curve.append(measure(ids))
        rnd_curves.append(curve)
    sim["random"] = rnd_curves
    rec["next_sim"] = sim
    rec["start_tests"] = len(start)
    results.append(rec)
    print(f"[{counted}/{n_mut}] {rec['site']} {rec['status']} rank={rec.get('rank', {}) and rec['rank'].get('expected')}",
          file=sys.stderr, flush=True)

json.dump({"root": root, "baseline_collect_s": round(base_dt, 2), "baseline_metrics": A0.metrics(),
           "sites_total": len(sites), "mutants_tried": tried,
           "mutants_invalid": sum(1 for r in results if r["status"] == "invalid"), "results": results,
           "elapsed_s": round(time.time() - t0, 1)}, open(out, "w"), indent=1)
print("done", out, file=sys.stderr)
