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
                "solver": {"type": "string", "enum": ["grid", "sa", "milp"], "default": "grid"},
                "compiler": {"type": "string", "default": "default"},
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
    {
        "name": "cktir_sim",
        "description": "Run a progressive SPICE simulation (dry-run/short/full) and return compact receipt.",
        "inputSchema": {
            "type": "object",
            "required": ["file"],
            "properties": {
                "file": {"type": "string"},
                "mode": {"type": "string", "enum": ["dry-run", "short", "full"], "default": "full"},
                "simulator": {"type": "string", "default": "ngspice"},
                "backend": {"type": "string", "default": "spice"},
                "temp_c": {"type": "number"},
                "uic": {"type": "boolean", "default": False},
                "pex_path": {"type": "string"},
                "pex_subckt": {"type": "string", "default": ""},
                "work_dir": {"type": "string"},
            },
        },
    },
    {
        "name": "cktir_sim_batch",
        "description": "Run parallel multi-corner PVT simulations and return a compact summary receipt.",
        "inputSchema": {
            "type": "object",
            "required": ["file", "corners"],
            "properties": {
                "file": {"type": "string"},
                "corners": {"type": "array", "items": {"type": "object"}},
                "mode": {"type": "string", "enum": ["dry-run", "short", "full"], "default": "full"},
                "simulator": {"type": "string", "default": "ngspice"},
                "max_workers": {"type": "integer", "default": 4},
                "timeout_sec": {"type": "number", "default": 60.0},
            },
        },
    },
    {
        "name": "cktir_char_pdk",
        "description": "Extract and cache a real ngspice gm/Id LUT for an open PDK.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pdk": {"type": "string", "default": "sky130"},
                "corner": {"type": "string", "default": "tt"},
                "temp_c": {"type": "number", "default": 27.0},
                "l_grid": {"type": "array", "items": {"type": "string"}},
                "simulator": {"type": "string", "default": "ngspice"},
            },
        },
    },
    {
        "name": "cktir_measure_adc",
        "description": "Compute pure-stdlib Radix-2 FFT dynamic ADC metrics (ENOB, SNDR, SFDR, SNR, THD) from a transient .raw file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_file": {"type": "string"},
                "signal_node": {"type": "string"},
                "clk_node": {"type": "string", "default": ""},
                "fs_hz": {"type": "number", "default": 1.0},
                "window": {"type": "string", "enum": ["hann", "rect"], "default": "hann"},
                "specs": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["raw_file", "signal_node"],
        },
    },
    {
        "name": "cktir_size_loop",
        "description": "Run a closed-loop gm/Id sizing step: compute W from PDK LUT, patch IR (with @match sync), validate, and optionally simulate.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string"},
                "ref": {"type": "string"},
                "kind": {"type": "string", "enum": ["nmos", "pmos"], "default": "nmos"},
                "gm_over_id": {"type": "number", "default": 12.0},
                "id": {"type": "string", "default": "50u"},
                "l": {"type": "string", "default": "180n"},
                "pdk": {"type": "string", "default": "sky130"},
                "sync_match": {"type": "boolean", "default": True},
                "run_sim": {"type": "boolean", "default": False},
                "work_dir": {"type": "string"},
            },
            "required": ["file", "ref"],
        },
    },
    {
        "name": "cktir_monte_carlo",
        "description": "Run seeded parallel Monte Carlo simulations with Gaussian parameter spreads and statistical yield summary.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string"},
                "spreads": {"type": "array", "items": {"type": "object"}},
                "n_runs": {"type": "integer", "default": 10},
                "seed": {"type": "integer", "default": 42},
                "out_node": {"type": "string", "default": ""},
                "in_node": {"type": "string", "default": ""},
                "dc_node": {"type": "string", "default": ""},
                "specs": {"type": "array", "items": {"type": "object"}},
                "simulator": {"type": "string", "default": "ngspice"},
                "work_dir": {"type": "string"},
            },
            "required": ["file", "spreads"],
        },
    },
    {
        "name": "cktir_optimize_specs",
        "description": "Run a closed-loop single- or multi-parameter search (transact_edits -> ngspice -> measure -> @spec) using grid, coordinate descent, or Nelder-Mead.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string"},
                "param_name": {"type": "string"},
                "lo": {"type": "number"},
                "hi": {"type": "number"},
                "param_specs": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "lo": {"type": "number"},
                            "hi": {"type": "number"},
                            "log_space": {"type": "boolean", "default": True},
                            "rel_step": {"type": "number", "default": 0.25},
                        },
                        "required": ["name", "lo", "hi"],
                    },
                },
                "method": {"type": "string", "enum": ["grid", "coordinate", "nelder_mead"], "default": "coordinate"},
                "max_evals": {"type": "integer", "default": 24},
                "out_node": {"type": "string"},
                "in_node": {"type": "string", "default": ""},
                "specs": {"type": "array", "items": {"type": "object"}},
                "max_iters": {"type": "integer", "default": 6},
                "log_space": {"type": "boolean", "default": True},
                "work_dir": {"type": "string"},
                "corners": {"type": "array", "items": {"type": "object"}},
                "mc_spreads": {"type": "array", "items": {"type": "object"}},
                "mc_runs": {"type": "integer", "default": 0},
                "min_yield_pct": {"type": "number", "default": 0.0},
                "pareto": {"type": "boolean", "default": False},
            },
            "required": ["file", "out_node", "specs"],
        },
    },
    {
        "name": "cktir_sim_pex",
        "description": "Bind an extracted RC parasitic PEX SPICE netlist into a CktIR testbench and compute a Pre-Layout vs. Post-Layout delta report with FrozenRunSnapshot(track=process_exact_pex).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string"},
                "pex_path": {"type": "string"},
                "out_node": {"type": "string"},
                "in_node": {"type": "string", "default": ""},
                "kind": {"type": "string", "enum": ["ac", "tran", "adc"], "default": "ac"},
                "pex_subckt": {"type": "string", "default": ""},
                "simulator": {"type": "string", "default": "ngspice"},
                "pdk": {"type": "string", "default": "sky130"},
                "specs": {"type": "array", "items": {"type": "object"}},
                "work_dir": {"type": "string"},
            },
            "required": ["file", "pex_path", "out_node"],
        },
    },
    {
        "name": "cktir_export_constraints",
        "description": "Export physical layout constraints (ALIGN .const.json, KLayout manifest, or Netgen LVS comparison bundle).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file": {"type": "string"},
                "format": {"type": "string", "enum": ["align", "klayout", "netgen"], "default": "align"},
                "module": {"type": "string", "default": ""},
                "output_path": {"type": "string"},
            },
            "required": ["file"],
        },
    },
    {
        "name": "cktir_measure",
        "description": "Extract AC, transient step (SR/settling/overshoot), noise (uV_rms/spot), or PSRR/CMRR metrics from a SPICE .raw file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_file": {"type": "string"},
                "kind": {"type": "string", "enum": ["ac", "tran", "noise", "psrr", "cmrr"], "default": "ac"},
                "out_node": {"type": "string", "default": ""},
                "in_node": {"type": "string", "default": ""},
                "settle_tol": {"type": "number", "default": 0.01},
                "step_time": {"type": "number", "default": 0.0},
                "spot_freq_hz": {"type": "number"},
                "gain_db": {"type": "number", "default": 0.0},
                "f_band_hz": {"type": "number", "default": 1000000.0},
                "specs": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["raw_file"],
        },
    },
    {
        "name": "cktir_bench",
        "description": "Run the standardized CktIR v3.0 benchmark evaluation harness (Pass@k, Hard Gates, SVS).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "suite": {"type": "string", "enum": ["analog_ip", "sar_adc", "external_pdk", "all"], "default": "analog_ip"},
                "k": {"type": "integer", "default": 1},
                "solver": {"type": "string", "enum": ["grid", "sa", "milp"], "default": "grid"},
            },
        },
    },
    {
        "name": "cktir_catalog",
        "description": "Query the compact Merkle-hashed verified subcircuit skill catalog (< 500 tokens).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "motif": {"type": "string", "default": ""},
                "suite": {"type": "string", "default": ""},
                "limit": {"type": "integer", "default": 8},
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
            solver=str(args.get("solver", "grid")),
            compiler=str(args.get("compiler", "default")),
        )
    if name == "cktir_size_gmid":
        return kernel.size_gmid(
            kind=str(args["kind"]),
            gm_over_id=float(args["gm_over_id"]),
            id_str=str(args["id"]),
            l_str=str(args["l"]),
            pdk=str(args.get("pdk", "sky130")),
        )
    if name == "cktir_sim":
        return kernel.sim(
            args["file"],
            mode=str(args.get("mode", "full")),
            simulator=str(args.get("simulator", "ngspice")),
            backend=str(args.get("backend", "spice")),
            temp_c=float(args["temp_c"]) if "temp_c" in args else None,
            uic=bool(args.get("uic", False)),
            pex_path=args.get("pex_path"),
            pex_subckt=str(args.get("pex_subckt", "")),
            work_dir=args.get("work_dir"),
        )
    if name == "cktir_sim_batch":
        return kernel.sim_batch(
            args["file"],
            list(args.get("corners") or []),
            mode=str(args.get("mode", "full")),
            simulator=str(args.get("simulator", "ngspice")),
            max_workers=int(args.get("max_workers", 4)),
            timeout_sec=float(args.get("timeout_sec", 60.0)),
        )
    if name == "cktir_char_pdk":
        return kernel.char_pdk(
            pdk=str(args.get("pdk", "sky130")),
            corner=str(args.get("corner", "tt")),
            temp_c=float(args.get("temp_c", 27.0)),
            vbs_v=float(args.get("vbs_v", 0.0)),
            l_grid=tuple(args.get("l_grid") or ("180n", "360n", "500n")),
            pdk_root=args.get("pdk_root"),
            simulator=str(args.get("simulator", "ngspice")),
        )
    if name == "cktir_measure":
        return kernel.measure(
            args["raw_file"],
            out_node=str(args.get("out_node", "")),
            in_node=str(args.get("in_node", "")),
            kind=str(args.get("kind", "ac")),
            settle_tol=float(args.get("settle_tol", 0.01)),
            step_time=float(args.get("step_time", 0.0)),
            spot_freq_hz=float(args["spot_freq_hz"]) if "spot_freq_hz" in args else None,
            gain_db=float(args.get("gain_db", 0.0)),
            f_band_hz=float(args.get("f_band_hz", 1e6)),
            specs=args.get("specs"),
        )
    if name == "cktir_measure_adc":
        return kernel.measure_adc(
            args["raw_file"],
            signal_node=str(args["signal_node"]),
            clk_node=str(args.get("clk_node", "")),
            fs_hz=float(args.get("fs_hz", 1.0)),
            window=str(args.get("window", "hann")),
            specs=args.get("specs"),
        )
    if name == "cktir_size_loop":
        return kernel.size_loop(
            args["file"],
            args["ref"],
            kind=str(args.get("kind", "nmos")),
            gm_over_id=float(args.get("gm_over_id", 12.0)),
            id_str=str(args.get("id", "50u")),
            l_str=str(args.get("l", "180n")),
            pdk=str(args.get("pdk", "sky130")),
            sync_match=bool(args.get("sync_match", True)),
            run_sim=bool(args.get("run_sim", False)),
            work_dir=args.get("work_dir"),
        )
    if name == "cktir_monte_carlo":
        return kernel.monte_carlo(
            args["file"],
            list(args.get("spreads") or []),
            n_runs=int(args.get("n_runs", 10)),
            seed=int(args.get("seed", 42)),
            out_node=str(args.get("out_node", "")),
            in_node=str(args.get("in_node", "")),
            dc_node=str(args.get("dc_node", "")),
            specs=args.get("specs"),
            simulator=str(args.get("simulator", "ngspice")),
            work_dir=args.get("work_dir"),
        )
    if name == "cktir_optimize_specs":
        return kernel.optimize_specs(
            args["file"],
            param_name=str(args.get("param_name", "")),
            lo=float(args["lo"]) if args.get("lo") is not None else None,
            hi=float(args["hi"]) if args.get("hi") is not None else None,
            param_specs=args.get("param_specs"),
            method=str(args.get("method", "coordinate")),
            max_evals=int(args.get("max_evals", 24)),
            out_node=str(args["out_node"]),
            in_node=str(args.get("in_node", "")),
            specs=list(args.get("specs") or []),
            max_iters=int(args.get("max_iters", 6)),
            log_space=bool(args.get("log_space", True)),
            work_dir=args.get("work_dir"),
            corners=args.get("corners"),
            mc_spreads=args.get("mc_spreads"),
            mc_runs=int(args.get("mc_runs", 0)),
            min_yield_pct=float(args.get("min_yield_pct", 0.0)),
            pareto=bool(args.get("pareto", False)),
        )
    if name == "cktir_sim_pex":
        return kernel.sim_pex(
            args["file"],
            args["pex_path"],
            out_node=str(args["out_node"]),
            in_node=str(args.get("in_node", "")),
            kind=str(args.get("kind", "ac")),
            pex_subckt=str(args.get("pex_subckt", "")),
            specs=args.get("specs"),
            simulator=str(args.get("simulator", "ngspice")),
            pdk=str(args.get("pdk", "sky130")),
            work_dir=args.get("work_dir"),
        )
    if name == "cktir_export_constraints":
        return kernel.export_constraints(
            args["file"],
            fmt=str(args.get("format", "align")),
            module=str(args.get("module", "")),
            output_path=args.get("output_path"),
        )
    if name == "cktir_bench":
        return kernel.bench(
            suite=str(args.get("suite", "analog_ip")),
            k=int(args.get("k", 1)),
            solver=str(args.get("solver", "grid")),
        )
    if name == "cktir_catalog":
        return kernel.catalog(
            query=str(args.get("query", "")),
            motif=str(args.get("motif", "")),
            suite=str(args.get("suite", "")),
            limit=int(args.get("limit", 8)),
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
