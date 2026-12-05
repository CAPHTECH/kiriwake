from __future__ import annotations

import textwrap
from pathlib import Path

from kiriwake.analysis import Analysis, compare
from kiriwake.model import Matrix


def test_groups_and_metrics(calc_matrix: Matrix) -> None:
    a = Analysis(calc_matrix)
    big = [bs for _ts, bs in a.groups() if len(bs) >= 2]
    assert big == [] or all(len({b.file for b in bs}) >= 1 for bs in big)
    m = a.metrics()
    assert m["tests"] == 3 and m["failing"] == 1
    assert 0 < m["DDU"] <= 1
    assert m["blocks"] == len(a.blocks)


def test_skipped_tests_are_ignored(calc_matrix: Matrix) -> None:
    assert "t_skip" not in Analysis(calc_matrix).tests


def test_ochiai_ranks_the_member_branch_first(calc_matrix: Matrix) -> None:
    a = Analysis(calc_matrix)
    top = a.localize(top=3)["ranking"][0]
    assert top["block"] == "calc.py:4"
    r = a.rank("calc.py", 5)
    assert r is not None and r["best"] == 1


def test_suggest_and_split_hint(calc_project: Path) -> None:
    m = Matrix(str(calc_project))
    # t1 runs both functions; nothing tells price() from label()
    m.add_test("t1", "passed", {"calc.py": [2, 3, 6, 10, 12]})
    a = Analysis(m, lang="en")
    s = a.suggest(top=3)
    assert s["schema"] == "kiriwake.suggestions/1"
    g = s["groups"][0]
    assert g["size"] >= 2 and g["tests"] == ["t1"]
    hint_text = " ".join(h for hp in g["hints"] for h in hp["a_without_b"] + hp["b_without_a"])
    assert hint_text  # some concrete advice is given
    only_other = a.suggest(files=["other.py"])
    assert only_other["groups"] == []


def test_compare_detects_a_split(calc_project: Path) -> None:
    before = Matrix(str(calc_project))
    before.add_test("t1", "passed", {"calc.py": [2, 3, 6, 10, 12]})
    after = Matrix(str(calc_project))
    after.add_test("t1", "passed", {"calc.py": [2, 3, 6, 10, 12]})
    after.add_test("t2", "passed", {"calc.py": [10, 12]})
    c = compare(Analysis(before), Analysis(after))
    assert c["split"] >= 1 and c["new_groups"] == []


def test_missing_source_file_warns(tmp_path: Path) -> None:
    m = Matrix(str(tmp_path))
    m.add_test("t", "passed", {"gone.py": [1, 2]})
    a = Analysis(m)
    assert a.warnings
    assert a.metrics()["blocks"] >= 0


def test_unknown_language_uses_line_runs(tmp_path: Path) -> None:
    (tmp_path / "x.rb").write_text("a = 1\nb = 2\nif a\n  c\nend\n")
    m = Matrix(str(tmp_path))
    m.add_test("t1", "passed", {"x.rb": [1, 2, 3, 4]})
    m.add_test("t2", "passed", {"x.rb": [1, 2, 3]})
    a = Analysis(m)
    assert a.blocks and not any(b.exact for b in a.blocks)


def test_call_sites_skip_library_calls_and_other_scopes(tmp_path) -> None:
    """A project function named like a library function (``load``) is not "called" by
    ``json.load``; a nested function is only called from its enclosing function; a call
    site no test ran together with the callee is dropped."""
    import textwrap

    from kiriwake.analysis import Analysis
    from kiriwake.model import Matrix

    (tmp_path / "app.py").write_text(textwrap.dedent('''\
        import json
        from pickle import loads


        def outer(x):
            def load(v):
                return v + 1
            return load(x)


        def read(fh):
            return json.load(fh)


        def read2(b):
            return loads(b)


        def parse(s):
            return int(s)


        def run(s):
            return parse(s)


        def never(s):
            return parse(s)
    '''))
    m = Matrix(str(tmp_path), adapter="test")
    m.add_test("t_outer", "passed", {"app.py": [5, 6, 7, 8]})
    m.add_test("t_read", "passed", {"app.py": [11, 12, 15, 16]})
    m.add_test("t_run", "passed", {"app.py": [19, 20, 23, 24]})
    m.add_test("t_never", "passed", {"app.py": [27]})
    a = Analysis(m)
    callers = a.callers()
    load = a.block_at("app.py", 7)
    assert load is not None and load.local_to == "outer"
    assert [blk.func for blk, _ in a.call_sites(callers, load)] == ["outer"]
    parse = a.block_at("app.py", 20)
    assert parse is not None
    assert [blk.func for blk, _ in a.call_sites(callers, parse)] == ["run"]
    assert ("loads", 16, "module:pickle") in a.block_at("app.py", 16).calls


def test_cuts_split_a_group_at_its_guard_clauses(tmp_path) -> None:
    from kiriwake.analysis import Analysis
    from kiriwake.i18n import Messages
    from kiriwake.model import Matrix
    from kiriwake.report import suggestions_markdown

    (tmp_path / "g.py").write_text(
        "def f(a, b):\n    x = 1\n    if a:\n        return 0\n    y = 2\n    if b:\n        return 1\n"
        "    z = 3\n    return x + y + z\n")
    m = Matrix(str(tmp_path), adapter="test")
    m.add_test("t", "passed", {"g.py": [2, 3, 5, 6, 8, 9]})
    a = Analysis(m, lang="en")
    g = a.suggest()["groups"][0]
    assert g["size"] == 3
    cuts = g["cuts"]
    assert cuts and all(sum(c["splits"]) == 3 and min(c["splits"]) >= 1 for c in cuts)
    # running the entry block but not the code after the first guard: `a` must be true
    first = next(c for c in cuts if c["runs"] == "g.py:2" and c["skips"] == "g.py:5")
    assert first["splits"] == [1, 2] and "`a` at L3 is true" in " ".join(first["hints"])
    md = suggestions_markdown(a.suggest(), Messages("en"), max_blocks=2)
    assert "about 1 + 2 blocks" in md and "1 more blocks" in md and "How to split:" not in md


def test_barinel_ranks_all_failing_above_partial_failing(tmp_path: Path) -> None:
    """When 2 tests fail, a block hit by both (even with passing tests) outranks a block
    hit by only 1 failing test, avoiding Ochiai's partial-failure inversion."""
    (tmp_path / "mod.py").write_text("a = 1\nb = 2\n")
    m = Matrix(str(tmp_path), adapter="test")
    m.add_test("f1", "failed", {"mod.py": [1, 2]})
    m.add_test("f2", "failed", {"mod.py": [1]})
    for i in range(4):
        m.add_test(f"p{i}", "passed", {"mod.py": [1]})
    an = Analysis(m)
    ranked = [x["block"] for x in an.localize(2)["ranking"]]
    assert ranked[0] == "mod.py:1"


def test_concrete_hints_for_sibling_and_early_exit_cond(tmp_path: Path) -> None:
    (tmp_path / "flow.py").write_text(textwrap.dedent('''\
        def helper_a(x):
            return x + 1

        def helper_b(y):
            if y > 0:
                return y * 2
            return 0

        def dispatch(flag, v):
            if flag:
                return helper_a(v)
            return helper_b(v)

        def linear(x):
            a = x + 1
            if x < 0:
                return -1
            b = a * 2
            return b
    '''))
    m = Matrix(str(tmp_path), adapter="test")
    m.add_test("t", "passed", {"flow.py": list(range(1, 20))})
    an = Analysis(m, lang="en")
    callers = an.callers()
    ba = an.block_at("flow.py", 2)
    bb = an.block_at("flow.py", 5)
    assert ba is not None and bb is not None
    sib_hints = an.split_hint(ba, bb, callers)
    assert any("dispatch()" in h and "flag" in h for h in sib_hints)
    l1 = an.block_at("flow.py", 15)
    l2 = an.block_at("flow.py", 18)
    assert l1 is not None and l2 is not None
    ee_hints = an.split_hint(l1, l2, callers)
    assert any("x < 0" in h for h in ee_hints)


def test_a_failing_test_that_ran_no_block_still_points_at_its_file(tmp_path: Path) -> None:
    # The failing test's process died before writing coverage of the code: all it left is
    # a line of a.py outside any block (in Rust, its own `mod tests` in the same file).
    (tmp_path / "a.py").write_text("def f(x):\n    if x:\n        return 1\n    return 2\n")
    (tmp_path / "b.py").write_text("def g(y):\n    if y:\n        return 3\n    return 4\n")
    m = Matrix(str(tmp_path))
    m.add_test("t_ok", "passed", {"a.py": [2, 3, 4], "b.py": [2, 3, 4]})
    m.add_test("t_crash", "failed", {"a.py": [1]})
    a = Analysis(m)
    ra, rb = a.rank("a.py", 3), a.rank("b.py", 3)
    assert ra is not None and rb is not None
    assert (ra["best"], ra["worst"]) == (1, 3) and (rb["best"], rb["worst"]) == (4, 6)
    loc = a.localize(10)
    assert loc["by_file_only"] is True
    assert [x["block"] for x in loc["ranking"]] == ["a.py:2", "a.py:3", "a.py:4"]
    from kiriwake.i18n import Messages
    from kiriwake.report import localize_markdown

    assert "ran none of the measured blocks" in localize_markdown(loc, Messages("en"))
    # with a block run by the failing test, the usual ranking stands
    m.add_test("t_fail2", "failed", {"b.py": [2, 3]})
    loc2 = Analysis(m).localize(10)
    assert loc2["by_file_only"] is False and loc2["ranking"][0]["file"] == "b.py"
