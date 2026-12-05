"""MCP server (stdio) so AI coding agents can call kiriwake as tools.

Implements the subset of the Model Context Protocol a tool server needs (initialize,
tools/list, tools/call, ping) with no third-party dependency. Messages are JSON-RPC 2.0,
one per line on stdin/stdout; logs go to stderr.

Register with Claude Code::

    claude mcp add kiriwake -- kiriwake mcp

The intended loop for an agent: ``kiriwake_collect`` (out=before) -> ``kiriwake_suggest``
-> write tests -> ``kiriwake_collect`` (out=after) -> ``kiriwake_check``; and, when tests
fail, ``kiriwake_next`` (which test to run or write next, by information gain) and
``kiriwake_localize`` before editing code.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from collections.abc import Callable
from typing import Any, TextIO

from . import __version__
from .analysis import compare
from .config import ADAPTERS, Config, load_config
from .errors import ConfigError, KiriwakeError
from .i18n import Messages
from .report import check_markdown, localize_markdown, next_markdown, suggestions_markdown
from .service import analysis_for, analysis_from_matrix, changed_files, collect_matrix, next_plan

SUPPORTED_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]

INSTRUCTIONS = (
    "kiriwake finds code that the test suite cannot tell apart when a test fails (blocks always "
    "executed by exactly the same tests) and says what input would separate them. Workflow: "
    "1) kiriwake_collect with out='.kiriwake/before.json'; 2) kiriwake_suggest; 3) write one test per "
    "hint, with expected values taken from the specification, not from current output; "
    "4) kiriwake_collect with out='.kiriwake/after.json'; 5) kiriwake_check before/after and retry "
    "groups that did not split. When tests are failing, narrow the cause before editing code: "
    "kiriwake_next says which existing test to run (pass baseline = a full-suite matrix) or which test "
    "to write next; run or write it, collect again, and repeat until few candidates remain, then read "
    "kiriwake_localize. If the right expected value is unclear, write the test as a metamorphic relation "
    "from the 'relations' field: run the code on an input and on a transformed input and assert the "
    "relation between the two results."
)

_ROOT = {"type": "string", "description": "Project root (default: the server's working directory)."}
_MATRIX = {"type": "string", "description": "Matrix file from kiriwake_collect (default: from config)."}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "kiriwake_collect",
        "title": "Run tests and record per-test coverage",
        "description": "Run the project's tests once and record which lines each test executed. "
                       "Returns the matrix path and summary metrics. Needed before the other tools, "
                       "and again after adding tests.",
        "inputSchema": {"type": "object", "properties": {
            "root": _ROOT,
            "out": {"type": "string", "description": "Where to write the matrix, e.g. .kiriwake/before.json"},
            "adapter": {"type": "string", "enum": list(ADAPTERS)},
            "source": {"type": "array", "items": {"type": "string"}, "description": "What to measure"},
            "test_args": {"type": "array", "items": {"type": "string"},
                          "description": "Extra test-runner arguments, e.g. a test path"},
            "merge": {"type": "string", "description": "Add this run to this matrix instead of replacing it: "
                      "with test_args naming only the new tests, re-collecting after adding tests is fast. "
                      "Check stale_sources in the result: if the code changed, collect everything again."},
        }, "additionalProperties": False},
    },
    {
        "name": "kiriwake_suggest",
        "title": "Groups to split, with hints",
        "description": "List groups of code blocks that are always executed by the same tests (so a "
                       "failure cannot tell them apart), largest first, each with the code, its branch "
                       "path, and the input condition that would run one block but not the other.",
        "inputSchema": {"type": "object", "properties": {
            "root": _ROOT, "matrix": _MATRIX,
            "top": {"type": "integer", "minimum": 1, "default": 5},
            "files": {"type": "array", "items": {"type": "string"},
                      "description": "Only groups touching these files (relative to root)"},
            "changed_since": {"type": "string", "description": "Only groups in files changed since this git ref"},
            "failing": {"type": "boolean", "default": False,
                        "description": "Only groups run by failing tests, most suspicious first"},
            "format": {"type": "string", "enum": ["markdown", "json"], "default": "markdown"},
        }, "additionalProperties": False},
    },
    {
        "name": "kiriwake_check",
        "title": "Did the new tests split the groups?",
        "description": "Compare a matrix taken before adding tests with one taken after. Reports which "
                       "groups were split and any new groups. Both must be taken on the same source code.",
        "inputSchema": {"type": "object", "properties": {
            "root": _ROOT, "before": {"type": "string"}, "after": {"type": "string"},
        }, "required": ["before", "after"], "additionalProperties": False},
    },
    {
        "name": "kiriwake_localize",
        "title": "Most suspicious code for failing tests",
        "description": "Rank code blocks by Ochiai suspiciousness for the failing tests in the matrix, "
                       "with the size of each block's group (how many blocks the tests cannot tell apart "
                       "from it).",
        "inputSchema": {"type": "object", "properties": {
            "root": _ROOT, "matrix": _MATRIX, "top": {"type": "integer", "minimum": 1, "default": 10},
        }, "additionalProperties": False},
    },
    {
        "name": "kiriwake_next",
        "title": "After a failure: the next test to run or write",
        "description": "For a matrix with failing tests: how uncertain the fault location still is (bits, "
                       "effective number of candidate blocks), existing tests not yet run ranked by "
                       "expected information gain (needs `baseline`, a matrix of a fuller run), and tests "
                       "to write that would split the suspect group, each with an input hint and "
                       "metamorphic relations to use when the expected value is unknown. With run=K, runs "
                       "the best existing test K times (re-planning each time) and adds it to the matrix.",
        "inputSchema": {"type": "object", "properties": {
            "root": _ROOT, "matrix": _MATRIX,
            "baseline": {"type": "string", "description": "Matrix of a fuller run whose unrun tests are candidates"},
            "run": {"type": "integer", "minimum": 0, "default": 0},
            "top": {"type": "integer", "minimum": 1, "default": 5},
            "q": {"type": "number", "default": 0.5, "description": "P(test fails | it runs the faulty block)"},
            "eps": {"type": "number", "default": 0.002, "description": "P(test fails | it does not)"},
            "format": {"type": "string", "enum": ["markdown", "json"], "default": "markdown"},
        }, "additionalProperties": False},
    },
    {
        "name": "kiriwake_metrics",
        "title": "Diagnosability metrics",
        "description": "Number and size of indistinguishable groups, and DDU, for a matrix.",
        "inputSchema": {"type": "object", "properties": {"root": _ROOT, "matrix": _MATRIX},
                        "additionalProperties": False},
    },
]


class Server:
    def __init__(self, root: str | None = None, lang: str | None = None) -> None:
        self.root = os.path.abspath(root or os.getcwd())
        self.lang = lang
        self.handlers: dict[str, Callable[[dict[str, Any]], tuple[str, Any]]] = {
            "kiriwake_collect": self.t_collect, "kiriwake_suggest": self.t_suggest,
            "kiriwake_check": self.t_check, "kiriwake_localize": self.t_localize,
            "kiriwake_metrics": self.t_metrics, "kiriwake_next": self.t_next,
        }

    def cfg(self, args: dict[str, Any]) -> Config:
        root = args.get("root") or self.root
        root = root if os.path.isabs(root) else os.path.join(self.root, root)
        cfg = load_config(root)
        if self.lang:
            cfg.lang = self.lang
        return cfg

    @staticmethod
    def _path(cfg: Config, p: str | None) -> str | None:
        if not p:
            return None
        return p if os.path.isabs(p) else os.path.join(cfg.root, p)

    # ---- tools ----------------------------------------------------------
    def t_collect(self, args: dict[str, Any]) -> tuple[str, Any]:
        cfg = self.cfg(args)
        if args.get("adapter"):
            cfg.adapter = args["adapter"]
        if args.get("source"):
            cfg.source = list(args["source"])
        if args.get("test_args"):
            cfg.test_args = list(args["test_args"])
        merge = self._path(cfg, args["merge"]) if args.get("merge") else None
        path, m = collect_matrix(cfg, self._path(cfg, args.get("out")) if args.get("out") else None,
                                 verbose=False, merge=merge)
        an = analysis_from_matrix(cfg, m)
        data: dict[str, Any] = {"matrix": os.path.relpath(path, cfg.root), "outcomes": m.counts(),
                                "metrics": an.metrics(), "warnings": an.warnings}
        if merge:
            data["merged_tests"] = m.meta.get("merged_tests")
            data["stale_sources"] = m.meta.get("stale_sources")
        return json.dumps(data, ensure_ascii=False, indent=1), data

    def t_suggest(self, args: dict[str, Any]) -> tuple[str, Any]:
        cfg = self.cfg(args)
        an = analysis_for(cfg, self._path(cfg, args.get("matrix")), cfg.lang)
        files = list(args.get("files") or [])
        if args.get("changed_since"):
            files += changed_files(cfg.root, args["changed_since"])
        s = an.suggest(top=int(args.get("top", 5)), files=files if (args.get("files") or args.get("changed_since"))
                       else None, failing_only=bool(args.get("failing")))
        if args.get("format") == "json":
            return json.dumps(s, ensure_ascii=False, indent=1), s
        return suggestions_markdown(s, an.msg), s

    def t_check(self, args: dict[str, Any]) -> tuple[str, Any]:
        cfg = self.cfg(args)
        b = analysis_for(cfg, self._path(cfg, args["before"]), cfg.lang)
        a = analysis_for(cfg, self._path(cfg, args["after"]), cfg.lang)
        c = compare(b, a)
        return check_markdown(c, b.msg), c

    def t_localize(self, args: dict[str, Any]) -> tuple[str, Any]:
        cfg = self.cfg(args)
        an = analysis_for(cfg, self._path(cfg, args.get("matrix")), cfg.lang)
        r = an.localize(int(args.get("top", 10)))
        return localize_markdown(r, an.msg), r

    def t_next(self, args: dict[str, Any]) -> tuple[str, Any]:
        cfg = self.cfg(args)
        q, eps = float(args.get("q", 0.5)), float(args.get("eps", 0.002))
        if not (0 < eps < q < 1):
            raise ConfigError("need 0 < eps < q < 1")
        r = next_plan(cfg, self._path(cfg, args.get("matrix")), self._path(cfg, args.get("baseline")), q, eps,
                      int(args.get("top", 5)), int(args.get("run", 0)))
        r["matrix"] = os.path.relpath(r["matrix"], cfg.root)
        if args.get("format") == "json":
            return json.dumps(r, ensure_ascii=False, indent=1), r
        return next_markdown(r, Messages(cfg.lang)), r

    def t_metrics(self, args: dict[str, Any]) -> tuple[str, Any]:
        cfg = self.cfg(args)
        met = analysis_for(cfg, self._path(cfg, args.get("matrix")), cfg.lang).metrics()
        return json.dumps(met, indent=1), met

    # ---- protocol -------------------------------------------------------
    def handle(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        mid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if mid is None:  # notification
            return None
        try:
            if method == "initialize":
                want = params.get("protocolVersion")
                ver = want if want in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
                result: Any = {"protocolVersion": ver, "capabilities": {"tools": {"listChanged": False}},
                               "serverInfo": {"name": "kiriwake", "version": __version__},
                               "instructions": INSTRUCTIONS}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                result = self.call(params.get("name", ""), params.get("arguments") or {})
            else:
                err = {"code": -32601, "message": f"method not found: {method}"}
                return {"jsonrpc": "2.0", "id": mid, "error": err}
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        h = self.handlers.get(name)
        if h is None:
            return {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}
        try:
            text, data = h(args)
        except KiriwakeError as e:
            return {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}
        except KeyError as e:
            return {"content": [{"type": "text", "text": f"error: missing argument {e}"}], "isError": True}
        out: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
        if isinstance(data, dict):
            out["structuredContent"] = data
        return out


def serve(root: str | None = None, lang: str | None = None, stdin: TextIO | None = None,
          stdout: TextIO | None = None) -> int:
    srv = Server(root, lang)
    inp = stdin or sys.stdin
    out = stdout or sys.stdout
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            resp: Any = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            if isinstance(msg, list):
                resp = [r for r in (srv.handle(m) for m in msg) if r is not None] or None
            else:
                resp = srv.handle(msg)
        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()
    return 0
