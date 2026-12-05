"""Block builder for C-like languages (JavaScript, TypeScript, Go, Rust) on top of tree-sitter.

One generic walker; each language contributes a table of node type names. Adding a
language means adding a ``Spec`` and a grammar loader, not a new walker.

Requires the ``treesitter`` extra: ``pip install 'kiriwake[treesitter]'``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from typing import Any

from . import Block, Builder, PathElem


@dataclass(frozen=True)
class Spec:
    functions: frozenset[str]           # nodes that start a new function scope
    blocks: frozenset[str]              # `{ ... }` and statement lists: walk their statements
    if_: frozenset[str]
    else_clause: frozenset[str]         # wrapper around the `else` branch (JS); empty for Go
    loops: frozenset[str]               # for / while (body may run zero times)
    do_loops: frozenset[str]            # body always runs once
    switch: frozenset[str]
    case: frozenset[str]
    default_case: frozenset[str]
    select: frozenset[str]
    try_: frozenset[str]
    catch: frozenset[str]
    finally_: frozenset[str]
    returns: frozenset[str]             # return / throw / goto: leave the function
    breaks: frozenset[str]              # break / continue
    calls: frozenset[str]
    classes: frozenset[str]
    passthrough: frozenset[str]         # export / labeled statements: walk the inner statement
    skip: frozenset[str]                # comments, imports, type-only declarations
    escape_calls: frozenset[str] = frozenset()  # e.g. Go's panic()
    # Expression-oriented languages (Rust): statements that wrap an expression, and
    # declarations whose value may be an `if`/`match` to walk as control flow.
    expr_stmt: frozenset[str] = frozenset()
    let_decl: frozenset[str] = frozenset()
    arm: frozenset[str] = frozenset()             # match arm: fields `pattern` and `value`
    test_attrs: frozenset[str] = frozenset()      # attributes that mark test-only code


def _fs(*xs: str) -> frozenset[str]:
    return frozenset(xs)


_JS = Spec(
    functions=_fs("function_declaration", "function_expression", "function", "arrow_function",
                  "method_definition", "generator_function_declaration", "generator_function"),
    blocks=_fs("statement_block", "class_body"),
    if_=_fs("if_statement"),
    else_clause=_fs("else_clause"),
    loops=_fs("for_statement", "for_in_statement", "while_statement"),
    do_loops=_fs("do_statement"),
    switch=_fs("switch_statement"),
    case=_fs("switch_case"),
    default_case=_fs("switch_default"),
    select=_fs(),
    try_=_fs("try_statement"),
    catch=_fs("catch_clause"),
    finally_=_fs("finally_clause"),
    returns=_fs("return_statement", "throw_statement"),
    breaks=_fs("break_statement", "continue_statement"),
    calls=_fs("call_expression", "new_expression"),
    classes=_fs("class_declaration", "class", "abstract_class_declaration"),
    passthrough=_fs("export_statement", "labeled_statement"),
    skip=_fs("comment", "import_statement", "empty_statement", "type_alias_declaration",
             "interface_declaration", "enum_declaration", "ambient_declaration", "function_signature",
             "abstract_method_signature", "method_signature", "hash_bang_line"),
)

_GO = Spec(
    functions=_fs("function_declaration", "method_declaration", "func_literal"),
    blocks=_fs("block", "statement_list"),
    if_=_fs("if_statement"),
    else_clause=_fs(),
    loops=_fs("for_statement"),
    do_loops=_fs(),
    switch=_fs("expression_switch_statement", "type_switch_statement"),
    case=_fs("expression_case", "type_case"),
    default_case=_fs("default_case"),
    select=_fs("select_statement"),
    try_=_fs(),
    catch=_fs(),
    finally_=_fs(),
    returns=_fs("return_statement", "goto_statement"),
    breaks=_fs("break_statement", "continue_statement"),
    calls=_fs("call_expression"),
    classes=_fs(),
    passthrough=_fs("labeled_statement"),
    skip=_fs("comment", "package_clause", "import_declaration", "type_declaration", "empty_statement"),
    escape_calls=_fs("panic", "Exit", "Fatal", "Fatalf", "Fatalln", "Panic", "Panicf"),
)


_RUST = Spec(
    functions=_fs("function_item", "closure_expression"),
    blocks=_fs("block", "declaration_list"),
    if_=_fs("if_expression"),
    else_clause=_fs("else_clause"),
    loops=_fs("for_expression", "while_expression"),
    do_loops=_fs("loop_expression"),
    switch=_fs("match_expression"),
    case=_fs("match_arm"),
    default_case=_fs(),
    select=_fs(),
    try_=_fs(),
    catch=_fs(),
    finally_=_fs(),
    returns=_fs("return_expression"),
    breaks=_fs("break_expression", "continue_expression"),
    calls=_fs("call_expression", "macro_invocation"),
    classes=_fs("impl_item", "trait_item", "mod_item"),
    passthrough=_fs(),
    skip=_fs("line_comment", "block_comment", "use_declaration", "attribute_item", "inner_attribute_item",
             "struct_item", "enum_item", "union_item", "type_item", "const_item", "static_item",
             "extern_crate_declaration", "macro_definition", "function_signature_item",
             "associated_type", "empty_statement", "foreign_mod_item"),
    escape_calls=_fs("panic", "unreachable", "todo", "unimplemented", "exit", "abort"),
    expr_stmt=_fs("expression_statement"),
    let_decl=_fs("let_declaration"),
    arm=_fs("match_arm"),
    test_attrs=_fs("test", "cfg(test)", "tokio::test", "rstest"),
)


@cache
def _language(name: str) -> Any:
    import tree_sitter as ts

    if name == "javascript":
        import tree_sitter_javascript as m

        return ts.Language(m.language())
    if name in ("typescript", "tsx"):
        import tree_sitter_typescript as t

        return ts.Language(t.language_tsx() if name == "tsx" else t.language_typescript())
    if name == "go":
        import tree_sitter_go as g

        return ts.Language(g.language())
    if name == "rust":
        import tree_sitter_rust as r

        return ts.Language(r.language())
    raise ValueError(name)


SPECS = {"javascript": _JS, "typescript": _JS, "tsx": _JS, "go": _GO, "rust": _RUST}
_CONTROL = ("if_", "loops", "do_loops", "switch", "blocks")


class _Walker:
    def __init__(self, relfile: str, src: bytes, spec: Spec) -> None:
        self.file = relfile
        self.src = src
        self.s = spec
        self.blocks: list[Block] = []

    # ---- helpers --------------------------------------------------------
    def text(self, n: Any, limit: int = 80) -> str:
        t = " ".join(self.src[n.start_byte:n.end_byte].decode("utf-8", "replace").split())
        return t if len(t) <= limit else t[: limit - 3] + "..."

    def header_text(self, st: Any, body: Any) -> str:
        """Source between the loop keyword and its body, e.g. ``const x of xs``."""
        end = body.start_byte if body is not None else st.end_byte
        t = " ".join(self.src[st.start_byte:end].decode("utf-8", "replace").split())
        for kw in ("for", "while"):
            if t.startswith(kw):
                t = t[len(kw):].strip()
                break
        if t.startswith("(") and t.endswith(")"):
            t = t[1:-1].strip()
        return t if len(t) <= 80 else t[:77] + "..."

    @staticmethod
    def line(n: Any) -> int:
        return int(n.start_point[0]) + 1

    def stmts(self, n: Any) -> list[Any]:
        """Statements inside a block-like node (or the node itself if it is a statement)."""
        if n is None:
            return []
        if n.type in self.s.blocks:
            out: list[Any] = []
            for c in n.named_children:
                if c.type in self.s.blocks and c.type == "statement_list":
                    out.extend(self.stmts(c))
                elif c.type not in self.s.skip:
                    out.append(c)
            return out
        if n.type in self.s.else_clause:
            return [c for c in n.named_children if c.type not in self.s.skip]
        return [n]

    def case_stmts(self, case: Any) -> list[Any]:
        out: list[Any] = []
        for c in case.named_children:
            if case.child_by_field_name("value") is not None and c.id == case.child_by_field_name("value").id:
                continue
            if c.type in ("expression_list", "communication_case"):
                continue
            if c.type == "statement_list":
                out.extend(self.stmts(c))
            elif c.type not in self.s.skip and c.type not in ("type_identifier",):
                out.append(c)
        # JS: switch_case has field `value` and the rest are statements; Go: statement_list
        return [c for c in out if c.is_named]

    def func_name(self, n: Any, outer: str) -> str:
        name = n.child_by_field_name("name")
        if name is None:
            p = n.parent
            if p is not None and p.type in ("variable_declarator", "pair", "assignment_expression",
                                             "public_field_definition", "field_definition", "let_declaration"):
                k = (p.child_by_field_name("name") or p.child_by_field_name("key") or p.child_by_field_name("left")
                     or p.child_by_field_name("pattern"))
                if k is not None:
                    name = k
        base = self.text(name, 60) if name is not None else f"<anonymous@L{self.line(n)}>"
        if n.type == "method_declaration":
            recv = n.child_by_field_name("receiver")
            if recv is not None:
                tid = [d for d in _walk(recv) if d.type == "type_identifier"]
                if tid:
                    base = f"{self.text(tid[0])}.{base}"
        return base if outer == "<module>" else f"{outer}.{base}"

    def call_name(self, call: Any) -> str | None:
        f = (call.child_by_field_name("function") or call.child_by_field_name("constructor")
             or call.child_by_field_name("macro"))
        if f is None:
            return None
        if f.type in ("identifier", "field_identifier", "property_identifier", "type_identifier"):
            return self.text(f)
        for fld in ("property", "field", "name"):
            p = f.child_by_field_name(fld)
            if p is not None:
                return self.text(p)
        return None

    def call_qualifier(self, call: Any) -> str:
        """What the call is made on (``obj`` in ``obj.f()``, ``pkg`` in ``pkg.F()``), or ""."""
        f = (call.child_by_field_name("function") or call.child_by_field_name("constructor")
             or call.child_by_field_name("macro"))
        if f is None:
            return ""
        for fld in ("object", "operand", "value", "path"):
            p = f.child_by_field_name(fld)
            if p is not None:
                return self.text(p, 60)
        return ""

    def is_test_only(self, n: Any) -> bool:
        """Rust: `#[test] fn`, `#[cfg(test)] mod`, and `mod tests` are test code, not code under test."""
        if not self.s.test_attrs:
            return False
        if n.type == "mod_item":
            name = n.child_by_field_name("name")
            if name is not None and self.text(name) in ("tests", "test"):
                return True
        prev = n.prev_named_sibling
        while prev is not None and prev.type == "attribute_item":
            inner = self.text(prev, 200).removeprefix("#[").removesuffix("]").replace(" ", "")
            if inner in self.s.test_attrs or inner.endswith("::test"):
                return True
            prev = prev.prev_named_sibling
        return False

    def is_control(self, n: Any) -> bool:
        return any(n.type in getattr(self.s, k) for k in _CONTROL)

    def nested_functions(self, n: Any) -> list[Any]:
        """Function nodes inside ``n``, not descending into them."""
        out: list[Any] = []
        stack = list(n.named_children)
        while stack:
            c = stack.pop()
            if c.type in self.s.functions or c.type in self.s.classes:
                out.append(c)
                continue
            stack.extend(c.named_children)
        return out

    def has_escape(self, n: Any, in_loop: bool = False) -> bool:
        s = self.s
        if n.type in s.functions or n.type in s.classes:
            return False
        if n.type in s.returns:
            return True
        if n.type in s.breaks:
            return not in_loop
        if n.type in s.calls and self.call_name(n) in s.escape_calls:
            return True
        loop = in_loop or n.type in s.loops or n.type in s.do_loops or n.type in s.switch or n.type in s.select
        return any(self.has_escape(c, loop) for c in n.named_children)

    def always_escapes(self, stmts: list[Any]) -> bool:
        """True if running ``stmts`` never falls through to what follows them."""
        s = self.s
        for st in stmts:
            if (st.type in s.expr_stmt or st.type == "expression_statement") and st.named_child_count == 1:
                st = st.named_children[0]
            if st.type in s.returns or st.type in s.breaks:
                return True
            if st.type in s.calls and self.call_name(st) in s.escape_calls:
                return True
            if st.type in s.blocks and self.always_escapes(self.stmts(st)):
                return True
            if st.type in s.if_:
                alt = st.child_by_field_name("alternative")
                if alt is not None and self.always_escapes(self.stmts(st.child_by_field_name("consequence"))) \
                        and self.always_escapes(self.stmts(alt)):
                    return True
        return False

    # ---- building -------------------------------------------------------
    def new(self, func: str, path: list[PathElem]) -> Block:
        b = Block(self.file, func, [], tuple(path))
        self.blocks.append(b)
        return b

    def add_calls(self, n: Any, block: Block) -> None:
        stack = [n]
        while stack:
            c = stack.pop()
            if c is not n and (c.type in self.s.functions or c.type in self.s.classes):
                continue
            if c.type in self.s.calls:
                name = self.call_name(c)
                if name:
                    block.calls.append((name, self.line(c), self.call_qualifier(c)))
            stack.extend(c.named_children)

    def add_simple(self, block: Block, n: Any, func: str) -> None:
        lines = set(range(self.line(n), int(n.end_point[0]) + 2))
        for f in self.nested_functions(n):
            self.function(f, func)
            # drop the inner lines of the nested body; its first/last line may hold outer code
            lines -= set(range(self.line(f) + 1, int(f.end_point[0]) + 1))
        block.lines.extend(sorted(lines))
        self.add_calls(n, block)

    def add_header(self, block: Block, n: Any, *exprs: Any, func: str) -> None:
        block.lines.append(self.line(n))
        for e in exprs:
            if e is not None:
                for f in self.nested_functions(e):
                    self.function(f, func)
                self.add_calls(e, block)

    def function(self, n: Any, outer: str) -> None:
        if self.is_test_only(n):
            return
        if n.type in self.s.classes:
            body = n.child_by_field_name("body")
            name = n.child_by_field_name("name") or n.child_by_field_name("type")
            qual = self.text(name) if name is not None else f"<class@L{self.line(n)}>"
            qual = qual if outer == "<module>" else f"{outer}.{qual}"
            if body is not None:
                for m in body.named_children:
                    if m.type in self.s.functions or m.type in self.s.classes:
                        self.function(m, qual)
                    elif m.type not in self.s.skip:
                        for f in self.nested_functions(m):
                            self.function(f, qual)
            return
        qual = self.func_name(n, outer)
        body = n.child_by_field_name("body")
        if body is None:
            return
        if body.type in self.s.blocks:
            self.process(self.stmts(body), None, qual, [])
        else:  # arrow function with an expression body
            b = self.new(qual, [])
            self.add_simple(b, body, qual)

    def process(self, stmts: list[Any], cur: Block | None, func: str, path: list[PathElem]) -> Block | None:
        s = self.s
        for st in stmts:
            t = st.type
            if t in s.skip:
                continue
            if (t in s.functions and t != "arrow_function") or t in s.classes:
                self.function(st, func)
                continue
            if t in s.passthrough:
                inner = st.child_by_field_name("declaration") or st.child_by_field_name("body")
                if inner is None:
                    labels = ("statement_identifier", "label_name", "identifier")
                    inner = next((c for c in reversed(st.named_children) if c.type not in labels), None)
                if inner is not None and inner.id != st.id:
                    cur = self.process([inner], cur, func, path)
                elif cur is not None or (cur := self.new(func, path)):
                    self.add_simple(cur, st, func)
                continue
            if t in s.blocks:
                cur = self.process(self.stmts(st), cur, func, path)
                continue
            if t in s.expr_stmt and st.named_child_count == 1 and self.is_control(st.named_children[0]):
                cur = self.process([st.named_children[0]], cur, func, path)
                continue
            if t in s.let_decl:
                val = st.child_by_field_name("value")
                if val is not None and self.is_control(val) and val.type not in s.blocks:
                    if cur is None:
                        cur = self.new(func, path)
                    cur.lines.append(self.line(st))
                    cur = self.process([val], cur, func, path)
                    if cur is not None and int(st.end_point[0]) + 1 != self.line(st):
                        cur.lines.append(int(st.end_point[0]) + 1)  # the `};` line
                    continue
            if cur is None:
                cur = self.new(func, path)
            if t in s.if_:
                cond = st.child_by_field_name("condition")
                self.add_header(cur, st, st.child_by_field_name("initializer"), cond, func=func)
                ctext = self.text(cond) if cond is not None else ""
                if ctext.startswith("(") and ctext.endswith(")"):
                    ctext = ctext[1:-1].strip()
                p = st.parent
                kind = "elif" if p is not None and (p.type in s.else_clause or (
                    p.type in s.if_ and p.child_by_field_name("alternative") is not None
                    and p.child_by_field_name("alternative").id == st.id)) else "if"
                self.process(self.stmts(st.child_by_field_name("consequence")), None, func,
                             [*path, PathElem(kind, self.line(st), ctext, "true")])
                alt = st.child_by_field_name("alternative")
                if alt is not None:
                    self.process(self.stmts(alt), None, func, [*path, PathElem(kind, self.line(st), ctext, "false")])
                if self.has_escape(st):
                    cur = None
                # a guard clause: the code after it runs only on the branch that falls through
                body_out = self.always_escapes(self.stmts(st.child_by_field_name("consequence")))
                else_out = alt is not None and self.always_escapes(self.stmts(alt))
                if body_out and not else_out:
                    path = [*path, PathElem(kind, self.line(st), ctext, "false")]
                elif else_out and not body_out:
                    path = [*path, PathElem(kind, self.line(st), ctext, "true")]
                continue
            if t in s.loops:
                body = st.child_by_field_name("body")
                head = [c for c in st.named_children if body is None or c.id != body.id]
                self.add_header(cur, st, *head, func=func)
                desc = self.header_text(st, body)
                kind = "while" if "while" in t else "for"
                branch = "true" if kind == "while" else "body"
                self.process(self.stmts(st.child_by_field_name("body")), None, func,
                             [*path, PathElem(kind, self.line(st), desc, branch)])
                if self.has_escape(st):
                    cur = None
                continue
            if t in s.do_loops:
                cur.lines.append(self.line(st))
                cur = self.process(self.stmts(st.child_by_field_name("body")), cur, func, path) or self.new(func, path)
                cond = st.child_by_field_name("condition")
                if cond is not None:
                    self.add_header(cur, cond, cond, func=func)
                if self.has_escape(st):
                    cur = None
                continue
            if t in s.switch or t in s.select:
                subj = st.child_by_field_name("value") or st.child_by_field_name("condition")
                self.add_header(cur, st, subj, func=func)
                body = st.child_by_field_name("body") or st
                for case in body.named_children:
                    if case.type in s.arm:
                        pat = case.child_by_field_name("pattern")
                        label = self.text(pat) if pat is not None else ""
                        kind = "default" if label == "_" else "case"
                        val = case.child_by_field_name("value")
                        arm_path = [*path, PathElem(kind, self.line(case), label if kind == "case" else "", "match")]
                        if val is not None and val.type in s.blocks:
                            self.process(self.stmts(val), None, func, arm_path)
                        elif val is not None:
                            arm_block = self.new(func, arm_path)
                            if self.is_control(val):
                                self.process([val], arm_block, func, arm_path)
                            else:
                                self.add_simple(arm_block, val, func)
                        continue
                    if case.type in s.default_case:
                        kind, label = "default", ""
                    elif case.type in s.case or case.type == "communication_case":
                        v = case.child_by_field_name("value") or case.child_by_field_name("communication")
                        kind = "select" if t in s.select else "case"
                        label = self.text(v) if v is not None else ""
                    else:
                        continue
                    self.process(self.case_stmts(case), None, func,
                                 [*path, PathElem(kind, self.line(case), label, "match")])
                if self.has_escape(st):
                    cur = None
                continue
            if t in s.try_:
                cur.lines.append(self.line(st))
                cur = self.process(self.stmts(st.child_by_field_name("body")), cur, func, path)
                handler = st.child_by_field_name("handler")
                if handler is not None:
                    param = handler.child_by_field_name("parameter")
                    self.process(self.stmts(handler.child_by_field_name("body")), None, func,
                                 [*path, PathElem("except", self.line(handler),
                                                  self.text(param) if param is not None else "error", "raised")])
                fin = st.child_by_field_name("finalizer")
                if fin is not None:
                    cur = self.process(self.stmts(fin.child_by_field_name("body")), cur or self.new(func, path),
                                       func, path)
                if handler is not None or self.has_escape(st):
                    cur = None
                continue
            self.add_simple(cur, st, func)
            if t in s.returns or t in s.breaks or self.has_escape(st):
                cur = None
        return cur


def _walk(n: Any) -> list[Any]:
    out = [n]
    for c in n.named_children:
        out.extend(_walk(c))
    return out


def available() -> bool:
    try:
        import tree_sitter  # noqa: F401
    except ImportError:
        return False
    return True


def builder(lang: str) -> Builder | None:
    if not available():
        return None
    try:
        language = _language(lang)
    except ImportError:
        return None
    spec = SPECS[lang]

    def build(relfile: str, src: str) -> list[Block]:
        import tree_sitter as ts

        data = src.encode("utf-8")
        tree = ts.Parser(language).parse(data)
        w = _Walker(relfile, data, spec)
        w.process([c for c in tree.root_node.named_children], None, "<module>", [])
        # A line belongs to one block only. Outer blocks are created first, so an inline
        # callback on the same line as its enclosing statement stays with that statement
        # (line coverage cannot tell them apart anyway).
        claimed: set[int] = set()
        for b in w.blocks:
            b.lines = sorted(set(b.lines) - claimed)
            claimed.update(b.lines)
        return [b for b in w.blocks if b.lines]

    fn: Callable[[str, str], list[Block]] = build
    return fn
