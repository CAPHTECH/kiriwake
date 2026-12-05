"""Single-line mutants for `kiriwake probe` and the mutation benchmark.

Python uses the standard ``ast`` module. Rust, Go, JavaScript and TypeScript use
tree-sitter node spans (the ``treesitter`` extra): only operator tokens of binary
expressions, boolean literals and the ``!`` of an ``if`` condition are touched, so
comments and string literals never change, and every mutant must parse without errors.
Without tree-sitter, a textual fallback masks comments and string literals and matches
operators with surrounding spaces; its mutants are not syntax-checked.

Operator families (all languages): comparison flips (``==``/``!=``, ``<``/``>=``,
``>``/``<=``), ``&&``/``||`` (``and``/``or``), ``true``/``false``, ``+ 1``/``- 1`` and
dropping a leading ``!`` (``not``) from an ``if`` condition. Python also has
``return X`` -> ``return None`` and ``in``/``is`` flips.
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from typing import Any

from .blocks import language_of

# (line, new line text, description)
Mutant = tuple[int, str, str]

# ---- Python (ast) ---------------------------------------------------------------------

_CMP_SWAP: dict[type[ast.cmpop], tuple[str, str]] = {
    ast.Eq: ("==", "!="),
    ast.NotEq: ("!=", "=="),
    ast.LtE: ("<=", ">"),
    ast.GtE: (">=", "<"),
    ast.Lt: ("<", ">="),
    ast.Gt: (">", "<="),
    ast.In: ("in", "not in"),
    ast.NotIn: ("not in", "in"),
    ast.Is: ("is", "is not"),
    ast.IsNot: ("is not", "is"),
}


def _ast_candidates(
    tree: ast.AST, want_lines: set[int]
) -> dict[int, list[tuple[str, str, int | None, int | None, str]]]:
    """Per line number: candidate AST mutations ``(pat, rep, col_lo, col_hi, desc)``."""
    by_line: dict[int, list[tuple[str, str, int | None, int | None, str]]] = defaultdict(list)

    def add(ln: int, pat: str, rep: str, lo: int | None, hi: int | None, desc: str) -> None:
        if ln in want_lines:
            by_line[ln].append((pat, rep, lo, hi, desc))

    for node in ast.walk(tree):
        ln = getattr(node, "lineno", None)
        if ln is None or ln not in want_lines:
            continue
        if isinstance(node, ast.Compare):
            lefts = [node.left, *node.comparators[:-1]]
            for op, left, right in zip(node.ops, lefts, node.comparators, strict=False):
                pair = _CMP_SWAP.get(type(op))
                if pair is None:
                    continue
                left_end = getattr(left, "end_col_offset", None) if getattr(left, "end_lineno", None) == ln else None
                right_start = getattr(right, "col_offset", None) if getattr(right, "lineno", None) == ln else None
                src_op, dst_op = pair
                add(ln, rf"\b{re.escape(src_op)}\b" if src_op[0].isalpha() else re.escape(src_op),
                    dst_op, left_end, right_start, f"{src_op} -> {dst_op}")
        elif isinstance(node, ast.BoolOp) and getattr(node, "end_lineno", ln) == ln:
            src_op = "and" if isinstance(node.op, ast.And) else "or"
            dst_op = "or" if src_op == "and" else "and"
            if len(node.values) >= 2:
                lo = getattr(node.values[0], "end_col_offset", None)
                hi = getattr(node.values[1], "col_offset", None)
                add(ln, rf"\b{src_op}\b", dst_op, lo, hi, f"{src_op} -> {dst_op}")
        elif isinstance(node, (ast.If, ast.IfExp)):
            test = node.test
            if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and getattr(test, "lineno", None) == ln:
                lo = getattr(test, "col_offset", None)
                hi = getattr(test.operand, "col_offset", None)
                add(ln, r"\bnot\s+", "", lo, hi, "not X -> X")
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            src_lit = "True" if node.value else "False"
            dst_lit = "False" if node.value else "True"
            add(ln, rf"\b{src_lit}\b", dst_lit, getattr(node, "col_offset", None),
                getattr(node, "end_col_offset", None), f"{src_lit} -> {dst_lit}")
        elif (
            isinstance(node, ast.BinOp)
            and isinstance(node.op, (ast.Add, ast.Sub))
            and getattr(node, "end_lineno", ln) == ln
        ):
            rval = node.right
            if (
                isinstance(rval, ast.Constant)
                and isinstance(rval.value, (int, float))
                and not isinstance(rval.value, bool)
            ):
                src_op = "+" if isinstance(node.op, ast.Add) else "-"
                dst_op = "-" if src_op == "+" else "+"
                lo = getattr(node.left, "end_col_offset", None)
                hi = getattr(rval, "col_offset", None)
                add(ln, re.escape(src_op), dst_op, lo, hi, f"{src_op} -> {dst_op}")
        elif (
            isinstance(node, ast.Return)
            and node.value is not None
            and getattr(node, "end_lineno", ln) == ln
            and not (isinstance(node.value, ast.Constant) and node.value.value is None)
        ):
            lo = getattr(node, "col_offset", None)
            hi = getattr(node, "end_col_offset", None)
            add(ln, r"return\s+.+$", "return None", lo, hi, "return X -> return None")
    return by_line


def _apply_span(line_text: str, pat: str, rep: str, lo: int | None, hi: int | None) -> str | None:
    if lo is not None and hi is not None and 0 <= lo <= hi <= len(line_text):
        sub = line_text[lo:hi]
        new_sub, n = re.subn(pat, rep, sub, count=1)
        if n == 1:
            return line_text[:lo] + new_sub + line_text[hi:]
    new_line, n = re.subn(pat, rep, line_text, count=1)
    return new_line if n == 1 else None


def mutants_for(
    lines: list[str],
    block_lines: list[int],
    src: str,
    tree: ast.AST | None = None,
    limit: int = 2,
) -> list[Mutant]:
    """Up to ``limit`` AST-verified mutations of Python source on distinct lines of a block."""
    if tree is None:
        try:
            tree = ast.parse(src)
        except SyntaxError:
            return []
    want = {ln for ln in block_lines if 0 < ln <= len(lines)}
    if not want:
        return []
    cands = _ast_candidates(tree, want)
    out: list[Mutant] = []
    for ln in sorted(want):
        text = lines[ln - 1]
        body = text.strip()
        if not body or body.startswith("#") or body.startswith(("def ", "async def ", "class ", "@")):
            continue
        for pat, rep, lo, hi, desc in cands.get(ln, ()):
            new = _apply_span(text, pat, rep, lo, hi)
            if new is None or new == text:
                continue
            trial = [*lines[: ln - 1], new, *lines[ln:]]
            try:
                ast.parse("\n".join(trial))
            except SyntaxError:
                continue
            out.append((ln, new, desc))
            break
        if len(out) >= limit:
            break
    return out


def mutant_for(lines: list[str], block_lines: list[int], src: str) -> Mutant | None:
    """(line, new text, description) of the first change that applies to the block."""
    ms = mutants_for(lines, block_lines, src, limit=1)
    return ms[0] if ms else None


# ---- Rust / Go / JavaScript / TypeScript ---------------------------------------------

TEXT_LANGUAGES = frozenset({"rust", "go", "javascript", "typescript", "tsx"})

_CMP_FLIP = {"==": "!=", "!=": "==", "===": "!==", "!==": "===", "<": ">=", ">=": "<", ">": "<=", "<=": ">",
             "&&": "||", "||": "&&"}
_ADD_FLIP = {"+": "-", "-": "+"}
_ONE = frozenset({"integer_literal", "int_literal", "number"})
_TYPE_PARENTS = frozenset({"literal_type", "type_annotation", "type_arguments", "predefined_type"})

# One edit: (line, byte offset in the file, byte offset of the end, replacement, description)
_Edit = tuple[int, int, int, bytes, str]


def _ts_language(lang: str) -> Any | None:
    from .blocks.treesitter import _language, available

    if not available():
        return None
    try:
        return _language(lang)
    except ImportError:
        return None


def _ts_edits(root: Any, want: set[int]) -> list[_Edit]:
    edits: list[_Edit] = []
    stack = [root]
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        t = n.type
        if t == "binary_expression":
            op = n.child_by_field_name("operator")
            if op is None:
                continue
            ln = op.start_point[0] + 1
            if ln not in want:
                continue
            sym = op.type
            if sym in _CMP_FLIP:
                edits.append((ln, op.start_byte, op.end_byte, _CMP_FLIP[sym].encode(), f"{sym} -> {_CMP_FLIP[sym]}"))
            elif sym in _ADD_FLIP:
                right = n.child_by_field_name("right")
                if right is not None and right.type in _ONE and right.text == b"1":
                    edits.append((ln, op.start_byte, op.end_byte, _ADD_FLIP[sym].encode(),
                                  f"{sym} 1 -> {_ADD_FLIP[sym]} 1"))
        elif (t in ("true", "false") and n.is_named) or t == "boolean_literal":
            ln = n.start_point[0] + 1
            parent = n.parent
            if ln not in want or (parent is not None and parent.type in _TYPE_PARENTS):
                continue
            src_lit = n.text.decode()
            if src_lit in ("true", "false"):
                dst = "false" if src_lit == "true" else "true"
                edits.append((ln, n.start_byte, n.end_byte, dst.encode(), f"{src_lit} -> {dst}"))
        elif t in ("if_statement", "if_expression"):
            cond = n.child_by_field_name("condition")
            while cond is not None and cond.type == "parenthesized_expression" and cond.named_child_count == 1:
                cond = cond.named_children[0]
            if cond is None or cond.type != "unary_expression" or len(cond.children) != 2:
                continue
            bang, operand = cond.children
            ln = bang.start_point[0] + 1
            if bang.type == "!" and ln in want and operand.start_point[0] == bang.start_point[0]:
                edits.append((ln, bang.start_byte, operand.start_byte, b"", "!X -> X"))
    edits.sort(key=lambda e: (e[0], e[1]))
    return edits


# Rust-only families used by `kiriwake probe` (not by the fault-injection bench, whose set of
# mutants stays fixed so its runs compare). They reach lines with no operator to flip.
_RUST_DROP = frozenset({"call_expression", "assignment_expression", "compound_assignment_expr",
                        "return_expression", "break_expression", "continue_expression", "try_expression"})
_SWAP_METHOD = {"min": "max", "max": "min"}
EXTENDED = ("Some(..) -> None", "min -> max", "max -> min", "drop statement")


def _is_sleep(expr: Any) -> bool:
    """``thread::sleep(..)`` and the like: dropping one in a polling loop only changes how
    long it waits, which no test should pin down, so the change would be reported as unchecked
    without being a gap."""
    while expr.type == "try_expression" and expr.named_child_count:
        expr = expr.named_children[0]
    if expr.type != "call_expression":
        return False
    fn = expr.child_by_field_name("function")
    name = fn.child_by_field_name("name") if fn is not None and fn.type == "scoped_identifier" else fn
    if fn is not None and fn.type == "field_expression":
        name = fn.child_by_field_name("field")
    return name is not None and name.text == b"sleep"


def _ts_rust_extra(root: Any, want: set[int]) -> list[_Edit]:
    """``Some(x)`` -> ``None``, ``.min(`` <-> ``.max(``, and dropping a one-line statement
    (a call, an assignment, ``return`` / ``break`` / ``continue``, ``f()?``)."""
    edits: list[_Edit] = []
    stack = [root]
    while stack:
        n = stack.pop()
        stack.extend(n.children)
        t = n.type
        ln = n.start_point[0] + 1
        if ln not in want or n.end_point[0] != n.start_point[0]:
            continue
        if t == "call_expression":
            fn = n.child_by_field_name("function")
            if fn is None:
                continue
            if fn.type == "identifier" and fn.text == b"Some":
                edits.append((ln, n.start_byte, n.end_byte, b"None", "Some(..) -> None"))
            elif fn.type == "field_expression":
                field = fn.child_by_field_name("field")
                name = field.text.decode() if field is not None else ""
                if field is not None and name in _SWAP_METHOD:
                    edits.append((ln, field.start_byte, field.end_byte, _SWAP_METHOD[name].encode(),
                                  f"{name} -> {_SWAP_METHOD[name]}"))
        elif (t == "expression_statement" and n.named_child_count == 1
              and n.named_children[0].type in _RUST_DROP and n.text.rstrip().endswith(b";")
              and not _is_sleep(n.named_children[0])):
            edits.append((ln, n.start_byte, n.end_byte, b"", "drop statement"))
    edits.sort(key=lambda e: (e[0], e[1]))
    return edits


def _error_count(root: Any) -> int:
    if not root.has_error:
        return 0
    n = 0
    stack = [root]
    while stack:
        x = stack.pop()
        if x.type == "ERROR" or x.is_missing:
            n += 1
        stack.extend(x.children)
    return n


def _ts_candidates(language: Any, src: str, want: set[int], extra: bool = False) -> dict[int, list[tuple[str, str]]]:
    import tree_sitter as ts

    parser = ts.Parser(language)
    data = src.encode("utf-8")
    tree = parser.parse(data)
    base_errors = _error_count(tree.root_node)
    out: dict[int, list[tuple[str, str]]] = defaultdict(list)
    edits = _ts_edits(tree.root_node, want)
    if extra:  # after the operator flips of the same line
        edits = sorted(edits + _ts_rust_extra(tree.root_node, want), key=lambda e: e[0])
    for ln, lo, hi, rep, desc in edits:
        new = data[:lo] + rep + data[hi:]
        # The mutant must parse: no errors at all, or (in a file the grammar already
        # misreads) no more than the original.
        if _error_count(parser.parse(new).root_node) > base_errors:
            continue
        line_start = data.rfind(b"\n", 0, lo) + 1
        line_end = new.find(b"\n", line_start)
        new_line = new[line_start: len(new) if line_end < 0 else line_end].decode("utf-8")
        out[ln].append((new_line, desc))
    return out


_MASK = {
    "rust": re.compile(r'//[^\n]*|/\*.*?\*/|b?r(#*)".*?"\1|b?"(?:\\.|[^"\\])*"|b?\'(?:\\.|[^\\\'\n])\'', re.S),
    "go": re.compile(r'//[^\n]*|/\*.*?\*/|`[^`]*`|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\\\'\n])+\'', re.S),
    "js": re.compile(r'//[^\n]*|/\*.*?\*/|`(?:\\.|[^`\\])*`|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S),
}

_TEXT_OPS: list[tuple[str, str, str]] = [
    (r" === ", " !== ", "=== -> !=="), (r" !== ", " === ", "!== -> ==="),
    (r" == ", " != ", "== -> !="), (r" != ", " == ", "!= -> =="),
    (r" < ", " >= ", "< -> >="), (r" > ", " <= ", "> -> <="), (r" <= ", " > ", "<= -> >"), (r" >= ", " < ", ">= -> <"),
    (r" && ", " || ", "&& -> ||"), (r" \|\| ", " && ", "|| -> &&"),
    (r"\btrue\b", "false", "true -> false"), (r"\bfalse\b", "true", "false -> true"),
    (r" \+ 1\b(?!\.)", " - 1", "+ 1 -> - 1"), (r" - 1\b(?!\.)", " + 1", "- 1 -> + 1"),
    (r"(?<=\bif \()!(?!=)", "", "!X -> X"), (r"(?<=\bif )!(?!=)", "", "!X -> X"),
]


def _masked(lang: str, src: str) -> str:
    """``src`` with comments and string literals blanked out (same length, newlines kept)."""
    rx = _MASK["js" if lang in ("javascript", "typescript", "tsx") else lang]
    return rx.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), src)


def _text_candidates(lang: str, src: str, want: set[int]) -> dict[int, list[tuple[str, str]]]:
    lines = src.split("\n")
    masked = _masked(lang, src).split("\n")
    out: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for ln in sorted(want):
        if not 0 < ln <= len(lines):
            continue
        text, mtext = lines[ln - 1], masked[ln - 1]
        found: list[tuple[int, str, str]] = []
        for pat, rep, desc in _TEXT_OPS:
            if desc.startswith(("===", "!==")) and lang not in ("javascript", "typescript", "tsx"):
                continue
            for m in re.finditer(pat, mtext):
                found.append((m.start(), text[: m.start()] + rep + text[m.end():], desc))
        for _col, new, desc in sorted(found, key=lambda x: x[0]):
            if new != text:
                out[ln].append((new, desc))
    return out


def line_candidates(lang: str, src: str, want: set[int], extended: bool = False) -> dict[int, list[tuple[str, str]]]:
    """Every single-token mutation of a Rust/Go/JS/TS source, per line: ``(new line, desc)``.

    With tree-sitter installed, each one is known to parse; otherwise it is textual.
    ``extended`` adds the Rust families in ``EXTENDED`` (tree-sitter only), after the
    operator flips of each line.
    """
    if lang not in TEXT_LANGUAGES:
        raise ValueError(f"no textual mutations for {lang!r}")
    language = _ts_language(lang)
    if language is not None:
        return _ts_candidates(language, src, want, extra=extended and lang == "rust")
    return _text_candidates(lang, src, want)


def mutants_for_source(path: str, src: str, block_lines: list[int], limit: int = 2) -> list[Mutant]:
    """Up to ``limit`` mutants on distinct lines of a block, for any supported language.

    Empty when the language (from the file extension) has no mutation support.
    """
    lang = language_of(path)
    lines = src.split("\n")
    if lang == "python":
        return mutants_for(lines, block_lines, src, limit=limit)
    if lang not in TEXT_LANGUAGES:
        return []
    want = {ln for ln in block_lines if 0 < ln <= len(lines)}
    cands = line_candidates(lang, src, want, extended=True)
    # Lines with an operator flip first (as before the extended families), then the rest.
    firsts = [(ln, *cands[ln][0]) for ln in sorted(cands)]
    ordered = ([m for m in firsts if m[2] not in EXTENDED] + [m for m in firsts if m[2] in EXTENDED])
    return ordered[:limit]


def supported(path: str) -> bool:
    lang = language_of(path)
    return lang == "python" or lang in TEXT_LANGUAGES


__all__ = ["EXTENDED", "TEXT_LANGUAGES", "Mutant", "line_candidates", "mutant_for", "mutants_for", "mutants_for_source",
           "supported"]
