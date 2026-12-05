"""End to end: run each adapter on the example projects."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from kiriwake.analysis import Analysis
from kiriwake.config import load_config
from kiriwake.model import Matrix
from kiriwake.service import collect_matrix

from .conftest import copy_example, has

pytestmark = pytest.mark.e2e


def _collect(root: Path) -> Analysis:
    cfg = load_config(str(root))
    path, m = collect_matrix(cfg)
    assert os.path.isfile(path)
    return Analysis(m, root=str(root))


def test_pytest_adapter(tmp_path: Path) -> None:
    pytest.importorskip("coverage")
    root = copy_example("python-shop", tmp_path)
    a = _collect(root)
    assert a.matrix.counts()["passed"] == 9
    assert all(t.startswith("tests/") for t in a.tests)
    m = a.metrics()
    assert m["blocks"] > 20 and m["ambiguous_groups"] >= 1


def test_pytest_adapter_reports_failures(tmp_path: Path) -> None:
    pytest.importorskip("coverage")
    root = copy_example("python-shop", tmp_path)
    f = root / "shop" / "checkout.py"
    f.write_text(f.read_text().replace("pct = 20", "pct = 25"))   # inject a bug
    a = _collect(root)
    assert a.failing == {"tests/test_checkout.py::test_coupons"}
    r = a.rank("shop/checkout.py", 65)
    assert r is not None and r["best"] == 1
    # ...but it ties with the rest of its ambiguity group: exactly what `suggest` is for
    assert r["tied_with"] >= 1


def test_next_runs_the_most_informative_test(tmp_path: Path) -> None:
    pytest.importorskip("coverage")
    from kiriwake.service import next_plan

    root = copy_example("python-shop", tmp_path)
    cfg = load_config(str(root))
    collect_matrix(cfg, str(root / "full.json"))
    f = root / "shop" / "checkout.py"
    f.write_text(f.read_text().replace("pct = 20", "pct = 25"))
    cfg.test_args = ["tests/test_checkout.py::test_coupons", "tests/test_checkout.py::test_basic_order_total"]
    collect_matrix(cfg, str(root / "partial.json"))
    cfg.test_args = []
    r = next_plan(cfg, str(root / "partial.json"), str(root / "full.json"), run=1)
    assert len(r["ran"]) == 1 and r["ran"][0] not in ("tests/test_checkout.py::test_coupons",)
    assert r["state"]["failing"] == 1 and r["write"]
    m = Matrix.load(str(root / "partial.json"))
    assert m.outcome(r["ran"][0]) == "passed" and len(m.test_ids()) == 3


@pytest.mark.go
@pytest.mark.skipif(not has("go"), reason="go not installed")
def test_go_adapter(tmp_path: Path) -> None:
    root = copy_example("go-shop", tmp_path)
    a = _collect(root)
    assert a.matrix.counts()["passed"] == 6
    assert all("::Test" in t for t in a.tests)
    assert a.metrics()["blocks"] > 20


@pytest.mark.rust
@pytest.mark.skipif(not has("cargo"), reason="cargo not installed")
def test_cargo_adapter_localizes(tmp_path: Path) -> None:
    from kiriwake.adapters.cargo import llvm_tool
    from kiriwake.errors import AdapterUnavailable

    try:
        llvm_tool("llvm-cov")
    except AdapterUnavailable:
        pytest.skip("llvm-tools-preview not installed")
    root = copy_example("rust-shop", tmp_path)
    a = _collect(root)
    assert a.matrix.counts()["passed"] == 8
    assert "shop::tests::member_ranks" in a.tests and "checkout::coupons" in a.tests
    assert not any(f.startswith(("tests/", "target/")) for f in a.matrix.files)
    lib = root / "src" / "lib.rs"
    lib.write_text(lib.read_text().replace("pct = 20;", "pct = 25;"))   # inject a bug
    a = _collect(root)
    assert a.failing == {"checkout::coupons"}
    from kiriwake.service import next_plan

    cfg = load_config(str(root))
    r = next_plan(cfg, None, None)
    assert r["write"] and r["write"][0]["gain"] > 0
    line = next(i for i, x in enumerate(lib.read_text().splitlines(), 1) if "pct = 25;" in x)
    r = a.rank("src/lib.rs", line)
    assert r is not None and r["best"] == 1


@pytest.mark.node
@pytest.mark.skipif(not os.environ.get("KIRIWAKE_JEST_EXAMPLE"), reason="set KIRIWAKE_JEST_EXAMPLE to a js-shop "
                    "copy with node_modules installed")
def test_jest_adapter() -> None:
    root = Path(os.environ["KIRIWAKE_JEST_EXAMPLE"])
    a = _collect(root)
    assert a.matrix.counts()["passed"] == 8
    assert any(" > " in t for t in a.tests)    # describe() blocks are kept in the id
    assert a.metrics()["blocks"] > 20


def test_console_entry_runs() -> None:
    r = subprocess.run([sys.executable, "-m", "kiriwake", "--version"], capture_output=True, text=True)
    assert r.returncode == 0 and "kiriwake" in r.stdout
