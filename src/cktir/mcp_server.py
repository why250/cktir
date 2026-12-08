"""Zero-dependency MCP (Model Context Protocol) JSON-RPC 2.0 stdio server for CktIR."""
from __future__ import annotations

import json
import sys
from typing import Any

from .workbench import WorkbenchKernel

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "cktir_validate",
        "description": "Validate a CktIR circuit file, its cross-file imports, and run static ERC checks.",
        "inputSchema": {
            "type": "object",
            "required": ["file"],
            "properties": {
                "file": {"type": "string"},
                "strict": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "cktir_index",
        "description": "Build a compact 1-line-per-module topological index with bottom-up Merkle hashes and motif tags.",
        "inputSchema": {
            "type": "object",
            "required": ["path"],
            "properties": {"path": {"type": "string"}},
        },
    },
    {
        "name": "cktir_netlist",
        "description": (
            "Compile a validated CktIR design into a target simulator/PDK netlist (spice, sky130, kicad, ltspice). "
            "Pass output_path to write to disk and receive a compact receipt instead of full text."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["file"],
            "properties": {
                "file": {"type": "string"},
                "backend": {"type": "string", "default": "spice"},
                "output_path": {"type": "string"},
            },
        },
    },
    {
        "name": "cktir_svs",
        "description": "Prove Schematic-vs-Schematic equivalence between two CktIR designs via 1-WL graph isomorphism.",
        "inputSchema": {
            "type": "object",
            "required": ["file_a", "file_b"],
            "properties": {
                "file_a": {"type": "string"},
                "file_b": {"type": "string"},
            },
        },
    },
    {
        "name": "cktir_set_device",
        "description": "Guarded AST edit: update device parameters with automatic constraints.match peer sync.",
        "inputSchema": {
            "type": "object",
            "required": ["file", "ref", "updates"],
            "properties": {
                "file": {"type": "string"},
                "ref": {"type": "string"},
                "updates": {"type": "object", "additionalProperties": {"type": "string"}},
                "sync_match": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "cktir_rename_net",
        "description": "Guarded AST edit: rename an internal net across devices, instances, and hints.",
        "inputSchema": {
            "type": "object",
            "required": ["file", "old_net", "new_net"],
            "properties": {
                "file": {"type": "string"},
                "old_net": {"type": "string"},
                "new_net": {"type": "string"},
            },
        },
    },
    {
        "name": "cktir_transact",
        "description": (
            "Atomic, optimistic-locked batch edit transaction (set_device / rename_net) with constraints.match sync, "
            "aggregated validation errors, and optional dry_run diff preview."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["file", "ops"],
            "properties": {
                "file": {"type": "string"},
                "ops": {
                    "type": "array",
                    "items": {"type": "object"},
                },
                "expected_merkle": {"type": "string", "default": ""},
                "dry_run": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "cktir_audit_soa",
        "description": "Audit MOSFET SOA voltage ratings and saturation margins (|Vds| - Vov) against DC OP node voltages.",
        "inputSchema": {
            "type": "object",
            "required": ["file", "dc_op_nodes"],
            "properties": {
                "file": {"type": "string"},
                "dc_op_nodes": {"type": "object", "additionalProperties": {"type": "number"}},
                "pdk": {"type": "string", "default": "sky130"},
            },
        },
    },
    {
        "name": "cktir_render_svg",
        "description": (
            "Compile a CktIR module into a routed analog SVG schematic with layout quality metrics. "
            "Pass output_path to write to disk and receive a compact receipt without inline SVG."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["file"],
            "properties": {
                "file": {"type": "string"},
                "module": {"type": "string", "default": ""},
                "output_path": {"type": "string"},
            },
        },
    },
    {
        "name": "cktir_size_gmid",
        "description": "Compute physics-guided MOSFET width W and finger count nf from target gm/Id, Id, and L.",
        "inputSchema": {
            "type": "object",
            "required": ["kind", "gm_over_id", "id", "l"],
            "properties": {
                "kind": {"type": "string", "enum": ["nmos", "pmos"]},
                "gm_over_id": {"type": "number"},
                "id": {"type": "string"},
                "l": {"type": "string"},
                "pdk": {"type": "string", "default": "sky130"},
            },
        },
    },
]


def _dispatch_tool(name: str, args: dict[str, Any], kernel: WorkbenchKernel) -> dict[str, Any]:
    if name == "cktir_validate":
        return kernel.validate(args["file"], strict=bool(args.get("strict", False)))
    if name == "cktir_index":
        return kernel.index(args["path"])
    if name == "cktir_netlist":
        return kernel.netlist(
            args["file"],
            backend=str(args.get("backend", "spice")),
            output_path=args.get("output_path"),
        )
    if name == "cktir_svs":
        return kernel.svs(args["file_a"], args["file_b"], allow_port_rename=bool(args.get("allow_port_rename", False)))
    if name == "cktir_set_device":
        return kernel.set_device(
            args["file"],
            args["ref"],
            {str(k): str(v) for k, v in (args.get("updates") or {}).items()},
            sync_match=bool(args.get("sync_match", True)),
        )
    if name == "cktir_rename_net":
        return kernel.rename_net(args["file"], args["old_net"], args["new_net"])
    if name == "cktir_transact":
        return kernel.transact(
            args["file"],
            list(args.get("ops") or []),
            expected_merkle=str(args.get("expected_merkle", "")),
            dry_run=bool(args.get("dry_run", False)),
        )
    if name == "cktir_audit_soa":
        return kernel.audit_soa(
            args["file"],
            {str(k): float(v) for k, v in (args.get("dc_op_nodes") or {}).items()},
            pdk=str(args.get("pdk", "sky130")),
            instance_prefix=str(args.get("instance_prefix", "")),
        )
    if name == "cktir_render_svg":
        return kernel.render_svg(
            args["file"],
            module=str(args.get("module", "")),
            output_path=args.get("output_path"),
        )
    if name == "cktir_size_gmid":
        return kernel.size_gmid(
            kind=str(args["kind"]),
            gm_over_id=float(args["gm_over_id"]),
            id_str=str(args["id"]),
            l_str=str(args["l"]),
            pdk=str(args.get("pdk", "sky130")),
        )
    raise KeyError(f"Unknown MCP tool: '{name}'")


def handle_jsonrpc_request(request: dict[str, Any], kernel: WorkbenchKernel | None = None) -> dict[str, Any] | None:
    """Process a single MCP JSON-RPC 2.0 request and return the JSON-RPC response dict."""
    req_id = request.get("id")
    method = str(request.get("method") or "")
    params = request.get("params") or {}
    kern = kernel or WorkbenchKernel()

    if method == "notifications/initialized":
        return None

    try:
        if method == "initialize":
            from . import __version__

            result: Any = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "cktir-mcp", "version": __version__},
            }
        elif method == "tools/list":
            result = {"tools": MCP_TOOLS}
        elif method == "tools/call":
            tool_name = str(params.get("name") or "")
            tool_args = dict(params.get("arguments") or {})
            payload = _dispatch_tool(tool_name, tool_args, kern)
            result = {
                "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
                "isError": False,
            }
        else:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    except Exception as exc:
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32000, "message": str(exc)},
        }


def serve_mcp_stdio(kernel: WorkbenchKernel | None = None) -> int:
    """Run the CktIR MCP JSON-RPC 2.0 server over stdin/stdout (newline-delimited JSON)."""
    kern = kernel or WorkbenchKernel()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req = json.loads(line)
        resp = handle_jsonrpc_request(req, kern)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0
