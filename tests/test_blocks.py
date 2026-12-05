from __future__ import annotations

import textwrap

import pytest

from kiriwake.blocks import builder_for, language_of
from kiriwake.blocks.lines import line_runs
from kiriwake.blocks.python import build_blocks

from .conftest import CALC


def _by_line(blocks):  # type: ignore[no-untyped-def]
    return {ln: b for b in blocks for ln in b.lines}


def test_python_branch_bodies_are_separate_blocks() -> None:
    blocks = build_blocks("calc.py", CALC)
    at = _by_line(blocks)
    assert at[2] is at[3]               # straight-line code with the if header
    assert at[4] is at[5]               # the if body
    assert at[4] is not at[2]
    assert at[6] is not at[4]           # code after the if
    body = at[4]
    assert body.func == "price"
    assert [e.describe() for e in body.path] == ["L3 `if member` -> true"]
    assert at[11] is not at[12]


def test_every_block_has_unique_id() -> None:
    blocks = build_blocks("calc.py", CALC)
    assert len({b.id for b in blocks}) == len(blocks)


def test_language_registry() -> None:
    assert language_of("a/b.py") == "python"
    assert language_of("x.mjs") == "javascript"
    assert language_of("x.tsx") == "tsx"
    assert language_of("x.go") == "go"
    assert language_of("x.rb") is None
    assert builder_for("x.rb") is None
    assert builder_for("x.py") is not None


def test_line_runs_fallback() -> None:
    cover = {1: frozenset({"a"}), 2: frozenset({"a"}), 3: frozenset({"a", "b"}), 5: frozenset({"a", "b"})}
    blocks = line_runs("x.rb", cover, executable={1, 2, 3, 5})
    assert [b.lines for b in blocks] == [[1, 2], [3, 5]]  # line 4 is not code
    assert not any(b.exact for b in blocks)


JS = textwrap.dedent('''\
    function total(items, coupon) {
      let sum = 0;
      for (const it of items) {
        sum += it.price;
      }
      if (coupon === "HALF") {
        sum = sum / 2;
      } else if (coupon) {
        throw new Error("bad");
      }
      items.forEach((x) => log(x));
      return sum;
    }
''')

GO = textwrap.dedent('''\
    package shop

    func Fee(w int, remote bool) int {
    \tfee := 600
    \tif w > 5000 {
    \t\tfee += 400
    \t}
    \tswitch {
    \tcase remote:
    \t\tfee += 800
    \tdefault:
    \t\tfee += 0
    \t}
    \treturn fee
    }
''')

RUST = textwrap.dedent('''\
    pub fn fee(w: i64, rank: &str) -> i64 {
        let mut fee = if w > 5000 {
            1000
        } else {
            600
        };
        match rank {
            "gold" => fee -= 100,
            _ => {
                fee += 0;
            }
        }
        fee
    }

    #[cfg(test)]
    mod tests {
        #[test]
        fn t() {
            assert_eq!(super::fee(1, "x"), 600);
        }
    }
''')


@pytest.mark.parametrize("fname,src", [("t.js", JS), ("t.ts", JS), ("t.go", GO), ("t.rs", RUST)])
def test_treesitter_builders(fname: str, src: str) -> None:
    b = builder_for(fname)
    if b is None:
        pytest.skip("tree-sitter grammars not installed (pip install 'kiriwake[treesitter]')")
    blocks = b(fname, src)
    assert len({x.id for x in blocks}) == len(blocks)
    all_lines = [ln for x in blocks for ln in x.lines]
    assert len(all_lines) == len(set(all_lines)), "a line belongs to one block only"
    at = _by_line(blocks)
    if fname == "t.rs":
        assert at[3] is not at[5]                      # both arms of `let x = if ...`
        assert at[8] is not at[10]                     # match arms
        assert any("case \"gold\"" in e.describe() for e in at[8].path)
        assert at[10].path[-1].branch.startswith("default") or "default" in at[10].path[-1].describe()
        assert 20 not in at and 19 not in at           # #[cfg(test)] code is not product code
        return
    if fname == "t.go":
        assert at[6] is not at[4]
        assert at[10] is not at[12]
        assert any("case remote" in e.describe() for e in at[10].path)
    else:
        assert at[4] is not at[2]          # loop body
        assert at[7] is not at[9]          # if / else-if bodies
        assert at[9].path[-1].kind in ("if", "elif")
        assert at[11] is at[12] or at[11].func == "total"


GUARDS = {
    "g.py": ("def f(x, y):\n    if x is None:\n        return 0\n    if y:\n        raise ValueError\n"
             "    else:\n        z = 1\n    return x + z\n", 8),
    "g.go": ("package p\n\nfunc f(x int, y bool) int {\n\tif x < 0 {\n\t\treturn 0\n\t}\n\tif y {\n"
             "\t\tpanic(\"no\")\n\t} else {\n\t\tx++\n\t}\n\treturn x\n}\n", 12),
    "g.js": ("function f(x, y) {\n  if (x < 0) {\n    return 0;\n  }\n  if (y) {\n    throw new Error();\n"
             "  } else {\n    x++;\n  }\n  return x;\n}\n", 10),
}


@pytest.mark.parametrize("fname", sorted(GUARDS))
def test_code_after_a_guard_clause_records_the_fall_through_branch(fname: str) -> None:
    """`if bad: return` then code: the code runs only when `bad` is false, and the path says so
    (otherwise the hint for splitting the code before and after the guard is generic)."""
    src, last = GUARDS[fname]
    build = builder_for(fname)
    if build is None:
        pytest.skip("tree-sitter not installed")
    at = _by_line(build(fname, src))
    assert [e.branch for e in at[last].path] == ["false", "false"]
    first_if = min(b.first for b in at.values())
    assert at[first_if].path == ()
