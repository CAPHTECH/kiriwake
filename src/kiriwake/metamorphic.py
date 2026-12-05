"""Metamorphic relations (MRs): how to test code whose exact expected value you don't know.

A metamorphic test runs the code twice, on an input and on a transformed input, and checks
a relation between the two results ("reordering the cart does not change the total"). It
needs no hand-computed expected value, so it is the way to write a split test for code
whose right answer is unclear. A broken relation is an ordinary failing test, so it feeds
the same matrix as any other test.

This module proposes relations from the code itself: the branch conditions on a block's
path (thresholds, literal comparisons, flags, loops) and calls in its lines (min/max/clamp,
multiplication by a rate). Each proposal says which blocks of an ambiguity group the
follow-up run would execute differently (``separates``), so a relation that holds for
some blocks and not others is also a split test.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from .blocks import Block, PathElem
from .i18n import Messages

_NUM = r"-?\d[\d_]*(?:\.\d+)?"
_CMP = re.compile(rf"([A-Za-z_][\w.\[\]()]*?)\s*(>=|<=|>|<)\s*({_NUM})\b")
_CMP_REV = re.compile(rf"({_NUM})\s*(>=|<=|>|<)\s*([A-Za-z_][\w.\[\]()]*)")
_EQ_LIT = re.compile(r"""([A-Za-z_][\w.\[\]()]*?)\s*(==|!=|===|!==)\s*("[^"]*"|'[^']*'|-?\d+)""")
_IN_SET = re.compile(r"""([A-Za-z_][\w.\[\]()]*?)\s+(not\s+in|in)\s+([A-Za-z_][\w.]*|\(.*?\)|\[.*?\]|\{.*?\})""")
_FLAG = re.compile(r"^(?:!|not\s+)?\s*[A-Za-z_][\w.]*$")
_LOOP_IN = re.compile(r"^(?:\w+\s*,\s*)?(?P<var>[\w\s,()]+?)\s+(?:in|of)\s+&?(?:mut\s+)?(?P<coll>.+?)\s*$")
_LOOP_RANGE = re.compile(r"(?:(?P<var>[\w\s,]+?)\s*:?=\s*)?range\s+(?P<coll>.+)$")
_CAP_CALL = re.compile(r"\b(min|max|clamp|Min|Max|Clamp|minimum|maximum)\s*\(|\.(min|max|clamp)\(")
_RATE = re.compile(r"[*]\s*(?:[A-Z][A-Z0-9_]*|0?\.\d+|\d+\s*/\s*100)\b|/\s*100\b")


def _loop_parts(e: PathElem) -> tuple[str, str] | None:
    t = e.text.strip().rstrip("{").strip()
    if t.startswith("(") and t.endswith(")"):
        t = t[1:-1]
    m = _LOOP_RANGE.search(t)
    if m:
        var = (m.group("var") or "").split(",")[-1].strip() or "_"
        return var, m.group("coll").strip()
    m = _LOOP_IN.match(re.sub(r"^(const|let|var)\s+", "", t))
    if m:
        return m.group("var").strip(), m.group("coll").strip()
    return None


class _Finder:
    def __init__(self, src: dict[str, list[str]], msg: Messages) -> None:
        self.src = src
        self.m = msg
        self.out: list[dict[str, Any]] = []
        self.seen: set[tuple[str, str, int]] = set()

    def add(self, kind: str, b: Block, at: int, cue: str, separates: Iterable[str], **kw: Any) -> None:
        key = (kind, b.file, at)
        if key in self.seen:
            return
        self.seen.add(key)
        self.out.append({
            "kind": kind, "at": f"{b.file}:{at}", "cue": cue,
            "transform": self.m(f"mr.{kind}.transform", **kw),
            "relation": self.m(f"mr.{kind}.relation", **kw),
            "why": self.m(f"mr.{kind}.why", **kw),
            "separates": sorted(set(separates)),
        })

    def line(self, b: Block, ln: int) -> str:
        lines = self.src.get(b.file, [])
        return lines[ln - 1].strip() if 0 < ln <= len(lines) else ""


def _under(e: PathElem, blocks: Iterable[Block]) -> list[str]:
    """Blocks whose path goes through ``e`` (same line and branch)."""
    return [b.id for b in blocks if any(p.line == e.line and p.branch == e.branch and p.kind == e.kind
                                        for p in b.path)]


def relations(blocks: list[Block], src: dict[str, list[str]], msg: Messages, limit: int = 4,
              focus: Iterable[Block] = ()) -> list[dict[str, Any]]:
    """Metamorphic relations for testing ``blocks`` (an ambiguity group, or a pair to split).

    ``focus``: blocks whose own path conditions are tried first (e.g. the block a split test
    should reach). Relations that run some of ``blocks`` but not all come first, since
    those also split the group.
    """
    f = _Finder(src, msg)
    focus = list(focus)
    fids = {b.id for b in focus}
    ordered = focus + [b for b in blocks if b.id not in fids]
    for b in ordered:
        for e in reversed(b.path):  # innermost condition first
            _from_condition(f, b, e, blocks)
        for ln in sorted(b.lines):
            code = f.line(b, ln)
            if _CAP_CALL.search(code):
                f.add("cap", b, ln, code, [b.id], expr=code.rstrip(";{"), line=ln)
            elif _RATE.search(code) and not code.startswith(("const ", "static ", "#", "//")):
                f.add("scale", b, ln, code, [b.id], expr=code.rstrip(";{"), line=ln)
    ids = {b.id for b in blocks}

    def score(r: dict[str, Any]) -> tuple[int, int]:
        sep = set(r["separates"]) & ids
        splits = 0 if (sep and sep != ids) or len(ids) == 1 else 1
        return splits, ["boundary", "cap", "swap", "flag", "irrelevant", "permute", "scale"].index(r["kind"])

    return sorted(f.out, key=score)[:limit]


def _from_condition(f: _Finder, b: Block, e: PathElem, group: list[Block]) -> None:
    text = e.text.strip()
    if e.kind in ("for", "while") or (e.kind == "loop"):
        parts = _loop_parts(e)
        if parts is None:
            return
        var, coll = parts
        f.add("permute", b, e.line, text, [], coll=coll, line=e.line)
        inner = [p for blk in group for p in blk.path if p.line > e.line and p.kind in ("if", "elif", "case")
                 and blk.func == b.func]
        if inner:
            p = inner[0]
            f.add("irrelevant", b, e.line, text, _under(p, group), coll=coll, cond=p.text or "default",
                  cline=p.line, line=e.line)
        return
    if e.kind in ("case", "default"):
        val = text or "default"
        f.add("swap", b, e.line, f"case {val}", _under(e, group), expr=f"L{e.line} match", lit=val,
              line=e.line)
        return
    if e.kind not in ("if", "elif"):
        return
    m = _CMP.search(text)
    rev = None if m else _CMP_REV.search(text)
    if m or rev:
        var, k = (m.group(1), m.group(3)) if m else (rev.group(3), rev.group(1))  # type: ignore[union-attr]
        k = k.replace("_", "")
        sep = _under(e, group)
        cap = any(re.search(rf"\b{re.escape(var.split('.')[-1])}\s*=\s*{re.escape(k)}\b", f.line(x, ln))
                  for x in group if x.id in sep for ln in x.lines)
        if cap:
            f.add("cap", b, e.line, text, sep, expr=var, line=e.line, k=k)
        else:
            f.add("boundary", b, e.line, text, sep, expr=var, k=k, cond=text, line=e.line)
        return
    m2 = _EQ_LIT.search(text)
    if m2:
        f.add("swap", b, e.line, text, _under(e, group), expr=m2.group(1), lit=m2.group(3), line=e.line)
        return
    m3 = _IN_SET.search(text)
    if m3:
        f.add("swap", b, e.line, text, _under(e, group), expr=m3.group(1), lit=m3.group(3), line=e.line)
        return
    if _FLAG.match(text):
        flag = re.sub(r"^(!|not\s+)", "", text).strip()
        f.add("flag", b, e.line, text, _under(e, group), flag=flag, line=e.line)


__all__ = ["relations"]
