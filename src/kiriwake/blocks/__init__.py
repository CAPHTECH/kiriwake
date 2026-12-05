"""Cut source files into control-equivalent blocks.

A *block* is a maximal set of statements that always execute together, as far as the
static structure shows: same function, same chain of enclosing branches, no early exit
(return/raise/throw/break/continue) between them. Two blocks with the same test set are
therefore separable *in principle* by some input; statements inside one block are not.

Each block carries its *control path*: the branch decisions from function entry down to
the block. The suggestion engine negates elements of the path to describe "an input that
reaches A but not B".

Builders are registered per file extension. Python uses the standard ``ast`` module;
JavaScript, TypeScript, Go and Rust use tree-sitter (the ``treesitter`` extra). Files with no
builder fall back to line runs (see ``lines.py``), and suggestions for them are marked
as unverified.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field

# Normalised branch kinds, shared by all languages:
#   if / elif      condition; branch "true" or "false"
#   for / while    loop; branch "body" (iterated) or "else" (Python loop-else)
#   do             do-while body (always runs once)
#   except         handler; branch "raised"
#   try-else       Python try/else; branch "no exception"
#   case / default switch/match arm; branch "match"
#   select         Go select arm; branch "match"
#   ternary        conditional expression, only when a builder splits on it


@dataclass(frozen=True)
class PathElem:
    kind: str
    line: int
    text: str
    branch: str

    def describe(self) -> str:
        head = f"{self.kind} {self.text}".strip()
        return f"L{self.line} `{head}` -> {self.branch}"


@dataclass
class Block:
    file: str
    func: str
    lines: list[int]
    path: tuple[PathElem, ...]
    # (callee name, line, qualifier). The qualifier is what the call was made on: "" for a
    # bare name, the receiver text (``self``, ``obj.attr``), or ``module:NAME`` when the
    # builder resolved it to an imported module (``json.load``, or ``load`` from
    # ``from json import load``). Analysis uses it to drop calls into other libraries.
    calls: list[tuple[str, int, str]] = field(default_factory=list)
    exact: bool = True  # False for line-run fallback blocks: separability not verified
    # set when the function is defined inside another function: only that function (or
    # code nested in it) can call it by name
    local_to: str = ""

    @property
    def first(self) -> int:
        return min(self.lines)

    @property
    def id(self) -> str:
        return f"{self.file}:{self.first}"

    def span(self) -> str:
        lo, hi = min(self.lines), max(self.lines)
        return f"{lo}" if lo == hi else f"{lo}-{hi}"


Builder = Callable[[str, str], list[Block]]  # (relfile, source) -> blocks

_REGISTRY: dict[str, tuple[str, Callable[[], Builder | None]]] = {}


def register(exts: list[str], language: str, loader: Callable[[], Builder | None]) -> None:
    for e in exts:
        _REGISTRY[e] = (language, loader)


def language_of(path: str) -> str | None:
    ent = _REGISTRY.get(os.path.splitext(path)[1].lower())
    return ent[0] if ent else None


def builder_for(path: str) -> Builder | None:
    """Return the block builder for this file, or None if none is available (unknown
    language, or the optional parser is not installed)."""
    ent = _REGISTRY.get(os.path.splitext(path)[1].lower())
    if not ent:
        return None
    return ent[1]()


def _python() -> Builder | None:
    from .python import build_blocks

    return build_blocks


def _ts(lang: str) -> Callable[[], Builder | None]:
    def load() -> Builder | None:
        from .treesitter import builder

        return builder(lang)

    return load


register([".py", ".pyw"], "python", _python)
register([".js", ".mjs", ".cjs", ".jsx"], "javascript", _ts("javascript"))
register([".ts", ".mts", ".cts"], "typescript", _ts("typescript"))
register([".tsx"], "tsx", _ts("tsx"))
register([".go"], "go", _ts("go"))
register([".rs"], "rust", _ts("rust"))

__all__ = ["Block", "Builder", "PathElem", "builder_for", "language_of", "register"]
