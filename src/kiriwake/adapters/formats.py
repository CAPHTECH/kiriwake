"""Readers for coverage formats produced by other toolchains.

Each reader returns ``{path: (covered_lines, executable_lines)}``.
"""

from __future__ import annotations

import os

Coverage = dict[str, tuple[set[int], set[int]]]


def read_lcov(path: str, base: str) -> Coverage:
    """LCOV tracefile (``SF:``/``DA:`` records). Produced by c8, nyc, istanbul, grcov,
    lcov/gcov, JaCoCo-to-lcov converters, Dart, Elixir's excoveralls, and many more."""
    out: Coverage = {}
    cur: str | None = None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if line.startswith("SF:"):
                p = line[3:]
                cur = p if os.path.isabs(p) else os.path.normpath(os.path.join(base, p))
                out.setdefault(cur, (set(), set()))
            elif line.startswith("DA:") and cur is not None:
                parts = line[3:].split(",")
                try:
                    ln, hits = int(parts[0]), int(float(parts[1]))
                except (ValueError, IndexError):
                    continue
                cov, exe = out[cur]
                exe.add(ln)
                if hits > 0:
                    cov.add(ln)
            elif line == "end_of_record":
                cur = None
    return out


def read_gocover(path: str, modules: dict[str, str]) -> Coverage:
    """Go cover profile (``go test -coverprofile``). ``modules`` maps module import
    paths to their directories, to turn ``example.com/m/pkg/f.go`` into a file path.

    A profile block spans from just after a ``{`` to a ``}``; a line counts only if the
    block covers real code on it, so the header line of an ``if`` is attributed to the
    enclosing block, not to the branch body.
    """
    out: Coverage = {}
    src_cache: dict[str, list[str]] = {}
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("mode:"):
                continue
            try:
                loc, _nstmt, count = line.rsplit(" ", 2)
                fname, span = loc.rsplit(":", 1)
                start, end = span.split(",")
                sl, sc = (int(x) for x in start.split("."))
                el, ec = (int(x) for x in end.split("."))
                hits = int(count)
            except ValueError:
                continue
            file = _go_file(fname, modules)
            if file not in src_cache:
                try:
                    with open(file, encoding="utf-8", errors="replace") as sf:
                        src_cache[file] = sf.read().splitlines()
                except OSError:
                    src_cache[file] = []
            src = src_cache[file]
            lines = set(range(sl, el + 1))
            if src:
                if 0 < sl <= len(src):
                    first = src[sl - 1]
                    indent = len(first) - len(first.lstrip())
                    if sc - 1 > indent:
                        lines.discard(sl)
                if 0 < el <= len(src) and el != sl and src[el - 1][: max(ec - 1, 0)].strip() in ("", "}"):
                    lines.discard(el)
            cov, exe = out.setdefault(file, (set(), set()))
            exe.update(lines)
            if hits > 0:
                cov.update(lines)
    return out


def _go_file(fname: str, modules: dict[str, str]) -> str:
    if os.path.isabs(fname):
        return fname
    best = ""
    for mod in modules:
        if (fname == mod or fname.startswith(mod + "/")) and len(mod) > len(best):
            best = mod
    if best:
        return os.path.join(modules[best], fname[len(best):].lstrip("/"))
    return fname
