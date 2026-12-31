"""Zero-dependency MCP (Model Context Protocol) JSON-RPC 2.0 stdio server for CktIR."""
from __future__ import annotations

import json
import os
import sys
from typing import Any

from .workbench import WorkbenchKernel

_S: dict[str, Any] = {"type": "string"}
_N: dict[str, Any] = {"type": "number"}
_A: dict[str, Any] = {"type": "array", "items": {"type": "object"}}
def _sd(d: str) -> dict[str, Any]:
    return {"type": "string", "default": d}
def _bd(d: bool) -> dict[str, Any]:
    return {"type": "boolean", "default": d}
def _nd(d: float) -> dict[str, Any]:
    return {"type": "number", "default": d}
def _id(d: int) -> dict[str, Any]:
    return {"type": "integer", "default": d}
def _en(vals: list[str], d: str | None = None) -> dict[str, Any]:
    return {"type": "string", "enum": vals, **({} if d is None else {"default": d})}
def _t(name: str, desc: str, props: dict[str, Any], req: list[str] | None = None) -> dict[str, Any]:
    s: dict[str, Any] = {"type": "object", "properties": props}
    if req:
        s["required"] = req
    return {"name": name, "description": desc, "inputSchema": s}


MCP_TOOLS: list[dict[str, Any]] = [
    _t("cktir_validate", "Validate a CktIR circuit file, its cross-file imports, and run static ERC checks.", {"file": _S, "strict": _bd(False)}, ["file"]),
    _t("cktir_index", "Build a compact 1-line-per-module topological index with bottom-up Merkle hashes and motif tags. Pass module, depth, and view='summary' for bounded context cost.", {"path": _S, "module": _sd(""), "depth": {"type": "integer", "minimum": 0}, "view": _en(["full", "summary", "entries", "semantic"], "full")}, ["path"]),
    _t("cktir_netlist", "Compile a validated CktIR design into a target simulator/PDK netlist (spice, sky130, kicad, ltspice). Pass output_path to write to disk and receive a compact receipt instead of full text.", {"file": _S, "backend": _sd("spice"), "output_path": _S}, ["file"]),
    _t("cktir_svs", "Prove Schematic-vs-Schematic equivalence between two CktIR designs via 1-WL graph isomorphism.", {"file_a": _S, "file_b": _S}, ["file_a", "file_b"]),
    _t("cktir_set_device", "Guarded AST edit: update device parameters with automatic constraints.match peer sync.", {"file": _S, "ref": _S, "updates": {"type": "object", "additionalProperties": _S}, "sync_match": _bd(True)}, ["file", "ref", "updates"]),
    _t("cktir_rename_net", "Guarded AST edit: rename an internal net across devices, instances, and hints.", {"file": _S, "old_net": _S, "new_net": _S}, ["file", "old_net", "new_net"]),
    _t("cktir_transact", "Atomic, optimistic-locked batch edit transaction (set_device / rename_net) with constraints.match sync, aggregated validation errors, and optional dry_run diff preview.", {"file": _S, "ops": _A, "expected_merkle": _sd(""), "dry_run": _bd(False)}, ["file", "ops"]),
    _t("cktir_audit_soa", "Audit MOSFET SOA voltage ratings and saturation margins (|Vds| - Vov) against DC OP node voltages.", {"file": _S, "dc_op_nodes": {"type": "object", "additionalProperties": _N}, "pdk": _sd("sky130")}, ["file", "dc_op_nodes"]),
    _t("cktir_render_svg", "Compile a CktIR module into a routed analog SVG schematic with layout quality metrics. Pass output_path to write to disk and receive a compact receipt without inline SVG.", {"file": _S, "module": _sd(""), "output_path": _S, "solver": _en(["grid", "sa", "milp"], "grid"), "compiler": _sd("default")}, ["file"]),
    _t("cktir_size_gmid", "Compute physics-guided MOSFET width W and finger count nf from target gm/Id, Id, and L.", {"kind": _en(["nmos", "pmos"]), "gm_over_id": _N, "id": _S, "l": _S, "pdk": _sd("sky130")}, ["kind", "gm_over_id", "id", "l"]),
    _t("cktir_sim", "Run a progressive SPICE simulation (dry-run/short/full) and return compact receipt.", {"file": _S, "mode": _en(["dry-run", "short", "full"], "full"), "simulator": _sd("ngspice"), "backend": _sd("spice"), "temp_c": _N, "uic": _bd(False), "pex_path": _S, "pex_subckt": _sd(""), "pex_source_subckt": _sd(""), "work_dir": _S}, ["file"]),
    _t("cktir_sim_batch", "Run parallel multi-corner PVT simulations and return a compact summary receipt.", {"file": _S, "corners": _A, "mode": _en(["dry-run", "short", "full"], "full"), "simulator": _sd("ngspice"), "max_workers": _id(4), "timeout_sec": _nd(60.0)}, ["file", "corners"]),
    _t("cktir_char_pdk", "Extract and cache a real ngspice gm/Id LUT for an open PDK.", {"pdk": _sd("sky130"), "corner": _sd("tt"), "temp_c": _nd(27.0), "l_grid": {"type": "array", "items": _S}, "simulator": _sd("ngspice")}),
    _t("cktir_measure_adc", "Compute pure-stdlib Radix-2 FFT dynamic ADC metrics (ENOB, SNDR, SFDR, SNR, THD) from a transient .raw file.", {"raw_file": _S, "signal_node": _S, "clk_node": _sd(""), "fs_hz": _nd(1.0), "window": _en(["hann", "rect"], "hann"), "specs": _A}, ["raw_file", "signal_node"]),
    _t("cktir_size_loop", "Run a closed-loop gm/Id sizing step: compute W from PDK LUT, patch IR (with @match sync), validate, and optionally simulate.", {"file": _S, "ref": _S, "kind": _en(["nmos", "pmos"], "nmos"), "gm_over_id": _nd(12.0), "id": _sd("50u"), "l": _sd("180n"), "pdk": _sd("sky130"), "sync_match": _bd(True), "run_sim": _bd(False), "work_dir": _S}, ["file", "ref"]),
    _t("cktir_monte_carlo", "Run seeded parallel Monte Carlo simulations with Gaussian parameter spreads and statistical yield summary.", {"file": _S, "spreads": _A, "n_runs": _id(10), "seed": _id(42), "out_node": _sd(""), "in_node": _sd(""), "dc_node": _sd(""), "specs": _A, "simulator": _sd("ngspice"), "work_dir": _S}, ["file", "spreads"]),
    _t("cktir_optimize_specs", "Run a closed-loop single- or multi-parameter search (transact_edits -> ngspice -> measure -> @spec) using grid, coordinate descent, or Nelder-Mead.", {"file": _S, "param_name": _S, "lo": _N, "hi": _N, "param_specs": {"type": "array", "items": {"type": "object", "properties": {"name": _S, "lo": _N, "hi": _N, "log_space": _bd(True), "rel_step": _nd(0.25)}, "required": ["name", "lo", "hi"]}}, "method": _en(["grid", "coordinate", "nelder_mead"], "coordinate"), "max_evals": _id(24), "out_node": _S, "in_node": _sd(""), "specs": _A, "max_iters": _id(6), "log_space": _bd(True), "work_dir": _S, "corners": _A, "mc_spreads": _A, "mc_runs": _id(0), "min_yield_pct": _nd(0.0), "pareto": _bd(False)}, ["file", "out_node", "specs"]),
    _t("cktir_sim_pex", "Bind an extracted RC parasitic PEX SPICE netlist into a CktIR testbench and compute a Pre-Layout vs. Post-Layout delta report with FrozenRunSnapshot(track=process_exact_pex).", {"file": _S, "pex_path": _S, "out_node": _S, "in_node": _sd(""), "kind": _en(["ac", "tran", "adc"], "ac"), "pex_subckt": _sd(""), "pex_source_subckt": _sd(""), "simulator": _sd("ngspice"), "pdk": _sd("sky130"), "specs": _A, "work_dir": _S}, ["file", "pex_path", "out_node"]),
    _t("cktir_export_constraints", "Export physical layout constraints (ALIGN .const.json, KLayout manifest, or Netgen LVS comparison bundle).", {"file": _S, "format": _en(["align", "klayout", "netgen"], "align"), "module": _sd(""), "output_path": _S}, ["file"]),
    _t("cktir_measure", "Extract AC, transient step (SR/settling/overshoot), noise (uV_rms/spot), or PSRR/CMRR metrics from a SPICE .raw file.", {"raw_file": _S, "kind": _en(["ac", "tran", "noise", "psrr", "cmrr"], "ac"), "out_node": _sd(""), "in_node": _sd(""), "settle_tol": _nd(0.01), "step_time": _nd(0.0), "spot_freq_hz": _N, "gain_db": _nd(0.0), "f_band_hz": _nd(1000000.0), "specs": _A}, ["raw_file"]),
    _t("cktir_semantics", "Seed, audit, summarize, or strip optional circuit semantics with automatic stale detection.", {"file": _S, "action": _en(["audit", "summary", "seed", "strip"], "summary"), "include_stale": _bd(False), "merge": _bd(True), "output_path": _S}, ["file"]),
    _t("cktir_refactor_hierarchy", "Losslessly refactor a flat CktIR design into deduplicated hierarchical submodules with mandatory 1-WL SVS verification (or suggest a plan).", {"design_path": _S, "plan_json": _S, "suggest_only": _bd(False), "output_dir": _S, "target_max_devices": _id(24)}, ["design_path"]),
]



CORE_MCP_TOOL_NAMES: frozenset[str] = frozenset({
    "cktir_validate", "cktir_index", "cktir_semantics", "cktir_netlist", "cktir_svs",
    "cktir_set_device", "cktir_rename_net", "cktir_transact", "cktir_sim", "cktir_measure", "cktir_render_svg",
})


def get_mcp_tools(profile: str = "core") -> list[dict[str, Any]]:
    """Return MCP tool schemas for the requested context profile ('core' or 'full')."""
    key = profile.strip().lower()
    if key == "core":
        return [t for t in MCP_TOOLS if t["name"] in CORE_MCP_TOOL_NAMES]
    if key == "full":
        return list(MCP_TOOLS)
    raise ValueError(f"Unknown MCP profile '{profile}'. Expected 'core' or 'full'.")



def _fmt_dev(dev: Any) -> str:
    from .model import DEVICE_SPECS
    spec = DEVICE_SPECS.get(dev.kind)
    pos = [dev.pins[k] for k in (spec.positional_pins if spec else ()) if k in dev.pins]
    opt = [f"{k}={v}" for k, v in dev.pins.items() if not spec or k not in spec.positional_pins]
    head = f"{dev.kind}.{dev.variant}" if dev.variant and dev.variant != "std" else dev.kind
    return f"{head} ({' '.join(pos + opt)})" + (f" {dev.value}" if dev.value else "") + "".join(f" {k}={v}" for k, v in dev.params.items())


def _write_refactored_design(src_path: str, res: Any, out_dir: str) -> list[str]:
    from pathlib import Path

    from .fmt import format_ckt_dict
    out, raw = Path(out_dir), json.loads(Path(src_path).read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    raw_devs, schema, raw_matches, written, imports = dict(raw.get("devices") or {}), str(raw.get("$schema") or "cktir/v0.2"), list((raw.get("constraints") or {}).get("match") or []), [], dict(raw.get("imports") or {})
    for mname in res.extracted_modules:
        mod = res.design.modules[mname]
        cports = {p.name: (f"{p.direction} {p.category}" if p.category != "signal" else p.direction) for p in mod.ports.values()}
        cdevs = {r: raw_devs[r] if r in raw_devs else _fmt_dev(d) for r, d in mod.devices.items()}
        cdoc: dict[str, Any] = {"$schema": schema, "module": mname, "kind": "module", "ports": cports, "devices": cdevs}
        if (cmatches := [list(g) for g in raw_matches if all(r in mod.devices for r in g)]):
            cdoc["constraints"] = {"match": cmatches}
        dest = out / f"{mname.lower()}.ckt.json"
        dest.write_text(json.dumps(format_ckt_dict(cdoc, normalize_numbers=False), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        imports[mname] = f"./{dest.name}"
        written.append(str(dest))
    root_doc = {k: v for k, v in raw.items() if k not in ("devices", "imports", "instances")}
    rem_devs = {r: raw_devs[r] if r in raw_devs else _fmt_dev(d) for r, d in res.design.root.devices.items()}
    if rem_devs:
        root_doc["devices"] = rem_devs
    root_doc["imports"] = imports
    root_doc["instances"] = {**dict(raw.get("instances") or {}), **{n: f"{i.module_name} ({' '.join(f'{k}={v}' for k, v in i.pin_bindings.items())})" for n, i in res.design.root.instances.items()}}
    if raw_matches:
        rmatches = [list(g) for g in raw_matches if all(r in res.design.root.devices for r in g)]
        root_doc["constraints"] = {k: v for k, v in (raw.get("constraints") or {}).items() if k != "match"} | ({"match": rmatches} if rmatches else {})
    rdest = out / f"{res.design.root.name.lower()}.ckt.json"
    rdest.write_text(json.dumps(format_ckt_dict(root_doc, normalize_numbers=False), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return [str(rdest), *written]


def _run_refactor_hierarchy(
    design_path: str, plan_json: Any = None, *, suggest_only: bool = False, output_dir: str | None = None, target_max_devices: int = 24,
) -> dict[str, Any]:
    from pathlib import Path

    from .hierarchy_refactor import extract_hierarchy, suggest_hierarchy_plan
    from .hierarchy_types import HierarchyPlan
    from .parser import load_design

    design = load_design(design_path)
    if not design.ok:
        raise ValueError(f"Failed to load design '{design_path}': {[d.message for d in design.diagnostics if d.severity == 'error']}")
    if suggest_only:
        return {"ok": True, "plan": suggest_hierarchy_plan(design, target_max_devices=target_max_devices).to_dict()}
    raw_plan = (plan_json if isinstance(plan_json, dict) else json.loads(plan_json if str(plan_json).lstrip().startswith("{") else Path(str(plan_json)).read_text(encoding="utf-8"))) if plan_json else None
    plan = HierarchyPlan.from_dict(raw_plan) if raw_plan is not None else suggest_hierarchy_plan(design, target_max_devices=target_max_devices)
    res = extract_hierarchy(design, plan, verify_svs=True)
    written = _write_refactored_design(design_path, res, output_dir) if output_dir else []
    return {"ok": True, "root_module": res.design.root.name, "extracted_modules": list(res.extracted_modules), "deduplicated_types": {k: list(v) for k, v in res.deduplicated_types.items()}, "svs_verified": res.svs_verified, "svs_summary": res.svs_summary, "diagnostics": list(res.diagnostics), "written_files": written}

def _dispatch_tool(name: str, args: dict[str, Any], kernel: WorkbenchKernel) -> dict[str, Any]:
    if name == "cktir_validate":
        return kernel.validate(args["file"], strict=bool(args.get("strict", False)))
    if name == "cktir_index":
        return kernel.index(
            args["path"],
            module=str(args.get("module", "")),
            depth=int(args["depth"]) if args.get("depth") is not None else None,
            view=str(args.get("view", "full")),
        )
    if name == "cktir_netlist":
        return kernel.netlist(
            args["file"], backend=str(args.get("backend", "spice")), output_path=args.get("output_path"),
        )
    if name == "cktir_svs":
        return kernel.svs(args["file_a"], args["file_b"], allow_port_rename=bool(args.get("allow_port_rename", False)))
    if name == "cktir_set_device":
        return kernel.set_device(
            args["file"], args["ref"], {str(k): str(v) for k, v in (args.get("updates") or {}).items()},
            sync_match=bool(args.get("sync_match", True)),
        )
    if name == "cktir_rename_net":
        return kernel.rename_net(args["file"], args["old_net"], args["new_net"])
    if name == "cktir_transact":
        return kernel.transact(
            args["file"], list(args.get("ops") or []), expected_merkle=str(args.get("expected_merkle", "")),
            dry_run=bool(args.get("dry_run", False)),
        )
    if name == "cktir_audit_soa":
        return kernel.audit_soa(
            args["file"], {str(k): float(v) for k, v in (args.get("dc_op_nodes") or {}).items()},
            pdk=str(args.get("pdk", "sky130")), instance_prefix=str(args.get("instance_prefix", "")),
        )
    if name == "cktir_render_svg":
        return kernel.render_svg(
            args["file"], module=str(args.get("module", "")), output_path=args.get("output_path"),
            solver=str(args.get("solver", "grid")), compiler=str(args.get("compiler", "default")),
        )
    if name == "cktir_size_gmid":
        return kernel.size_gmid(
            kind=str(args["kind"]), gm_over_id=float(args["gm_over_id"]), id_str=str(args["id"]),
            l_str=str(args["l"]), pdk=str(args.get("pdk", "sky130")),
        )
    if name == "cktir_sim":
        return kernel.sim(
            args["file"], mode=str(args.get("mode", "full")), simulator=str(args.get("simulator", "ngspice")),
            backend=str(args.get("backend", "spice")), temp_c=float(args["temp_c"]) if "temp_c" in args else None,
            uic=bool(args.get("uic", False)), pex_path=args.get("pex_path"),
            pex_subckt=str(args.get("pex_subckt", "")), pex_source_subckt=str(args.get("pex_source_subckt", "")), work_dir=args.get("work_dir"),
        )
    if name == "cktir_sim_batch":
        return kernel.sim_batch(
            args["file"], list(args.get("corners") or []), mode=str(args.get("mode", "full")),
            simulator=str(args.get("simulator", "ngspice")), max_workers=int(args.get("max_workers", 4)),
            timeout_sec=float(args.get("timeout_sec", 60.0)),
        )
    if name == "cktir_char_pdk":
        return kernel.char_pdk(
            pdk=str(args.get("pdk", "sky130")), corner=str(args.get("corner", "tt")),
            temp_c=float(args.get("temp_c", 27.0)), vbs_v=float(args.get("vbs_v", 0.0)),
            l_grid=tuple(args.get("l_grid") or ("180n", "360n", "500n")), pdk_root=args.get("pdk_root"),
            simulator=str(args.get("simulator", "ngspice")),
        )
    if name == "cktir_measure":
        return kernel.measure(
            args["raw_file"], out_node=str(args.get("out_node", "")), in_node=str(args.get("in_node", "")),
            kind=str(args.get("kind", "ac")), settle_tol=float(args.get("settle_tol", 0.01)),
            step_time=float(args.get("step_time", 0.0)),
            spot_freq_hz=float(args["spot_freq_hz"]) if "spot_freq_hz" in args else None,
            gain_db=float(args.get("gain_db", 0.0)), f_band_hz=float(args.get("f_band_hz", 1e6)),
            specs=args.get("specs"),
        )
    if name == "cktir_measure_adc":
        return kernel.measure_adc(
            args["raw_file"], signal_node=str(args["signal_node"]), clk_node=str(args.get("clk_node", "")),
            fs_hz=float(args.get("fs_hz", 1.0)), window=str(args.get("window", "hann")), specs=args.get("specs"),
        )
    if name == "cktir_size_loop":
        return kernel.size_loop(
            args["file"], args["ref"], kind=str(args.get("kind", "nmos")),
            gm_over_id=float(args.get("gm_over_id", 12.0)), id_str=str(args.get("id", "50u")),
            l_str=str(args.get("l", "180n")), pdk=str(args.get("pdk", "sky130")),
            sync_match=bool(args.get("sync_match", True)), run_sim=bool(args.get("run_sim", False)),
            work_dir=args.get("work_dir"),
        )
    if name == "cktir_monte_carlo":
        return kernel.monte_carlo(
            args["file"], list(args.get("spreads") or []), n_runs=int(args.get("n_runs", 10)),
            seed=int(args.get("seed", 42)), out_node=str(args.get("out_node", "")),
            in_node=str(args.get("in_node", "")), dc_node=str(args.get("dc_node", "")), specs=args.get("specs"),
            simulator=str(args.get("simulator", "ngspice")), work_dir=args.get("work_dir"),
        )
    if name == "cktir_optimize_specs":
        return kernel.optimize_specs(
            args["file"], param_name=str(args.get("param_name", "")),
            lo=float(args["lo"]) if args.get("lo") is not None else None,
            hi=float(args["hi"]) if args.get("hi") is not None else None, param_specs=args.get("param_specs"),
            method=str(args.get("method", "coordinate")), max_evals=int(args.get("max_evals", 24)),
            out_node=str(args["out_node"]), in_node=str(args.get("in_node", "")), specs=list(args.get("specs") or []),
            max_iters=int(args.get("max_iters", 6)), log_space=bool(args.get("log_space", True)),
            work_dir=args.get("work_dir"), corners=args.get("corners"), mc_spreads=args.get("mc_spreads"),
            mc_runs=int(args.get("mc_runs", 0)), min_yield_pct=float(args.get("min_yield_pct", 0.0)),
            pareto=bool(args.get("pareto", False)),
        )
    if name == "cktir_sim_pex":
        return kernel.sim_pex(
            args["file"], args["pex_path"], out_node=str(args["out_node"]), in_node=str(args.get("in_node", "")),
            kind=str(args.get("kind", "ac")), pex_subckt=str(args.get("pex_subckt", "")), pex_source_subckt=str(args.get("pex_source_subckt", "")), specs=args.get("specs"),
            simulator=str(args.get("simulator", "ngspice")), pdk=str(args.get("pdk", "sky130")),
            work_dir=args.get("work_dir"),
        )
    if name == "cktir_export_constraints":
        return kernel.export_constraints(
            args["file"], fmt=str(args.get("format", "align")), module=str(args.get("module", "")),
            output_path=args.get("output_path"),
        )
    if name == "cktir_semantics":
        return kernel.semantics(
            args["file"],
            action=str(args.get("action", "summary")),
            include_stale=bool(args.get("include_stale", False)),
            merge=bool(args.get("merge", True)),
            output_path=args.get("output_path"),
        )
    if name == "cktir_refactor_hierarchy":
        return _run_refactor_hierarchy(args["design_path"], args.get("plan_json"), suggest_only=bool(args.get("suggest_only", False)), output_dir=args.get("output_dir"), target_max_devices=int(args.get("target_max_devices", 24)))
    raise KeyError(f"Unknown MCP tool: '{name}'")


def handle_jsonrpc_request(request: dict[str, Any], kernel: WorkbenchKernel | None = None, *, profile: str | None = None) -> dict[str, Any] | None:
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
            result = {"tools": get_mcp_tools(profile or os.environ.get("CKTIR_MCP_PROFILE", "full"))}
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
                "jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    except Exception as exc:
        from . import EdaPluginUnavailableError
        from .schematic import SchematicCompilerUnavailableError
        if isinstance(exc, SchematicCompilerUnavailableError):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32002, "message": str(exc), "data": {"install_hint": 'pip install "cktir[schematic]"'}}}
        if isinstance(exc, EdaPluginUnavailableError):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32002, "message": str(exc), "data": {"install_hint": 'pip install "cktir[eda]"'}}}
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}


def serve_mcp_stdio(kernel: WorkbenchKernel | None = None, *, profile: str | None = None) -> int:
    """Run the CktIR MCP JSON-RPC 2.0 server over stdin/stdout (newline-delimited JSON)."""
    active_profile = profile or os.environ.get("CKTIR_MCP_PROFILE", "core")
    get_mcp_tools(active_profile)
    kern = kernel or WorkbenchKernel()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req = json.loads(line)
        resp = handle_jsonrpc_request(req, kern, profile=active_profile)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0
