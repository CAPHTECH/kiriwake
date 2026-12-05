"""Fallback for languages with no block builder: runs of adjacent executable lines that
the current tests execute identically.

This cannot tell whether two runs are separable in principle, so blocks built here are
marked ``exact=False`` and suggestions for them say so.
"""

from __future__ import annotations

from collections.abc import Mapping

from . import Block


def line_runs(relfile: str, cover: Mapping[int, frozenset[str]], executable: set[int]) -> list[Block]:
    lines = sorted(set(cover) | executable)
    blocks: list[Block] = []
    cur: Block | None = None
    prev_ts: frozenset[str] | None = None
    prev_ln = -10
    for ln in lines:
        ts = cover.get(ln, frozenset())
        if cur is None or ts != prev_ts:
            cur = Block(relfile, "?", [], (), exact=False)
            blocks.append(cur)
        cur.lines.append(ln)
        prev_ts, prev_ln = ts, ln
    del prev_ln
    return blocks
