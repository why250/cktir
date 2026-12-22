"""Schematic rendering, EDA materialization, constraints, benchmarks, MCP, and viewer CLI commands."""
from __future__ import annotations

import argparse
import inspect
import json
from pathlib import Path
from typing import Any

from ..backend import get_backend
from ..mcp_server import serve_mcp_stdio
from ._common import _add_args, _emit_json, _fail, _load_or_fail, _write_output

_OPTIONAL_EDA_BACKENDS = frozenset({"xschem", "kicad", "ltspice"})
_CANONICAL_MATRIX_BACKENDS = ("spice", "xschem", "kicad", "ltspice")


def _resolve_backend_or_fail(name: str) -> tuple[Any | None, int]:
    try:
        return get_backend(name), 0
    except KeyError as exc:
        if name.strip().lower() in _OPTIONAL_EDA_BACKENDS:
            return None, _fail(f'ERROR: Backend \'{name}\' requires the optional cktir-eda plugin. Install with: pip install "cktir[eda]"', code=2)
        return None, _fail(f"ERROR: {exc}", code=2)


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


def _resolve_flow_geometry(design: Any, backend: Any, backend_name: str) -> tuple[dict[str, Any] | None, str]:
    from .. import schematic as _schematic_pkg
    from ..schematic import _plugin as _schematic_plugin
    from ..schematic import api as _schematic_api
    from ..schematic.api import SchematicCompilerUnavailableError, validate_geometry_plan

    if "geometry_plan" not in inspect.signature(backend.materialize).parameters:
        return None, f"backend '{backend_name}' does not accept geometry_plan"
    try:
        getter = (
            _schematic_api.get_schematic_compiler
            if _schematic_api.get_schematic_compiler is not _schematic_plugin.get_schematic_compiler
            else _schematic_pkg.get_schematic_compiler
        )
        plugin = getter("flow")
    except SchematicCompilerUnavailableError as exc:
        return None, str(exc)
    if not hasattr(plugin, "compile_geometry"):
        return None, "installed flow plugin lacks compile_geometry()"
    plans: dict[str, Any] = {}
    errors: list[str] = []
    for mname, mod in design.modules.items():
        plan = plugin.compile_geometry(mod)
        plans[mname] = plan
        errors.extend(validate_geometry_plan(plan, mod))
    if errors:
        return None, "; ".join(errors)
    return plans, ""


def _cmd_materialize(args: argparse.Namespace) -> int:
    design = _load_or_fail(args.file)
    if design is None:
        return 1
    backend, rc = _resolve_backend_or_fail(args.backend)
    if backend is None:
        return rc
    if not hasattr(backend, "materialize"):
        return _fail(f"ERROR: backend '{args.backend}' does not implement materialize().")
    kwargs: dict[str, Any] = {}
    lc = getattr(args, "layout_compiler", "auto")
    if lc == "builtin":
        print("layout: builtin")
    else:
        plans, reason = _resolve_flow_geometry(design, backend, args.backend)
        if plans is None:
            if lc == "flow":
                return _fail(f"ERROR: --layout-compiler flow failed: {reason}", code=2)
            print(f"layout: builtin (flow unavailable: {reason})")
        else:
            kwargs["geometry_plan"] = plans
            print("layout: flow")
    for path in backend.materialize(design, Path(args.output), **kwargs):
        print(f"Materialized {path}")
    return 0


def _cmd_plugin_check(args: argparse.Namespace) -> int:
    design = _load_or_fail(args.file)
    if design is None:
        return 1
    if getattr(args, "matrix", False):
        import tempfile

        from ..backend import list_backends
        from ..interop_matrix import FidelityReport, evaluate_interop_pair, format_matrix_markdown

        installed = set(list_backends())
        if args.backend != "all":
            if args.backend not in installed:
                _, rc = _resolve_backend_or_fail(args.backend)
                return rc
            targets: tuple[str, ...] = (args.backend,)
        else:
            targets = _CANONICAL_MATRIX_BACKENDS
        reports: list[FidelityReport] = []
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            for b in targets:
                if b in installed:
                    reports.append(evaluate_interop_pair(design, b, td_path, run_l2=bool(getattr(args, "l2", False))))
                else:
                    reports.append(FidelityReport(
                        source_frontend="spice", target_backend=b, design_name=design.root.name,
                        l1_topology_svs=None, l2_electrical_parity=None, l3_project_ready=None,
                        tier="SKIP", details=f'backend \'{b}\' not installed; pip install "cktir[eda]"',
                        l2_reason="not_installed",
                    ))
        if getattr(args, "format", "markdown") == "json":
            _emit_json({"reports": [r.to_dict() for r in reports]})
        else:
            print(format_matrix_markdown(reports), end="")
        ran = [r for r in reports if r.tier != "SKIP"]
        return 0 if (ran and all(r.tier != "FAIL" for r in ran)) else 1

    from ..sdk import check_plugin_compliance

    backend, rc = _resolve_backend_or_fail(args.backend)
    if backend is None:
        return rc
    res = check_plugin_compliance(backend, design)
    _emit_json(res)
    return 0 if res["ok"] else 1


def _cmd_export_constraints(args: argparse.Namespace) -> int:
    from .. import EdaPluginUnavailableError
    from ..workbench import WorkbenchKernel

    try:
        res = WorkbenchKernel().export_constraints(
            args.file, fmt=args.format, module=args.module, output_path=args.output or None,
            layout_spice=args.layout_spice, setup_file=args.setup_file,
        )
    except EdaPluginUnavailableError as exc:
        return _fail(f"ERROR: {exc}", code=2)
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


def _cmd_mcp(args: argparse.Namespace) -> int:
    return serve_mcp_stdio(profile=getattr(args, "profile", None) or None)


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

    p_mcp = sub.add_parser("mcp", help="Start the native MCP JSON-RPC 2.0 stdio server (--profile core|full)")
    _add_args(p_mcp, (("--profile", {"choices": ["core", "full"], "default": ""}),))
    p_mcp.set_defaults(func=_cmd_mcp)

    p_srv = sub.add_parser("serve", help="Start the local CktIR Workbench Web Viewer")
    _add_args(p_srv, (("file", {}), ("--host", {"default": "127.0.0.1"}), ("--port", {"type": int, "default": 8765})))
    p_srv.set_defaults(func=_cmd_serve)
