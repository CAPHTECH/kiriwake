"""Tracebacks of failing tests (tie-breaks in localize) and `collect --merge`."""
from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from kiriwake.analysis import Analysis
from kiriwake.config import load_config
from kiriwake.model import Matrix

pytestmark = pytest.mark.e2e

SRC = textwrap.dedent('''\
    def total(items, rate=None):
        s = sum(it["price"] for it in items)
        if rate:
            s = s * rate
        return s / len(items)
''')


def _project(tmp_path: Path, tests: str) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "calc.py").write_text(SRC)
    (tmp_path / "test_calc.py").write_text(textwrap.dedent(tests))
    (tmp_path / "kiriwake.toml").write_text('adapter = "pytest"\nsource = ["app"]\n')


def test_traceback_breaks_the_tie_inside_a_group(tmp_path: Path) -> None:
    pytest.importorskip("coverage")
    from kiriwake.service import collect_matrix

    _project(tmp_path, '''\
        from app.calc import total

        def test_empty_order():
            assert total([], rate=2) == 0
    ''')
    cfg = load_config(str(tmp_path))
    path, m = collect_matrix(cfg)
    (t,) = m.tests
    assert t.outcome == "failed" and t.trace == ["app/calc.py:5"]  # ZeroDivisionError at the return
    an = Analysis(Matrix.load(path), root=str(tmp_path))
    # lines 2-3+5 and line 4 are one group (the only test runs both): Ochiai ties them,
    # the traceback does not
    assert an.ochiai()["app/calc.py:2"] == an.ochiai()["app/calc.py:4"]
    r = an.rank("app/calc.py", 5)
    assert r is not None and r["best"] == r["worst"] == 1
    top = an.localize(1)["ranking"][0]
    assert top["block"] == "app/calc.py:2" and top["in_traceback"] == 1


def test_merge_equals_a_full_run(tmp_path: Path) -> None:
    pytest.importorskip("coverage")
    from kiriwake.service import collect_matrix

    _project(tmp_path, '''\
        from app.calc import total

        def test_one():
            assert total([{"price": 2}], 2) == 4
    ''')
    cfg = load_config(str(tmp_path))
    before, _ = collect_matrix(cfg, str(tmp_path / "before.json"))
    (tmp_path / "test_more.py").write_text("from app.calc import total\n\n\ndef test_two():\n"
                                           "    assert total([{'price': 2}, {'price': 4}]) == 3\n")
    full, _ = collect_matrix(cfg, str(tmp_path / "full.json"))
    cfg.test_args = ["test_more.py"]
    merged, m = collect_matrix(cfg, str(tmp_path / "merged.json"), merge=before)

    def shape(p: str) -> tuple[set[tuple[str, str]], set[tuple[str, int, str]]]:
        x = Matrix.load(p)
        return ({(t.id, t.outcome) for t in x.tests},
                {(f, ln, x.tests[i].id) for f, fc in x.files.items() for ln, ix in fc.lines.items() for i in ix})

    assert shape(merged) == shape(full)
    assert m.meta["merged_tests"] == 1 and m.meta["stale_sources"] == []
    (tmp_path / "app" / "calc.py").write_text(SRC + "\n# edited\n")
    _, m2 = collect_matrix(cfg, str(tmp_path / "m2.json"), merge=before)
    assert m2.meta["stale_sources"] == ["app/calc.py"]


def test_sysmon_matches_coverage_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("coverage")
    import sys

    if sys.version_info < (3, 12):
        pytest.skip("sys.monitoring requires Python 3.12+")
    from kiriwake.service import collect_matrix

    _project(tmp_path, '''\
        from app.calc import total

        def test_ok():
            assert total([{"price": 2}], rate=None) == 2

        def test_fail():
            assert total([], rate=2) == 0
    ''')
    cfg = load_config(str(tmp_path))
    monkeypatch.setenv("KIRIWAKE_COV_BACKEND", "coverage")
    p_cov, _ = collect_matrix(cfg, str(tmp_path / "cov.json"))
    monkeypatch.delenv("KIRIWAKE_COV_BACKEND", raising=False)
    p_sm, _ = collect_matrix(cfg, str(tmp_path / "sm.json"))
    a_cov = Analysis(Matrix.load(p_cov), root=str(tmp_path))
    a_sm = Analysis(Matrix.load(p_sm), root=str(tmp_path))
    assert a_sm.metrics() == a_cov.metrics()
    assert a_sm.cover == a_cov.cover
    assert a_sm.trace_hits == a_cov.trace_hits
