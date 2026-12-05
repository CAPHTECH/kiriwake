"""Single-line mutants for Rust / Go / JavaScript / TypeScript (`kiriwake.mutate`)."""
from __future__ import annotations

import textwrap

import pytest

from kiriwake import mutate
from kiriwake.mutate import line_candidates, mutants_for_source

RUST = textwrap.dedent('''\
    // a == b && true in a comment
    /* x < 1 || false */
    fn f(a: i64, r: bool) -> Result<Vec<i64>, String> {
        let s = "a == b && true + 1";
        let c = 'x';
        if !r {
            return Ok(Vec::<i64>::new());
        }
        let x = a + 1;
        let y = a - 1;
        if a == 1 && r || false {
            return Err(format!("{} < {}", x, y));
        }
        let ok = a < 2 && a > 0 && a <= 5 && a >= 1 && a != 3;
        Ok(vec![x, y, ok as i64, true as i64])
    }
''')

GO = textwrap.dedent('''\
    package p

    // a == b && true in a comment
    /* x < 1 || false */
    func f(a int, r bool) (bool, string) {
    \ts := "a == b && true + 1"
    \traw := `x < 1 || false`
    \tif !r {
    \t\treturn true, s + raw
    \t}
    \tx := a + 1
    \ty := a - 1
    \tif x == 1 && r || false {
    \t\treturn false, ""
    \t}
    \treturn a < 2 && a > 0 && a <= y && a >= 1 && a != 3, ""
    }
''')

JS = textwrap.dedent('''\
    // a == b && true in a comment
    /* x < 1 || false */
    function f(a, r) {
      const s = "a == b && true + 1";
      const t = 'x < 1 || false';
      if (!r) {
        return true;
      }
      const x = a + 1;
      const y = a - 1;
      if (a === 1 && r || false) {
        return `${x} < ${y}`;
      }
      return a < 2 && a > 0 && a <= y && a >= 1 && a !== 3 && a == x && a != y;
    }
''')

TS = textwrap.dedent('''\
    // a == b && true in a comment
    type Flag = true;
    function f(a: number, r?: boolean): boolean {
      const m: Map<string, number> = new Map();
      const s: string = "a == b && true + 1";
      if (!r) {
        return false;
      }
      const x = a + 1;
      if (a === 1 && r || false) {
        return m.size > 0;
      }
      return a < 2 && a - 1 >= 0 && s !== "";
    }
''')

FAMILIES = {
    "comparison": ("== ->", "!= ->", "=== ->", "!== ->", "< ->", "> ->", "<= ->", ">= ->"),
    "logical": ("&& -> ||", "|| -> &&"),
    "boolean": ("true -> false", "false -> true"),
    "plus_minus_one": ("+ 1 -> - 1", "- 1 -> + 1"),
    "drop_not": ("!X -> X",),
}

CASES = [("rust", RUST, "f.rs"), ("go", GO, "f.go"), ("javascript", JS, "f.js"), ("typescript", TS, "f.ts")]


def _all_lines(src: str) -> set[int]:
    return set(range(1, src.count("\n") + 2))


def _parses(lang: str, src: str) -> bool:
    import tree_sitter as ts

    from kiriwake.blocks.treesitter import _language

    return not ts.Parser(_language(lang)).parse(src.encode()).root_node.has_error


def _comment_or_string_lines(src: str, types: bool = True) -> set[int]:
    """Lines whose only operators sit in comments or literals (or, with ``types``, in a TS type)."""
    marks = ("//", "/*", '"a == b', "`x < 1", "'x < 1", "'x'")
    return {i for i, t in enumerate(src.split("\n"), 1) if t.strip().startswith(marks) or "= \"a == b" in t
            or "= `x < 1" in t or "= 'x < 1" in t or (types and "type Flag" in t)}


@pytest.mark.parametrize(("lang", "src", "_path"), CASES)
def test_treesitter_mutants_parse_and_cover_every_family(lang: str, src: str, _path: str) -> None:
    pytest.importorskip("tree_sitter")
    assert _parses(lang, src)
    cands = line_candidates(lang, src, _all_lines(src))
    lines = src.split("\n")
    descs = set()
    for ln, items in cands.items():
        for new, desc in items:
            mutated = "\n".join([*lines[: ln - 1], new, *lines[ln:]])
            assert mutated != src
            assert _parses(lang, mutated), (ln, new)
            descs.add(desc)
    for fam, prefixes in FAMILIES.items():
        assert any(d.startswith(prefixes) for d in descs), (lang, fam, descs)
    # comments, string / char / raw-string literals and type-level `true` are never changed
    assert not set(cands) & _comment_or_string_lines(src), sorted(set(cands) & _comment_or_string_lines(src))


def test_treesitter_mutants_leave_generics_and_strings_inside_a_line_alone() -> None:
    pytest.importorskip("tree_sitter")
    cands = line_candidates("rust", RUST, _all_lines(RUST))
    # line 3 has `Result<Vec<i64>, String>` and line 7 a turbofish: no binary `<` there
    assert 3 not in cands and 7 not in cands
    # line 12: the format string "{} < {}" is a macro argument, not an expression
    assert 12 not in cands
    ts_cands = line_candidates("typescript", TS, _all_lines(TS))
    assert 4 not in ts_cands      # Map<string, number>
    # line 13: `s !== ""` flips the operator, never the string
    assert all('""' in new for new, _d in ts_cands[13])
    # the `!` of `if (!r)` is dropped, not the `!` of `!==`
    assert ts_cands[6] == [("  if (r) {", "!X -> X")]


def test_rejects_a_mutant_that_would_not_parse(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("tree_sitter")
    real = mutate._ts_edits

    def with_broken(root, want):  # type: ignore[no-untyped-def]
        edits = real(root, want)
        ln, lo, hi, _rep, _d = edits[0]
        return [(ln, lo, hi, b"= =", "broken"), *edits]

    monkeypatch.setattr(mutate, "_ts_edits", with_broken)
    cands = line_candidates("go", GO, _all_lines(GO))
    assert all(d != "broken" for items in cands.values() for _n, d in items)


@pytest.mark.parametrize(("lang", "src", "_path"), CASES)
def test_text_fallback_without_treesitter_skips_comments_and_strings(
    lang: str, src: str, _path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mutate, "_ts_language", lambda _lang: None)
    cands = line_candidates(lang, src, _all_lines(src))
    descs = {d for items in cands.values() for _n, d in items}
    for fam, prefixes in FAMILIES.items():
        assert any(d.startswith(prefixes) for d in descs), (lang, fam, descs)
    # (textual: a type-level `true` is not told apart; such lines are not in executed blocks)
    assert not set(cands) & _comment_or_string_lines(src, types=False)
    lines = src.split("\n")
    for ln, items in cands.items():
        for new, _d in items:  # one token changed: the rest of the line is the same
            assert new != lines[ln - 1] and abs(len(new) - len(lines[ln - 1])) <= 2


def test_mutants_for_source_dispatches_by_extension() -> None:
    pytest.importorskip("tree_sitter")
    ms = mutants_for_source("src/f.rs", RUST, list(range(1, 20)), limit=3)
    assert [m[0] for m in ms] == sorted({m[0] for m in ms}) and len(ms) == 3   # distinct lines, in order
    assert ms[0] == (6, "    if r {", "!X -> X")
    py = "def f(x):\n    y = x + 1\n    return y\n"   # Python goes through the AST mutator
    assert mutants_for_source("m.py", py, [2, 3], limit=2) == [(2, "    y = x - 1", "+ -> -"),
                                                                (3, "    return None", "return X -> return None")]
    assert mutants_for_source("notes.txt", "a == b\n", [1]) == []
    assert mutate.supported("a.tsx") and mutate.supported("a.py") and not mutate.supported("a.c")


RUST_EXTRA = textwrap.dedent('''\
    fn g(v: &mut Vec<i64>, n: i64, d: Duration) -> Option<i64> {
        let cap = n.min(10);
        v.push(cap);
        v[0] += 1;
        log("done");
        std::thread::sleep(d);
        if let Some(x) = v.first() {
            return Some(*x);
        }
        let _s = "Some(1).min(2); v.push(3);";
        Some(n.max(0))
    }
''')


def test_rust_extended_families_are_for_probe_only() -> None:
    pytest.importorskip("tree_sitter")
    want = _all_lines(RUST_EXTRA)
    base = line_candidates("rust", RUST_EXTRA, want)
    ext = line_candidates("rust", RUST_EXTRA, want, extended=True)
    lines = RUST_EXTRA.split("\n")
    added = {(ln, new, d) for ln, items in ext.items() for new, d in items if d in mutate.EXTENDED}
    # the bench's set of mutants (no ``extended``) is unchanged
    assert {(ln, x) for ln, items in base.items() for x in items} == {
        (ln, x) for ln, items in ext.items() for x in items if x[1] not in mutate.EXTENDED}
    assert {(ln, d) for ln, _new, d in added} == {   # line 6, the sleep, is not dropped
        (2, "min -> max"), (3, "drop statement"), (4, "drop statement"), (5, "drop statement"),
        (8, "Some(..) -> None"), (8, "drop statement"), (11, "Some(..) -> None"), (11, "max -> min")}
    assert (8, "        return None;", "Some(..) -> None") in added
    for sleep in ("thread::sleep(d);", "sleep(d);", "self.clock.sleep(d);", "tokio_sleep(d)?;"):
        got = line_candidates("rust", f"fn s() {{\n    {sleep}\n}}\n", {2}, extended=True)
        assert bool(got) == (sleep == "tokio_sleep(d)?;"), (sleep, got)
    assert (2, "    let cap = n.max(10);", "min -> max") in added
    for ln, new, _d in added:   # each parses; the pattern `Some(x)` and the string are left alone
        assert _parses("rust", "\n".join([*lines[: ln - 1], new, *lines[ln:]])), (ln, new)
    # probe tries lines with an operator flip before lines with only an extended change
    src = "fn h(a: i64, v: &mut Vec<i64>) {\n    v.push(a);\n    if a == 1 {\n        v.clear();\n    }\n}\n"
    assert [m[2] for m in mutants_for_source("h.rs", src, [2, 3, 4], limit=3)] == [
        "== -> !=", "drop statement", "drop statement"]
