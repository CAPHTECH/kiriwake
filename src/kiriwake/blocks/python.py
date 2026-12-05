"""Block builder for Python, using the standard library ``ast`` module."""

from __future__ import annotations

import ast
from typing import cast

from . import Block, PathElem

_TRY: tuple[type[ast.stmt], ...] = (ast.Try, *((ast.TryStar,) if hasattr(ast, "TryStar") else ()))

_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)


def _call_name(n: ast.Call) -> tuple[str, str] | None:
    """(name, qualifier) of a call: ``f()`` -> ("f", ""), ``a.b.f()`` -> ("f", "a.b")."""
    f = n.func
    if isinstance(f, ast.Name):
        return f.id, ""
    if isinstance(f, ast.Attribute):
        parts: list[str] = []
        cur: ast.expr = f.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            qual = ".".join(reversed(parts))
        else:
            try:
                qual = ast.unparse(f.value)
            except Exception:  # pragma: no cover - unparse handles every expression node
                qual = "?"
        return f.attr, qual if len(qual) <= 60 else "?"
    return None


def _imports(tree: ast.AST) -> tuple[dict[str, str], dict[str, str]]:
    """Names bound by absolute imports anywhere in the file: ``import a.b as x`` -> {x: a.b},
    and ``from m import f as g`` -> {g: m}. Relative imports are the project's own."""
    mods: dict[str, str] = {}
    names: dict[str, str] = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.asname:
                    mods[a.asname] = a.name
                else:
                    top = a.name.split(".")[0]
                    mods[top] = top
        elif isinstance(n, ast.ImportFrom) and not n.level and n.module:
            for a in n.names:
                names[a.asname or a.name] = n.module
    return mods, names


def _has_escape(node: ast.AST, in_loop: bool = False) -> bool:
    """True if executing ``node`` can skip the statements that follow it."""
    if isinstance(node, _FUNCS):
        return False
    if isinstance(node, (ast.Return, ast.Raise)):
        return True
    if isinstance(node, (ast.Break, ast.Continue)):
        return not in_loop
    loop = in_loop or isinstance(node, (ast.For, ast.AsyncFor, ast.While))
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.stmt, ast.excepthandler, ast.match_case)) and _has_escape(child, loop):
            return True
    return False


def _always_escapes(stmts: list[ast.stmt]) -> bool:
    """True if running ``stmts`` never falls through to what follows them (every path ends
    in return/raise/break/continue)."""
    for st in stmts:
        if isinstance(st, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
            return True
        if isinstance(st, ast.If) and st.orelse and _always_escapes(st.body) and _always_escapes(st.orelse):
            return True
        if isinstance(st, (ast.With, ast.AsyncWith)) and _always_escapes(st.body):
            return True
    return False


class _Builder:
    def __init__(self, relfile: str, src: str) -> None:
        self.file = relfile
        self.src = src
        self.lines = src.splitlines()
        self.blocks: list[Block] = []
        self.mods: dict[str, str] = {}
        self.from_names: dict[str, str] = {}
        self.classes: set[str] = set()
        self.local_of: dict[str, str] = {}  # nested function -> the function it is defined in

    def seg(self, node: ast.AST | None) -> str:
        if node is None:
            return ""
        ln: int | None = getattr(node, "lineno", None)
        end_ln: int | None = getattr(node, "end_lineno", None)
        col: int | None = getattr(node, "col_offset", None)
        end_col: int | None = getattr(node, "end_col_offset", None)
        if ln is not None and end_ln is not None and col is not None and end_col is not None:
            if ln == end_ln:
                s = self.lines[ln - 1][col:end_col]
            else:
                s = " ".join([self.lines[ln - 1][col:], *self.lines[ln:end_ln - 1], self.lines[end_ln - 1][:end_col]])
        else:
            s = ast.get_source_segment(self.src, node) or ""
        s = " ".join(s.split())
        return s if len(s) <= 80 else s[:77] + "..."

    def new(self, func: str, path: list[PathElem]) -> Block:
        b = Block(self.file, func, [], tuple(path), local_to=self.local_of.get(func, ""))
        self.blocks.append(b)
        return b

    def _qualify(self, name: str, qual: str) -> str:
        root = qual.split(".")[0].split("(")[0]
        if qual and root in self.mods and root.isidentifier():
            return "module:" + self.mods[root] + qual[len(root):]
        if not qual and name in self.from_names:
            return "module:" + self.from_names[name]
        return qual

    def _calls(self, node: ast.AST, block: Block, skip_self: bool = True) -> None:
        stack = [node]
        while stack:
            n = stack.pop()
            if n is not node and isinstance(n, _FUNCS):
                continue
            if isinstance(n, ast.Call):
                nq = _call_name(n)
                if nq:
                    block.calls.append((nq[0], n.lineno, self._qualify(*nq)))
            stack.extend(ast.iter_child_nodes(n))

    def add_simple(self, block: Block, stmt: ast.stmt) -> None:
        block.lines.extend(range(stmt.lineno, (stmt.end_lineno or stmt.lineno) + 1))
        self._calls(stmt, block)

    def add_header(self, block: Block, stmt: ast.stmt, expr: ast.AST | None) -> None:
        block.lines.append(stmt.lineno)
        if expr is not None:
            self._calls(expr, block)

    def process(self, stmts: list[ast.stmt], cur: Block | None, func: str, path: list[PathElem]) -> Block | None:
        for st in stmts:
            if cur is None:
                cur = self.new(func, path)
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qual = f"{func}.{st.name}" if func != "<module>" else st.name
                if func != "<module>" and func not in self.classes:
                    self.local_of[qual] = func
                self.process(st.body, None, qual, [])
                continue
            if isinstance(st, ast.ClassDef):
                qual = f"{func}.{st.name}" if func != "<module>" else st.name
                if func == "<module>":
                    self.classes.add(qual)
                self.process(st.body, cur, qual if func == "<module>" else func, path)
                continue
            if isinstance(st, ast.If):
                self.add_header(cur, st, st.test)
                cond = self.seg(st.test)
                kind = "elif" if self.lines[st.lineno - 1].lstrip().startswith("elif") else "if"
                self.process(st.body, None, func, [*path, PathElem(kind, st.lineno, cond, "true")])
                if st.orelse:
                    self.process(st.orelse, None, func, [*path, PathElem(kind, st.lineno, cond, "false")])
                if _has_escape(st):
                    cur = None
                # a guard clause: the code after it runs only on the branch that falls through
                body_out, else_out = _always_escapes(st.body), bool(st.orelse) and _always_escapes(st.orelse)
                if body_out and not else_out:
                    path = [*path, PathElem(kind, st.lineno, cond, "false")]
                elif else_out and not body_out:
                    path = [*path, PathElem(kind, st.lineno, cond, "true")]
                continue
            if isinstance(st, (ast.For, ast.AsyncFor)):
                self.add_header(cur, st, st.iter)
                t = f"{self.seg(st.target)} in {self.seg(st.iter)}"
                self.process(st.body, None, func, [*path, PathElem("for", st.lineno, t, "body")])
                if st.orelse:
                    self.process(st.orelse, None, func, [*path, PathElem("for", st.lineno, t, "else")])
                if _has_escape(st):
                    cur = None
                continue
            if isinstance(st, ast.While):
                self.add_header(cur, st, st.test)
                cond = self.seg(st.test)
                self.process(st.body, None, func, [*path, PathElem("while", st.lineno, cond, "true")])
                if st.orelse:
                    self.process(st.orelse, None, func, [*path, PathElem("while", st.lineno, cond, "else")])
                if _has_escape(st):
                    cur = None
                continue
            if isinstance(st, (ast.With, ast.AsyncWith)):
                for it in st.items:
                    self.add_header(cur, st, it.context_expr)
                cur = self.process(st.body, cur, func, path)
                continue
            if isinstance(st, _TRY):
                st = cast(ast.Try, st)  # TryStar (3.11+) has the same fields
                cur.lines.append(st.lineno)
                cur = self.process(st.body, cur, func, path)
                for h in st.handlers:
                    self.process(
                        h.body, None, func,
                        [*path, PathElem("except", h.lineno, self.seg(h.type) or "Exception", "raised")],
                    )
                if st.orelse:
                    self.process(st.orelse, None, func, [*path, PathElem("try-else", st.lineno, "", "no exception")])
                if st.finalbody:
                    cur = self.process(st.finalbody, cur, func, path)
                if _has_escape(st) or st.handlers:
                    cur = None
                continue
            if hasattr(ast, "Match") and isinstance(st, ast.Match):
                self.add_header(cur, st, st.subject)
                for case in st.cases:
                    self.process(
                        case.body, None, func,
                        [*path, PathElem("case", case.pattern.lineno, self.seg(case.pattern), "match")],
                    )
                cur = None
                continue
            self.add_simple(cur, st)
            if isinstance(st, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                cur = None
        return cur


def build_blocks(relfile: str, src: str) -> list[Block]:
    tree = ast.parse(src)
    b = _Builder(relfile, src)
    b.mods, b.from_names = _imports(tree)
    b.process(tree.body, None, "<module>", [])
    return [blk for blk in b.blocks if blk.lines]
