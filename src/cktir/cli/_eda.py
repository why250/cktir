"""Schematic rendering, EDA materialization, constraints, benchmarks, MCP, and viewer CLI commands."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from ..backend import get_backend
from ..mcp_server import serve_mcp_stdio
from ..parser import load_design
from ._common import _add_args, _emit_json, _fail, _load_or_fail, _write_output


def _cmd_render(args: argparse.Namespace) -> int:
    design = _load_or_fail(args.file)
    if design is None:
        return 1
    target_mod = design.modules.get(args.module) if args.module else design.root
    if target_mod is None:
        return _fail(f"ERROR: module '{args.module}' not found in design.")
    dc_op_nodes = None
    if args.dc_op:
        dc_payload = json.loads(Path(args.dc_op).read_text(encoding="utf-8"))
        dc_op_nodes = dc_payload.get("nodes") if isinstance(dc_payload, dict) else None
    from ..schematic import SchematicCompilerUnavailableError, compile_schematic

    try:
        svg = compile_schematic(
            target_mod, dc_op=dc_op_nodes, instance_prefix=args.instance,
            solver=getattr(args, "solver", "grid"), compiler=getattr(args, "compiler", "default"),
        ).svg
    except SchematicCompilerUnavailableError as exc:
        return _fail(f"ERROR: {exc}", code=2)
    return _write_output(svg, args.output or f"{target_mod.name}.svg", "Rendered SVG schematic to {out}")


def _cmd_materialize(args: argparse.Namespace) -> int:
    import inspect

    from ..schematic import SchematicCompilerUnavailableError, get_schematic_compiler

    design = _load_or_fail(args.file)
    if design is None:
        return 1
    try:
        backend = get_backend(args.backend)
    except KeyError as exc:
        if args.backend.strip().lower() in ("xschem", "kicad", "ltspice"):
            return _fail(f'ERROR: Backend \'{args.backend}\' requires the optional cktir-eda plugin. Install with: pip install "cktir[eda]"', code=2)
        return _fail(f"ERROR: {exc}", code=1)
    if not hasattr(backend, "materialize"):
        return _fail(f"ERROR: backend '{args.backend}' does not implement materialize().")
    kwargs: dict[str, object] = {}
    lc = getattr(args, "layout_compiler", "auto")
    if lc != "builtin" and "geometry_plan" in inspect.signature(backend.materialize).parameters:
        try:
            plugin = get_schematic_compiler("flow")
            if hasattr(plugin, "compile_geometry"):
                kwargs["geometry_plan"] = {m: plugin.compile_geometry(mod) for m, mod in design.modules.items()}
        except SchematicCompilerUnavailableError as exc:
            if lc == "flow":
                return _fail(f"ERROR: {exc}", code=2)
    for path in backend.materialize(design, Path(args.output), **kwargs):
        print(f"Materialized {path}")
    return 0


def _cmd_plugin_check(args: argparse.Namespace) -> int:
    if getattr(args, "matrix", False):
        import tempfile

        from ..backend import list_backends
        from ..interop_matrix import format_matrix_markdown, run_interop_matrix

        design = _load_or_fail(args.file)
        if design is None:
            return 1
        targets = [args.backend] if args.backend != "all" else [b for b in list_backends() if b in ("spice", "xschem", "kicad", "ltspice")]
        with tempfile.TemporaryDirectory() as td:
            reports = run_interop_matrix(design, targets, Path(td), run_l2=bool(getattr(args, "l2", False)))
        if getattr(args, "format", "markdown") == "json":
            _emit_json({"reports": [r.to_dict() for r in reports]})
        else:
            print(format_matrix_markdown(reports), end="")
        return 0 if all(r.tier != "FAIL" for r in reports) else 1
    from ..sdk import check_plugin_compliance

    res = check_plugin_compliance(get_backend(args.backend), load_design(args.file))
    _emit_json(res)
    return 0 if res["ok"] else 1


def _cmd_export_constraints(args: argparse.Namespace) -> int:
    from ..workbench import WorkbenchKernel

    res = WorkbenchKernel().export_constraints(
        args.file, fmt=args.format, module=args.module, output_path=args.output or None,
        layout_spice=args.layout_spice, setup_file=args.setup_file,
    )
    if args.json or not args.output:
        _emit_json(res)
    else:
        print(f"Exported {res['format']} constraints for {res['module']} -> {args.output}")
    return 0 if res.get("ok") else 1


def _cmd_bench(args: argparse.Namespace) -> int:
    from ..bench import format_bench_markdown, run_benchmark_suite
    from ..schematic import SchematicCompilerUnavailableError

    try:
        report = run_benchmark_suite(
            suite=args.suite, benchmarks_root=args.benchmarks_root or None, k=args.k, solver=args.solver,
            compiler=args.compiler, external_dir=args.external_dir or None, external_cache=args.external_cache or None,
            fetch_external=bool(args.fetch_external), skip_render=bool(getattr(args, "skip_render", False)),
            external_sources=[args.external_source] if getattr(args, "external_source", "") else None,
        )
    except SchematicCompilerUnavailableError as exc:
        return _fail(f"ERROR: {exc}", code=2)
    except FileNotFoundError as exc:
        return _fail(f"ERROR: {exc}")
    if report["task_count"] == 0:
        return _fail(f"ERROR: Suite '{args.suite}' has 0 tasks under benchmarks root. Pass --benchmarks-root DIR.")
    text = format_bench_markdown(report) if args.format == "markdown" else json.dumps(report, indent=2) + "\n"
    _write_output(text, args.output, "Wrote benchmark report to {out}")
    return 0 if report["metrics"]["pass_at_1"] == 1.0 else 1


def _cmd_catalog(args: argparse.Namespace) -> int:
    from ..bench import query_subcircuit_catalog

    res = query_subcircuit_catalog(benchmarks_root=args.benchmarks_root or None, query=args.query, motif=args.motif, suite=args.suite, limit=args.limit)
    return _emit_json(res, ensure_ascii=True)


def _cmd_mcp(_args: argparse.Namespace) -> int:
    return serve_mcp_stdio()


def _cmd_serve(args: argparse.Namespace) -> int:
    try:
        from cktir_flow.viewer import serve_web_viewer
    except ImportError:
        return _fail('ERROR: Interactive web viewer requires cktir-flow. Install with: pip install "cktir[schematic]"', code=2)
    serve_web_viewer(args.file, host=args.host, port=args.port)
    return 0


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p_ren = sub.add_parser("render", help="Render an analog schematic SVG")
    _add_args(p_ren, (("file", {}), ("-m", "--module", {"default": ""}), ("-o", "--output", {"default": ""}), ("--dc-op", {"default": ""}), ("--instance", {"default": ""}), ("--solver", {"choices": ["grid", "sa", "milp"], "default": "grid"}), ("--compiler", {"default": "default"})))
    p_ren.set_defaults(func=_cmd_render)

    p_mat = sub.add_parser("materialize", help="Materialize native EDA schematic/project files (kicad / ltspice)")
    _add_args(p_mat, (("file", {}), ("-b", "--backend", {"required": True}), ("-o", "--output", {"default": "out_eda"}), ("--layout-compiler", {"choices": ["auto", "builtin", "flow"], "default": "auto"})))
    p_mat.set_defaults(func=_cmd_materialize)

    p_pchk = sub.add_parser("plugin-check", help="Run standardized compliance checks on a BackendPlugin")
    _add_args(p_pchk, (("backend", {}), ("file", {}), ("--matrix", {"action": "store_true"}), ("--l2", {"action": "store_true"}), ("--format", {"choices": ["markdown", "json"], "default": "markdown"})))
    p_pchk.set_defaults(func=_cmd_plugin_check)

    p_ec = sub.add_parser("export-constraints", help="Export physical layout constraints (ALIGN .const.json, KLayout, or Netgen LVS deck)")
    _add_args(p_ec, (("file", {}), ("--format", {"choices": ["align", "klayout", "netgen"], "default": "align"}), ("-m", "--module", {"default": ""}), ("-o", "--output", {"default": ""}), ("--layout-spice", {"default": "layout.spice"}), ("--setup-file", {"default": "setup.tcl"}), ("--json", {"action": "store_true"})))
    p_ec.set_defaults(func=_cmd_export_constraints)

    p_bench = sub.add_parser("bench", help="Run standardized v3.0 agent evaluation harness across Pillar 1/2 suites")
    _add_args(p_bench, (("--suite", {"choices": ["analog_ip", "sar_adc", "external_pdk", "external_rf", "all"], "default": "analog_ip"}), ("--external-dir", {"default": ""}), ("--external-source", {"default": ""}), ("--external-cache", {"default": ""}), ("--fetch-external", {"action": "store_true"}), ("--k", {"type": int, "default": 1}), ("--solver", {"choices": ["grid", "sa", "milp"], "default": "grid"}), ("--compiler", {"default": "default"}), ("--skip-render", {"action": "store_true"}), ("--format", {"choices": ["json", "markdown"], "default": "markdown"}), ("--benchmarks-root", {"default": ""}), ("-o", "--output", {"default": ""})))
    p_bench.set_defaults(func=_cmd_bench)

    p_cat = sub.add_parser("catalog", help="Query the verified Merkle-hashed subcircuit skill catalog")
    _add_args(p_cat, (("--query", {"default": ""}), ("--motif", {"default": ""}), ("--suite", {"default": ""}), ("--limit", {"type": int, "default": 8}), ("--benchmarks-root", {"default": ""})))
    p_cat.set_defaults(func=_cmd_catalog)

    sub.add_parser("mcp", help="Start the native MCP JSON-RPC 2.0 stdio server").set_defaults(func=_cmd_mcp)

    p_srv = sub.add_parser("serve", help="Start the local CktIR Workbench Web Viewer")
    _add_args(p_srv, (("file", {}), ("--host", {"default": "127.0.0.1"}), ("--port", {"type": int, "default": 8765})))
    p_srv.set_defaults(func=_cmd_serve)
