"""`kiriwake probe`: change a block, run only its tests, report changes nobody noticed."""
from __future__ import annotations

import os
import textwrap
from pathlib import Path

import pytest

from kiriwake.probe import choose_blocks, mutant_for, mutants_for, restore_backups

SRC = textwrap.dedent('''\
    def fee(amount):
        if amount >= 5000:
            return 0
        return 600
''')


def test_mutant_for_picks_a_change_that_parses() -> None:
    lines = SRC.split("\n")
    ln, new, desc = mutant_for(lines, [2], SRC)  # type: ignore[misc]
    assert ln == 2 and "amount < 5000" in new and ">=" in desc
    assert mutant_for(lines, [1], SRC) is None  # a def line is left alone


def test_mutants_for_ignores_comments_strings_and_supports_chained_cmp() -> None:
    src = textwrap.dedent('''\
        def f(x):
            """x == 1 and True"""
            msg = "a == b and True"  # comment x == 2
            if 0 < x <= 10:
                return x + 1
            return 0
    ''')
    lines = src.split("\n")
    assert mutants_for(lines, [2, 3], src, limit=2) == []
    ms = mutants_for(lines, [4, 5], src, limit=2)
    assert len(ms) == 2
    assert ms[0][0] == 4 and (">=" in ms[0][1] or ">" in ms[0][1])
    assert ms[1][0] == 5 and ("return None" in ms[1][1] or "-" in ms[1][1])


def test_choose_blocks_zero_returns_all_and_round_robins(tmp_path: Path) -> None:
    from kiriwake.analysis import Analysis
    from kiriwake.model import Matrix

    (tmp_path / "m.py").write_text(textwrap.dedent('''\
        def f(a, b):
            if a:
                x = 1
                if b:
                    return x + 1
                return x + 2
            return 0
    '''))
    m = Matrix(str(tmp_path), adapter="test")
    m.add_test("t1", "passed", {"m.py": [2, 3, 4, 5]})
    m.add_test("t2", "passed", {"m.py": [2, 3, 4, 6]})
    an = Analysis(m)
    all_ids = choose_blocks(an, None, 0)
    assert len(all_ids) == len(an.blocks)
    two = choose_blocks(an, None, 2)
    assert len(two) == 2 and len({an.group_of()[bid] for bid in two}) == 2


def test_restore_backups_puts_files_back(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("changed\n")
    bak = tmp_path / ".kiriwake" / "probe-backup"
    bak.mkdir(parents=True)
    (bak / "a.py").write_text("original\n")
    assert restore_backups(str(tmp_path)) == ["a.py"]
    assert (tmp_path / "a.py").read_text() == "original\n" and not bak.exists()


@pytest.mark.e2e
def test_probe_finds_the_unchecked_branch(tmp_path: Path) -> None:
    pytest.importorskip("coverage")
    from kiriwake.analysis import Analysis
    from kiriwake.config import load_config
    from kiriwake.model import Matrix
    from kiriwake.probe import probe
    from kiriwake.service import collect_matrix

    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("")
    (tmp_path / "app" / "shop.py").write_text(SRC)
    (tmp_path / "test_shop.py").write_text(textwrap.dedent('''\
        from app.shop import fee

        def test_free():
            assert fee(6000) == 0

        def test_paid_runs_but_checks_nothing():
            fee(100)
    '''))
    (tmp_path / "kiriwake.toml").write_text('adapter = "pytest"\nsource = ["app"]\n')
    cfg = load_config(str(tmp_path))
    path, _ = collect_matrix(cfg)
    an = Analysis(Matrix.load(path), root=str(tmp_path))
    r = probe(cfg, an, sorted(an.by_id))
    by_line = {x.get("line"): x for x in r["results"] if x["status"] != "skipped"}
    assert by_line[2]["status"] == "noticed"       # flipping the threshold breaks test_free
    assert by_line[4]["status"] == "unchecked"      # `return 600` -> `return None`: nobody asserts it
    assert (tmp_path / "app" / "shop.py").read_text() == SRC
    assert not os.path.exists(tmp_path / ".kiriwake" / "probe-backup")


@pytest.mark.e2e
@pytest.mark.rust
def test_probe_rust_counts_a_mutant_that_does_not_compile_as_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .conftest import copy_example, has

    if not has("cargo"):
        pytest.skip("cargo not installed")
    from kiriwake.adapters.cargo import llvm_tool
    from kiriwake.errors import AdapterUnavailable

    try:
        llvm_tool("llvm-cov")
    except AdapterUnavailable:
        pytest.skip("llvm-tools-preview not installed")
    import kiriwake.probe as probe_mod
    from kiriwake.analysis import Analysis
    from kiriwake.config import load_config
    from kiriwake.model import Matrix
    from kiriwake.service import collect_matrix

    root = copy_example("rust-shop", tmp_path)
    lib = root / "src" / "lib.rs"
    original = lib.read_bytes()
    cfg = load_config(str(root))
    path, _ = collect_matrix(cfg)
    an = Analysis(Matrix.load(path), root=str(root))
    src = original.decode()
    lines = src.split("\n")
    qty = next(i for i, t in enumerate(lines, 1) if "if item.qty <= 0 {" in t)
    pct = next(i for i, t in enumerate(lines, 1) if "if pct > 20 {" in t)
    qty_block = an.block_at("src/lib.rs", qty).id
    pct_block = an.block_at("src/lib.rs", pct).id
    food = an.block_at("src/lib.rs", next(i for i, t in enumerate(lines, 1) if 'i.category == "food"' in t)).id

    # Parses, but does not type-check: an i64 compared with a &str.
    bad_qty = lines[qty - 1].replace("<= 0", '<= "0"')
    bad_pct = lines[pct - 1].replace("> 20", '> "20"')
    real = probe_mod.mutants_for_source

    def with_bad(rel: str, text: str, block_lines: list[int], limit: int = 2) -> list[tuple[int, str, str]]:
        ms = real(rel, text, block_lines, limit)
        if qty in block_lines:   # a broken change first, then the real one
            return [(qty, bad_qty, "type error"), *ms][:limit]
        if pct in block_lines:   # only a broken change
            return [(pct, bad_pct, "type error")]
        return ms

    monkeypatch.setattr(probe_mod, "mutants_for_source", with_bad)
    r = probe_mod.probe(cfg, an, [qty_block, pct_block, food], max_per_block=2)
    by = {x["block"]: x for x in r["results"]}

    # The broken change is recorded as invalid and the block's next change is run (and noticed).
    assert by[qty_block]["status"] == "noticed" and by[qty_block]["line"] == qty
    assert by[qty_block]["after"] == "if item.qty > 0 {"
    assert [x["after"] for x in by[qty_block]["invalid"]] == [bad_qty.strip()]
    assert "cargo test --no-run" in by[qty_block]["invalid"][0]["note"]
    # A block whose only change does not build is invalid, not noticed.
    assert by[pct_block]["status"] == "invalid" and by[pct_block]["failed"] is None
    # Nothing checks which category the bulk discount counts.
    assert by[food]["status"] == "unchecked"
    assert r["probed"] == 2 and r["unchecked"] == 1 and r["invalid"] == 1 and r["invalid_mutations"] == 2
    assert lib.read_bytes() == original
    assert not (root / ".kiriwake" / "probe-backup").exists()


@pytest.mark.e2e
@pytest.mark.rust
def test_probe_rust_stops_a_change_that_hangs_a_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .conftest import copy_example, has

    if not has("cargo"):
        pytest.skip("cargo not installed")
    from kiriwake.adapters.cargo import llvm_tool
    from kiriwake.errors import AdapterUnavailable

    try:
        llvm_tool("llvm-cov")
    except AdapterUnavailable:
        pytest.skip("llvm-tools-preview not installed")
    import time

    import kiriwake.probe as probe_mod
    from kiriwake.analysis import Analysis
    from kiriwake.config import load_config
    from kiriwake.model import Matrix
    from kiriwake.service import collect_matrix

    root = copy_example("rust-shop", tmp_path)
    lib = root / "src" / "lib.rs"
    original = lib.read_bytes()
    cfg = load_config(str(root))
    path, _ = collect_matrix(cfg)
    an = Analysis(Matrix.load(path), root=str(root))
    lines = original.decode().split("\n")
    qty = next(i for i, t in enumerate(lines, 1) if "if item.qty <= 0 {" in t)
    qty_block = an.block_at("src/lib.rs", qty).id
    hang = lines[qty - 1].replace("if item.qty", "loop {} if item.qty")  # builds, never returns

    monkeypatch.setattr(probe_mod, "mutants_for_source",
                        lambda rel, text, block_lines, limit=2: [(qty, hang, "hang")])
    cfg.timeout = 600  # the whole run's limit must not be what ends a hung test
    t0 = time.monotonic()
    r = probe_mod.probe(cfg, an, [qty_block], max_per_block=1)
    took = time.monotonic() - t0

    (x,) = r["results"]
    assert x["status"] == "noticed" and "timed out" in x["note"]
    assert took < 120, took
    assert lib.read_bytes() == original
    assert not (root / ".kiriwake" / "probe-backup").exists()


def test_a_dropped_statement_nobody_noticed_is_listed_apart_as_weak() -> None:
    # in oritakuai, half of the dropped statements no test noticed changed nothing a test could see
    # (a repeated close, a `return` before code that does the same): listed after the others
    from kiriwake.i18n import Messages
    from kiriwake.probe import weak_change
    from kiriwake.report import probe_markdown

    assert weak_change("drop statement") and not weak_change(">= -> <") and not weak_change("Some(..) -> None")
    rec = {"func": "f", "line": 3, "tests": 1, "status": "unchecked"}
    r = {"probed": 3, "unchecked": 2, "unchecked_weak": 1, "results": [
        {**rec, "block": "a.rs:3", "change": "drop statement", "before": "close();", "after": "", "weak": True},
        {**rec, "block": "a.rs:9", "change": ">= -> <", "before": "a >= b", "after": "a < b"},
        {**rec, "block": "a.rs:12", "status": "checked", "change": "== -> !=", "before": "", "after": ""},
    ]}
    md = probe_markdown(r, Messages("en"))
    assert md.index("a.rs:9") < md.index("Weak") < md.index("a.rs:3") and "a.rs:12" not in md
    md2 = probe_markdown({**r, "unchecked": 1, "unchecked_weak": 0, "results": r["results"][1:]}, Messages("en"))
    assert "Weak" not in md2
