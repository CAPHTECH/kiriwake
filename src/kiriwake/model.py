"""The per-test coverage matrix: the one data format every adapter produces.

Format ``kiriwake.matrix/1`` (JSON)::

    {
      "schema": "kiriwake.matrix/1",
      "tool": {"name": "kiriwake", "version": "0.1.0"},
      "adapter": "pytest",
      "root": "/abs/path/of/project",          # paths below are relative to this
      "created_at": "2026-12-04T03:00:00Z",
      "tests": [{"id": "tests/test_a.py::test_x", "outcome": "passed"}, ...],
      "files": {
        "pkg/mod.py": {
          "lines": {"12": [0, 3], "13": [0, 3]},  # line -> indices into "tests"
          "executable": [12, 13, 15]                # optional: lines that could run
        }
      }
    }

Outcomes are ``passed``, ``failed``, ``error`` (setup/collection failure) and
``skipped``. Only ``passed`` and ``failed`` tests take part in the analysis.

Anyone can produce this file from any language or tool, which is how kiriwake
supports test frameworks it has no built-in adapter for (see docs/matrix-format.md).
"""

from __future__ import annotations

import datetime as _dt
import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .errors import MatrixFormatError

SCHEMA = "kiriwake.matrix/1"
OUTCOMES = ("passed", "failed", "error", "skipped")


@dataclass
class TestResult:
    id: str
    outcome: str
    duration: float | None = None
    # where a failing test's exception passed through the measured code, innermost last
    # ("file:line", relative to root); None when unknown
    trace: list[str] | None = None

    __test__ = False  # not a pytest test class


@dataclass
class FileCoverage:
    lines: dict[int, set[int]] = field(default_factory=dict)
    executable: set[int] = field(default_factory=set)


class Matrix:
    """Which tests executed which lines, and how each test ended."""

    def __init__(
        self,
        root: str,
        adapter: str = "unknown",
        tests: list[TestResult] | None = None,
        files: dict[str, FileCoverage] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        self.root = os.path.abspath(root)
        self.adapter = adapter
        self.tests: list[TestResult] = tests or []
        self.files: dict[str, FileCoverage] = files or {}
        self.meta: dict[str, Any] = meta or {}
        self._index = {t.id: i for i, t in enumerate(self.tests)}

    # ---- building -------------------------------------------------------
    def add_test(
        self,
        test_id: str,
        outcome: str,
        covered: Mapping[str, Iterable[int]] | None = None,
        duration: float | None = None,
        trace: list[str] | None = None,
    ) -> int:
        """Record one test. ``covered`` maps file paths (absolute or relative to
        root) to the lines that test executed. Re-adding a test id replaces its outcome
        and adds coverage (useful when a framework reports a test in several phases)."""
        if outcome not in OUTCOMES:
            raise MatrixFormatError(f"unknown outcome {outcome!r} for test {test_id!r}")
        idx = self._index.get(test_id)
        if idx is None:
            idx = len(self.tests)
            self.tests.append(TestResult(test_id, outcome, duration, trace))
            self._index[test_id] = idx
        else:
            self.tests[idx].outcome = outcome
            if trace is not None or outcome != "failed":
                self.tests[idx].trace = trace
        for path, lines in (covered or {}).items():
            fc = self.files.setdefault(self.relpath(path), FileCoverage())
            for ln in lines:
                fc.lines.setdefault(int(ln), set()).add(idx)
        return idx

    def add_executable(self, path: str, lines: Iterable[int]) -> None:
        self.files.setdefault(self.relpath(path), FileCoverage()).executable.update(int(x) for x in lines)

    def merge(self, other: Matrix, ids: Iterable[str] | None = None) -> list[str]:
        """Add tests from ``other`` (all, or just ``ids``), replacing same-id results.
        Returns the ids that were added."""
        want = set(ids) if ids is not None else None
        per_test: dict[int, dict[str, list[int]]] = {}
        for rel, fc in other.files.items():
            for ln, idxs in fc.lines.items():
                for i in idxs:
                    per_test.setdefault(i, {}).setdefault(rel, []).append(ln)
            self.files.setdefault(rel, FileCoverage()).executable.update(fc.executable)
        added = []
        for i, t in enumerate(other.tests):
            if want is not None and t.id not in want:
                continue
            old = self._index.get(t.id)
            if old is not None:  # replace, not add: drop the old coverage of this test
                for fc in self.files.values():
                    for s in fc.lines.values():
                        s.discard(old)
            covered = {os.path.join(other.root, rel): lines for rel, lines in per_test.get(i, {}).items()}
            self.add_test(t.id, t.outcome, covered, t.duration, t.trace)
            added.append(t.id)
        return added

    def relpath(self, path: str) -> str:
        p = path
        if os.path.isabs(p):
            rel = os.path.relpath(p, self.root)
            if rel.startswith(".."):  # symlinked roots: compare real paths
                real = os.path.relpath(os.path.realpath(p), os.path.realpath(self.root))
                if not real.startswith(".."):
                    rel = real
            p = rel
        return os.path.normpath(p).replace(os.sep, "/")

    # ---- reading --------------------------------------------------------
    def test_ids(self, outcomes: Iterable[str] = ("passed", "failed")) -> list[str]:
        keep = set(outcomes)
        return [t.id for t in self.tests if t.outcome in keep]

    def outcome(self, test_id: str) -> str | None:
        i = self._index.get(test_id)
        return None if i is None else self.tests[i].outcome

    def tests_at(self, file: str, line: int) -> set[str]:
        fc = self.files.get(file)
        if not fc:
            return set()
        return {self.tests[i].id for i in fc.lines.get(line, ())}

    def counts(self) -> dict[str, int]:
        out = dict.fromkeys(OUTCOMES, 0)
        for t in self.tests:
            out[t.outcome] += 1
        return out

    # ---- (de)serialisation ---------------------------------------------
    def to_json(self) -> dict[str, Any]:
        from . import __version__

        files: dict[str, Any] = {}
        for f in sorted(self.files):
            fc = self.files[f]
            entry: dict[str, Any] = {
                "lines": {str(ln): sorted(ts) for ln, ts in sorted(fc.lines.items()) if ts}
            }
            if fc.executable:
                entry["executable"] = sorted(fc.executable)
            files[f] = entry
        tests = []
        for t in self.tests:
            d: dict[str, Any] = {"id": t.id, "outcome": t.outcome}
            if t.duration is not None:
                d["duration"] = round(t.duration, 4)
            if t.trace:
                d["trace"] = t.trace
            tests.append(d)
        return {
            "schema": SCHEMA,
            "tool": {"name": "kiriwake", "version": __version__},
            "adapter": self.adapter,
            "root": self.root,
            "created_at": self.meta.get("created_at")
            or _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "meta": {k: v for k, v in self.meta.items() if k != "created_at"},
            "tests": tests,
            "files": files,
        }

    def save(self, path: str) -> None:
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        tmp = f"{path}.tmp{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.to_json(), fh, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)

    @classmethod
    def from_json(cls, raw: Any, source: str = "<data>") -> Matrix:
        if not isinstance(raw, dict):
            raise MatrixFormatError(f"{source}: not a kiriwake matrix (top level is not an object)")
        if "schema" not in raw and "outcomes" in raw and "files" in raw:
            return cls._from_prototype(raw)
        schema = raw.get("schema")
        if schema != SCHEMA:
            raise MatrixFormatError(
                f"{source}: unsupported schema {schema!r} (expected {SCHEMA!r})",
                hint="re-run `kiriwake collect` with this version of kiriwake",
            )
        try:
            tests = [
                TestResult(str(t["id"]), str(t["outcome"]), t.get("duration"),
                           [str(x) for x in t["trace"]] if t.get("trace") else None)
                for t in raw["tests"]
            ]
            for t in tests:
                if t.outcome not in OUTCOMES:
                    raise MatrixFormatError(f"{source}: unknown outcome {t.outcome!r} for {t.id!r}")
            files: dict[str, FileCoverage] = {}
            n = len(tests)
            for f, entry in raw["files"].items():
                lines: dict[int, set[int]] = {}
                for ln, idxs in entry.get("lines", {}).items():
                    s = {int(i) for i in idxs}
                    if any(i < 0 or i >= n for i in s):
                        raise MatrixFormatError(f"{source}: {f}:{ln} refers to a test index out of range")
                    lines[int(ln)] = s
                files[str(f)] = FileCoverage(lines, {int(x) for x in entry.get("executable", [])})
            meta = dict(raw.get("meta") or {})
            if raw.get("created_at"):
                meta["created_at"] = raw["created_at"]
            return cls(str(raw.get("root") or "."), str(raw.get("adapter", "unknown")), tests, files, meta)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise MatrixFormatError(f"{source}: malformed matrix ({e.__class__.__name__}: {e})") from e

    @classmethod
    def _from_prototype(cls, raw: dict[str, Any]) -> Matrix:
        """Read the prototype's format: {"files": {abs: {line: [test ids]}}, "outcomes": {...}}."""
        files = raw["files"]
        root = os.path.commonpath(list(files)) if files else "."
        if os.path.isfile(root):
            root = os.path.dirname(root)
        m = cls(root, adapter="pytest")
        for tid, oc in raw["outcomes"].items():
            m.add_test(tid, oc if oc in OUTCOMES else "error")
        for f, lines in files.items():
            for ln, tids in lines.items():
                for tid in tids:
                    if tid not in m._index:
                        m.add_test(tid, "passed")
                    m.add_test(tid, m.outcome(tid) or "passed", {f: [int(ln)]})
        return m

    @classmethod
    def load(cls, path: str) -> Matrix:
        try:
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
        except FileNotFoundError as e:
            raise MatrixFormatError(
                f"matrix file not found: {path}", hint="create one with `kiriwake collect`"
            ) from e
        except json.JSONDecodeError as e:
            raise MatrixFormatError(f"{path}: not valid JSON ({e})") from e
        return cls.from_json(raw, path)
