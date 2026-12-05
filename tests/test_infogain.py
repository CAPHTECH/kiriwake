"""Information gain (`kiriwake next`) and metamorphic relations."""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from kiriwake.analysis import Analysis
from kiriwake.infogain import ELSEWHERE, Diagnosis, entropy, plan
from kiriwake.model import Matrix

SRC = textwrap.dedent('''\
    def total(items, coupon, express):
        s = 0
        for it in items:
            if it.food:
                s += it.price * 0.9
            else:
                s += it.price
        if coupon == "HALF":
            s = s / 2
        if s > 1000:
            s = 1000
        if express:
            s += 500
        return s
''')
PLAIN = [2, 3, 4, 7, 8, 10, 12, 14]


def _project(tmp_path: Path) -> tuple[Analysis, Analysis]:
    (tmp_path / "shop.py").write_text(SRC)
    cur = Matrix(str(tmp_path), adapter="test")
    cur.add_test("t_plain", "passed", {"shop.py": PLAIN})
    cur.add_test("t_all", "failed", {"shop.py": list(range(2, 15))})
    base = Matrix(str(tmp_path), adapter="test")
    base.merge(cur)
    base.add_test("t_express", "passed", {"shop.py": [*PLAIN, 13]})
    base.add_test("t_same", "passed", {"shop.py": PLAIN})
    return Analysis(cur), Analysis(base)


def test_posterior_and_entropy(tmp_path: Path) -> None:
    cur, _ = _project(tmp_path)
    d = Diagnosis(cur)
    assert abs(sum(d.post.values()) - 1) < 1e-9
    suspects = sorted(b for b, p in d.post.items() if p > 0.1)
    assert suspects == ["shop.py:11", "shop.py:13", "shop.py:5", "shop.py:9"]
    assert entropy({"a": 0.5, "b": 0.5}) == pytest.approx(1.0)
    st = d.state()
    # blocks that a passing test ran keep some mass (q=0.5), so more than the 4 tied blocks
    assert st["top_tied"] == 4 and 4 < st["effective_candidates"] < 8


def test_pool_prefers_the_test_that_splits(tmp_path: Path) -> None:
    cur, base = _project(tmp_path)
    r = plan(cur, base)
    tests = [p["test"] for p in r["pool"]]
    assert tests[0] == "t_express"
    p = r["pool"][0]
    if "t_same" in tests:  # repeats a passing run's coverage: it can only clear those blocks further
        assert r["pool"][tests.index("t_same")]["gain"] < p["gain"]
    assert p["gain"] > 0.05 and p["eff_if_fail"] < r["state"]["effective_candidates"] / 1.5


def test_tests_to_write_and_relations(tmp_path: Path) -> None:
    cur, _ = _project(tmp_path)
    r = plan(cur)
    assert r["write"], "the 4-block group should get split proposals"
    w = r["write"][0]
    assert w["skips"] not in w["covers"] and w["runs"] in w["covers"]
    assert w["gain"] >= max(x["gain"] for x in r["write"])
    kinds = {rel["kind"] for g in cur.suggest()["groups"] for rel in g["relations"]}
    assert {"cap", "swap", "flag"} <= kinds | {rel["kind"] for x in r["write"] for rel in x["relations"]}


def test_no_failure_means_nothing_to_do(calc_matrix: Matrix) -> None:
    calc_matrix.add_test("t_member", "passed")
    assert plan(Analysis(calc_matrix))["state"] == {"failing": 0}


def test_relations_cover_loops(tmp_path: Path) -> None:
    from kiriwake.i18n import Messages
    from kiriwake.metamorphic import relations

    cur, _ = _project(tmp_path)
    rels = relations(cur.blocks, cur.src, Messages("en"), limit=20)
    kinds = {r["kind"] for r in rels}
    assert {"permute", "irrelevant", "boundary", "cap", "swap", "flag", "scale"} & kinds >= {"permute", "cap", "swap"}
    irr = next(r for r in rels if r["kind"] == "irrelevant")
    assert "it.food" in irr["transform"] and irr["separates"] == ["shop.py:5"]


def test_merge_replaces_results(calc_matrix: Matrix) -> None:
    other = Matrix(calc_matrix.root, adapter="test")
    other.add_test("t_member", "passed", {"calc.py": [2, 3]})
    other.add_test("t_new", "failed", {"calc.py": [10]})
    added = calc_matrix.merge(other, ["t_member"])
    assert added == ["t_member"]
    assert calc_matrix.outcome("t_member") == "passed" and calc_matrix.outcome("t_new") is None
    assert calc_matrix.tests_at("calc.py", 4) == set()       # the old run's coverage is gone


def test_diagnosis_updates_posterior_predictive_q(tmp_path: Path) -> None:
    cur, _ = _project(tmp_path)
    d = Diagnosis(cur)
    assert "shop.py:13" in d.q_pred and abs(d.q_pred["shop.py:13"] - (1 + 1) / (1 + 0 + 2)) < 1e-9
    assert abs(d.q_pred["shop.py:7"] - (1 + 1) / (1 + 1 + 2)) < 1e-9


def test_a_failing_test_that_ran_no_block_keeps_the_posterior_on_its_files(tmp_path: Path) -> None:
    # as in `localize`: the failing test's coverage of the code was lost (its process died);
    # what it left is a line of a.py outside any block. Blocks of b.py are not suspects.
    (tmp_path / "a.py").write_text("def f(x):\n    if x:\n        return 1\n    return 2\n")
    (tmp_path / "b.py").write_text("def g(y):\n    if y:\n        return 3\n    return 4\n")
    m = Matrix(str(tmp_path))
    m.add_test("t_ok", "passed", {"a.py": [2, 3, 4], "b.py": [2, 3, 4]})
    m.add_test("t_crash", "failed", {"a.py": [1]})
    d = Diagnosis(Analysis(m))
    assert {b for b, p in d.post.items() if p > 0 and b != ELSEWHERE} == {"a.py:2", "a.py:3", "a.py:4"}
