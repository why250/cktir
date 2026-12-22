"""PR-3 (v5.6.0-c) tests: MCP context tiering (--profile core|full) and payload reduction."""
from __future__ import annotations

import io
import json

import pytest

from cktir import CORE_MCP_TOOL_NAMES, get_mcp_tools, handle_jsonrpc_request, serve_mcp_stdio
from cktir.cli import main as cli_main
from cktir.mcp_server import MCP_TOOLS


def test_mcp_profile_tool_counts_and_payload_reduction() -> None:
    core_tools = get_mcp_tools("core")
    full_tools = get_mcp_tools("full")

    assert len(MCP_TOOLS) == 21
    assert len(CORE_MCP_TOOL_NAMES) == 11
    assert len(core_tools) == 11
    assert len(full_tools) == 21
    assert {t["name"] for t in core_tools} == CORE_MCP_TOOL_NAMES

    core_bytes = len(json.dumps({"tools": core_tools}, separators=(",", ":")).encode("utf-8"))
    full_bytes = len(json.dumps({"tools": full_tools}, separators=(",", ":")).encode("utf-8"))
    assert core_bytes <= 0.45 * full_bytes, f"Expected >= 55% reduction, got {core_bytes}/{full_bytes}"

    with pytest.raises(ValueError, match="Unknown MCP profile"):
        get_mcp_tools("invalid")


def test_handle_jsonrpc_request_defaults_full_and_dispatches_all_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CKTIR_MCP_PROFILE", raising=False)
    req_list = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

    # Direct Python handle_jsonrpc_request defaults to full for backward compatibility
    resp_default = handle_jsonrpc_request(req_list)
    assert resp_default is not None
    assert len(resp_default["result"]["tools"]) == 21

    # Explicit profile="core" returns 11 Ring-1 tools
    resp_core = handle_jsonrpc_request(req_list, profile="core")
    assert resp_core is not None
    assert len(resp_core["result"]["tools"]) == 11

    # Env var CKTIR_MCP_PROFILE=core is honored when profile arg is omitted
    monkeypatch.setenv("CKTIR_MCP_PROFILE", "core")
    resp_env = handle_jsonrpc_request(req_list)
    assert resp_env is not None
    assert len(resp_env["result"]["tools"]) == 11

    # tools/call still dispatches Ring-2/Ring-3 tools regardless of core profile
    resp_call = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "cktir_size_gmid",
                "arguments": {"kind": "nmos", "gm_over_id": 12.0, "id": "50u", "l": "180n", "pdk": "sky130"},
            },
        },
        profile="core",
    )
    assert resp_call is not None
    assert resp_call["result"]["isError"] is False


def test_serve_mcp_stdio_and_cli_default_core_and_accept_full(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CKTIR_MCP_PROFILE", raising=False)
    line = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/list"}) + "\n"

    # Default stdio server uses core (11 tools)
    out_core = io.StringIO()
    monkeypatch.setattr("sys.stdin", io.StringIO(line))
    monkeypatch.setattr("sys.stdout", out_core)
    assert serve_mcp_stdio() == 0
    assert len(json.loads(out_core.getvalue())["result"]["tools"]) == 11

    # CLI `cktir mcp --profile full` lists all 21 tools
    out_full = io.StringIO()
    monkeypatch.setattr("sys.stdin", io.StringIO(line))
    monkeypatch.setattr("sys.stdout", out_full)
    assert cli_main(["mcp", "--profile", "full"]) == 0
    assert len(json.loads(out_full.getvalue())["result"]["tools"]) == 21

    # CLI `cktir mcp` with no flag defaults to core (11 tools)
    out_cli_default = io.StringIO()
    monkeypatch.setattr("sys.stdin", io.StringIO(line))
    monkeypatch.setattr("sys.stdout", out_cli_default)
    assert cli_main(["mcp"]) == 0
    assert len(json.loads(out_cli_default.getvalue())["result"]["tools"]) == 11
