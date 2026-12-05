from __future__ import annotations

import io
import json
from pathlib import Path

from kiriwake.mcp_server import serve
from kiriwake.model import Matrix


def _session(lines: list[dict], root: str) -> list[dict]:  # type: ignore[type-arg]
    inp = io.StringIO("".join(json.dumps(x) + "\n" for x in lines) + "not json\n")
    out = io.StringIO()
    serve(root=root, stdin=inp, stdout=out)
    return [json.loads(x) for x in out.getvalue().splitlines()]


def test_handshake_and_tools(calc_matrix: Matrix, calc_project: Path) -> None:
    calc_matrix.save(str(calc_project / ".kiriwake" / "matrix.json"))
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "kiriwake_metrics", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "kiriwake_localize", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "kiriwake_suggest", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "kiriwake_check", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 8, "method": "bogus/method"},
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
         "params": {"name": "kiriwake_next", "arguments": {"format": "json"}}},
        {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
         "params": {"name": "kiriwake_next", "arguments": {"q": 0.001}}},
    ]
    r = {x.get("id"): x for x in _session(msgs, str(calc_project))}
    assert r[1]["result"]["protocolVersion"] == "2025-06-18"
    names = {t["name"] for t in r[2]["result"]["tools"]}
    assert names == {"kiriwake_collect", "kiriwake_suggest", "kiriwake_check", "kiriwake_localize",
                     "kiriwake_metrics", "kiriwake_next"}
    assert r[3]["result"]["structuredContent"]["tests"] == 3
    assert r[4]["result"]["structuredContent"]["ranking"][0]["block"] == "calc.py:4"
    assert "isError" not in r[5]["result"]
    assert r[6]["result"]["isError"] is True
    assert r[7]["result"]["isError"] is True
    assert r[8]["error"]["code"] == -32601
    assert r[None]["error"]["code"] == -32700
    nxt = r[9]["result"]["structuredContent"]
    assert nxt["schema"] == "kiriwake.next/1" and nxt["state"]["failing"] == 1
    assert nxt["candidates"][0]["block"] == "calc.py:4"
    assert r[10]["result"]["isError"] is True


def test_unknown_protocol_version_falls_back(tmp_path: Path) -> None:
    r = _session([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}}],
                 str(tmp_path))
    assert r[0]["result"]["protocolVersion"] == "2025-11-25"


def test_missing_matrix_is_a_tool_error(tmp_path: Path) -> None:
    r = _session([{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "kiriwake_suggest", "arguments": {}}}], str(tmp_path))
    assert r[0]["result"]["isError"] is True
