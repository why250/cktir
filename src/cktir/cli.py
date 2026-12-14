"""Command-line interface for CktIR."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .backend import emit_netlist, get_backend, list_backends
from .fmt import format_ckt_json, parse_eng_number
from .gmid import audit_dc_op_soa, size_mosfet_gmid
from .import_spice import import_spice_file
from .mcp_server import serve_mcp_stdio
from .measure import measure_raw_file, write_metrics_report
from .parser import load_design
from .refactor import rename_net, set_device_params
from .sim import SimulatorNotFoundError, run_simulation
from .svs import check_svs


def _cmd_validate(args: argparse.Namespace) -> int:
    design = load_design(args.file)
    has_warnings = any(d.severity == "warning" for d in design.diagnostics)
    passed = design.ok and (not args.strict or not has_warnings)

    if args.json:
        payload = {
            "ok": passed, "root": design.root.name, "modules": sorted(design.modules),
            "diagnostics": [d.to_dict() for d in design.diagnostics],
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        status = "PASS" if passed else "FAIL"
        print(f"[{status}] {design.root.name} ({len(design.modules)} module(s))")
        for d in design.diagnostics:
            loc = f" @ {d.location}" if d.location else ""
            print(f"  - {d.severity.upper()} [{d.code}]{loc}: {d.message}")
    return 0 if passed else 1


def _cmd_netlist(args: argparse.Namespace) -> int:
    design = load_design(args.file)
    if not design.ok:
        for d in design.diagnostics:
            if d.severity == "error":
                print(f"ERROR [{d.code}]: {d.message}", file=sys.stderr)
        return 1
    text = emit_netlist(design, backend=args.backend)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"Wrote {args.backend} netlist to {out_path}")
    else:
        print(text, end="")
    return 0


def _cmd_render(args: argparse.Namespace) -> int:
    design = load_design(args.file)
    if not design.ok:
        for d in design.diagnostics:
            if d.severity == "error":
                print(f"ERROR [{d.code}]: {d.message}", file=sys.stderr)
        return 1
    target_mod = design.modules.get(args.module) if args.module else design.root
    if target_mod is None:
        print(f"ERROR: module '{args.module}' not found in design.", file=sys.stderr)
        return 1
    dc_op_nodes = None
    if args.dc_op:
        dc_payload = json.loads(Path(args.dc_op).read_text(encoding="utf-8"))
        dc_op_nodes = dc_payload.get("nodes") if isinstance(dc_payload, dict) else None
    from .schematic import SchematicCompilerUnavailableError, compile_schematic

    solver = getattr(args, "solver", "grid")
    compiler = getattr(args, "compiler", "default")
    try:
        svg = compile_schematic(
            target_mod, dc_op=dc_op_nodes, instance_prefix=args.instance, solver=solver, compiler=compiler,
        ).svg
    except SchematicCompilerUnavailableError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    out_path = Path(args.output or f"{target_mod.name}.svg")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(svg, encoding="utf-8")
    print(f"Rendered SVG schematic to {out_path}")
    return 0


def _cmd_fmt(args: argparse.Namespace) -> int:
    target = Path(args.file)
    original = target.read_text(encoding="utf-8")
    formatted = format_ckt_json(target, normalize_numbers=not args.no_normalize)
    if args.check:
        if original != formatted:
            print(f"[NEEDS FORMAT] {target}", file=sys.stderr)
            return 1
        print(f"[OK] {target}")
        return 0
    if args.write:
        target.write_text(formatted, encoding="utf-8")
        print(f"Formatted {target}")
        return 0
    print(formatted, end="")
    return 0


def _cmd_sim(args: argparse.Namespace) -> int:
    design = load_design(args.file)
    if not design.ok:
        for d in design.diagnostics:
            if d.severity == "error":
                print(f"ERROR [{d.code}]: {d.message}", file=sys.stderr)
        return 1
    try:
        result = run_simulation(
            design, mode=args.mode, simulator=args.simulator, backend=args.backend, work_dir=args.work_dir or None,
            dc_op_out=args.dc_op_out or None, mpi_ranks=args.mpi_ranks, pex_path=args.pex or None,
            pex_subckt=args.pex_subckt, pex_source_subckt=args.pex_source_subckt,
        )
    except SimulatorNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        status = "PASS" if result.ok else "FAIL"
        print(f"[{status}] sim({result.mode}) {result.module} -> {result.netlist_path}")
        if result.plots:
            print(f"  Plots: {', '.join(result.plots)}")
        if result.dc_op_path:
            print(f"  DC OP sidecar: {result.dc_op_path} ({len(result.dc_op_nodes)} nodes)")
        if result.message:
            print(f"  {result.message}")
    return 0 if result.ok else 1


def _cmd_index(args: argparse.Namespace) -> int:
    from .workbench import WorkbenchKernel
    module = getattr(args, "module", "") or ""
    depth = getattr(args, "depth", None)
    view = getattr(args, "view", "full") or "full"
    try:
        res = WorkbenchKernel().index(args.path, module=module, depth=depth, view=view)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        if not module and depth is None and view == "full":
            output = json.dumps(res["entries"], indent=2, ensure_ascii=False) + "\n"
        else:
            output = json.dumps(res, indent=2, ensure_ascii=False) + "\n"
    elif "text" in res:
        output = res["text"]
    else:
        output = json.dumps(res["entries"], indent=2, ensure_ascii=False) + "\n"
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output, encoding="utf-8")
        print(f"Wrote topological index ({res['count']} module(s)) to {out_path}")
    else:
        print(output, end="")
    return 0


def _cmd_svs(args: argparse.Namespace) -> int:
    design_a = load_design(args.file_a)
    design_b = load_design(args.file_b)
    if not design_a.ok or not design_b.ok:
        for label, dsn in (("A", design_a), ("B", design_b)):
            for d in dsn.diagnostics:
                if d.severity == "error":
                    print(f"ERROR [{label}:{d.code}]: {d.message}", file=sys.stderr)
        return 1
    result = check_svs(design_a, design_b, allow_port_rename=args.ignore_port_names)
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        status = "PASS" if result.equivalent else "FAIL"
        print(f"[{status}] SVS {design_a.root.name} vs {design_b.root.name}: {result.summary}")
        for m in result.mismatches:
            print(f"  - {m}")
    return 0 if result.equivalent else 1


def _cmd_edit_set_device(args: argparse.Namespace) -> int:
    updates: dict[str, str] = {}
    for pair in args.params:
        if "=" not in pair:
            print(f"ERROR: expected key=value argument, got '{pair}'.", file=sys.stderr)
            return 1
        k, v = pair.split("=", 1)
        updates[k.strip()] = v.strip()
    res = set_device_params(args.file, args.ref, updates, sync_match=not args.no_sync_match)
    if args.json:
        print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
    else:
        synced = f" (synced match peers: {', '.join(res.synced_match_devices)})" if res.synced_match_devices else ""
        print(f"Updated {', '.join(res.updated_targets)} in {res.file}{synced}")
    return 0


def _cmd_edit_rename_net(args: argparse.Namespace) -> int:
    res = rename_net(args.file, args.old_net, args.new_net)
    if args.json:
        print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(f"Renamed net '{args.old_net}' -> '{args.new_net}' across {len(res.updated_targets)} reference(s) in {res.file}")
    return 0



def _cmd_materialize(args: argparse.Namespace) -> int:
    design = load_design(args.file)
    if not design.ok:
        for d in design.diagnostics:
            if d.severity == "error":
                print(f"ERROR [{d.code}]: {d.message}", file=sys.stderr)
        return 1
    backend = get_backend(args.backend)
    if not hasattr(backend, "materialize"):
        print(f"ERROR: backend '{args.backend}' does not implement materialize().", file=sys.stderr)
        return 1
    written = backend.materialize(design, Path(args.output))
    for path in written:
        print(f"Materialized {path}")
    return 0



def _cmd_size(args: argparse.Namespace) -> int:
    id_a = parse_eng_number(args.id)
    l_m = parse_eng_number(args.length)
    if id_a is None or l_m is None:
        print(f"ERROR: invalid engineering value for --id '{args.id}' or --l '{args.length}'.", file=sys.stderr)
        return 1
    rec = size_mosfet_gmid(kind=args.kind, gm_over_id=args.gmid, id_a=id_a, l_m=l_m, pdk=args.pdk)
    if args.json:
        print(json.dumps(rec.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(
            f"[{rec.pdk}] {rec.kind} @ gm/Id={rec.gm_over_id} V^-1, Id={args.id}, L={rec.l_formatted} "
            f"-> W={rec.w_formatted} (nf={rec.recommended_nf}, gm={rec.gm_s:.3g}S, Vov~={rec.vov_est_v:.3f}V)"
        )
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    design = load_design(args.file)
    if not design.ok:
        for d in design.diagnostics:
            if d.severity == "error":
                print(f"ERROR [{d.code}]: {d.message}", file=sys.stderr)
        return 1
    dc_payload = json.loads(Path(args.dc_op).read_text(encoding="utf-8"))
    nodes = dc_payload.get("nodes") if isinstance(dc_payload, dict) and "nodes" in dc_payload else dc_payload
    report = audit_dc_op_soa(design.root, nodes, pdk=args.pdk, min_sat_margin=args.min_margin, instance_prefix=args.instance)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        status = "PASS" if report.ok else "FAIL"
        print(f"[{status}] SOA & Saturation Audit ({report.module}, pdk={report.pdk})")
        for r in report.rows:
            flag = "OK" if not r.issues else "; ".join(r.issues)
            print(f"  - {r.ref} ({r.kind}): {r.region}, |Vds|={r.vds_abs:.3f}V, margin={r.sat_margin:.3f}V -> {flag}")
    return 0 if report.ok else 1


def _cmd_mcp(_args: argparse.Namespace) -> int:
    return serve_mcp_stdio()


def _cmd_serve(args: argparse.Namespace) -> int:
    try:
        from cktir_flow.viewer import serve_web_viewer
    except ImportError:
        print('ERROR: Interactive web viewer requires cktir-flow. Install with: pip install "cktir[schematic]"', file=sys.stderr)
        return 2
    serve_web_viewer(args.file, host=args.host, port=args.port)
    return 0



def _cmd_measure(args: argparse.Namespace) -> int:
    kind = getattr(args, "kind", "ac").strip().lower()
    if kind == "ac":
        if args.output:
            report = write_metrics_report(
                args.raw_file, args.output, out_node=args.out_node, in_node=args.in_node, supply_source=args.supply,
                supply_node=args.supply_node,
            )
        else:
            report = measure_raw_file(
                args.raw_file, out_node=args.out_node, in_node=args.in_node, supply_source=args.supply,
                supply_node=args.supply_node,
            )
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            ac = report["ac"]
            print(
                f"[METRICS] out={ac['out_node']} | A0={ac['dc_gain_db']:.2f} dB | "
                f"BW_3dB={ac['bw_3db_hz']} Hz | UGBW={ac['ugbw_hz']} Hz | "
                f"PM={ac['phase_margin_deg']} deg | P_dc={report['dc_power_w']} W"
            )
        return 0

    from .workbench import WorkbenchKernel

    specs = None
    if getattr(args, "spec_file", ""):
        tb_doc = json.loads(Path(args.spec_file).read_text(encoding="utf-8"))
        specs = tb_doc.get("specs") or []

    kern = WorkbenchKernel()
    report = kern.measure(
        args.raw_file, out_node=args.out_node or "", in_node=args.in_node, kind=kind, settle_tol=args.settle_tol,
        step_time=args.step_time, spot_freq_hz=args.spot_freq if args.spot_freq > 0 else None, gain_db=args.gain_db,
        f_band_hz=args.f_band, specs=specs,
    )
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        out_p = Path(args.output)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text + "\n", encoding="utf-8")
    print(text)
    if specs and "spec_report" in report:
        return 0 if report["spec_report"].get("all_passed", False) else 1
    return 0


def _cmd_measure_adc(args: argparse.Namespace) -> int:
    from .measure import evaluate_specs, measure_transient_adc

    metrics = measure_transient_adc(
        args.raw_file, signal_node=args.signal, clk_node=args.clk, fs_hz=args.fs, threshold=args.threshold,
        edge=args.edge, window=args.window, full_scale_vpp=args.full_scale if args.full_scale > 0 else None,
    )
    payload: dict[str, object] = {"ok": metrics.n_fft > 0, "metrics": metrics.to_dict()}
    if args.spec_file:
        tb_doc = json.loads(Path(args.spec_file).read_text(encoding="utf-8"))
        specs = tb_doc.get("specs") or []
        verdict = evaluate_specs(specs, metrics.to_spec_measurements(), run_complete=metrics.n_fft > 0)
        payload["spec_report"] = verdict
        payload["ok"] = bool(verdict.get("all_passed", False))
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    if args.output:
        out_p = Path(args.output)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if payload["ok"] else 1


def _cmd_import_spice(args: argparse.Namespace) -> int:
    pdk_profile = getattr(args, "pdk", "auto")
    if getattr(args, "decompose", False):
        from .import_spice import decompose_flat_spice_module, import_spice_text

        src = Path(args.spice_file)
        out = Path(args.output)
        out.mkdir(parents=True, exist_ok=True)
        mods = import_spice_text(src.read_text(encoding="utf-8"), top_name=src.stem.upper(), pdk_profile=pdk_profile)
        written: list[Path] = []
        for _mname, mdoc in mods.items():
            sub_mods, rep = decompose_flat_spice_module(mdoc, max_devices_per_block=args.max_block_devices)
            for sname, sdoc in sub_mods.items():
                dest = out / f"{sname.lower()}.ckt.json"
                dest.write_text(json.dumps(sdoc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                written.append(dest)
            print(
                f"Decomposed {rep.top_module}: {rep.total_devices} devices -> "
                f"{rep.num_blocks} block(s) (max {rep.max_block_size}/block, {rep.cut_nets} cut nets)"
            )
        for path in written:
            print(f"Imported {path}")
        return 0
    written = import_spice_file(args.spice_file, args.output, pdk_profile=pdk_profile)
    for path in written:
        print(f"Imported {path}")
    return 0


def _cmd_char_pdk(args: argparse.Namespace) -> int:
    from .workbench import WorkbenchKernel

    kern = WorkbenchKernel()
    l_grid = tuple(x.strip() for x in args.l_grid.split(",") if x.strip())
    res = kern.char_pdk(
        pdk=args.pdk, corner=args.corner, temp_c=args.temp, vbs_v=args.vbs, l_grid=l_grid,
        pdk_root=args.pdk_root or None, simulator=args.simulator,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def _cmd_sim_batch(args: argparse.Namespace) -> int:
    from .workbench import WorkbenchKernel

    kern = WorkbenchKernel()
    temps = [float(x.strip()) for x in args.temps.split(",") if x.strip()]
    corners = [{"name": f"T{int(t)}", "temp_c": t} for t in temps]
    res = kern.sim_batch(
        args.file, corners, mode=args.mode, simulator=args.simulator, backend=args.backend, max_workers=args.workers,
        timeout_sec=args.timeout, mpi_ranks=args.mpi_ranks,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res["ok"] else 1


def _cmd_mc(args: argparse.Namespace) -> int:
    from .fmt import parse_eng_number
    from .workbench import WorkbenchKernel

    spreads: list[dict[str, object]] = []
    for raw in args.spread:
        # Format: name=nominal:rel_sigma (e.g. r_load=10k:0.05)
        k, rest = raw.split("=", 1)
        nom_s, sig_s = rest.split(":", 1)
        nom = parse_eng_number(nom_s)
        if nom is None:
            raise ValueError(f"Invalid nominal value '{nom_s}' in --spread '{raw}'.")
        spreads.append({"name": k.strip(), "nominal": nom, "rel_sigma": float(sig_s)})
    kernel = WorkbenchKernel()
    res = kernel.monte_carlo(
        args.file, spreads, n_runs=args.runs, seed=args.seed, out_node=args.out_node, in_node=args.in_node,
        dc_node=args.dc_node, simulator=args.simulator, work_dir=args.work_dir or None, max_workers=args.workers,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def _cmd_plugin_check(args: argparse.Namespace) -> int:
    from .backend import get_backend
    from .sdk import check_plugin_compliance

    design = load_design(args.file)
    backend = get_backend(args.backend)
    res = check_plugin_compliance(backend, design)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res["ok"] else 1


def _cmd_pex_delta(args: argparse.Namespace) -> int:
    from .workbench import WorkbenchKernel

    kern = WorkbenchKernel()
    res = kern.sim_pex(
        args.file, args.pex, out_node=args.out_node, in_node=args.in_node, kind=args.kind,
        pex_subckt=args.pex_subckt, pex_source_subckt=args.pex_source_subckt,
        simulator=args.simulator, backend=args.backend, pdk=args.pdk, work_dir=args.work_dir or None,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def _cmd_export_constraints(args: argparse.Namespace) -> int:
    from .workbench import WorkbenchKernel

    kern = WorkbenchKernel()
    res = kern.export_constraints(
        args.file, fmt=args.format, module=args.module, output_path=args.output or None,
        layout_spice=args.layout_spice, setup_file=args.setup_file,
    )
    if args.json or not args.output:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"Exported {res['format']} constraints for {res['module']} -> {args.output}")
    return 0 if res.get("ok") else 1


def _cmd_migrate(args: argparse.Namespace) -> int:
    from .migrate import migrate_path

    report = migrate_path(args.path, check=args.check, verify_svs=not args.no_svs, normalize=not args.no_normalize)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        for e in report.entries:
            if e.error:
                print(f"[ERROR] {e.path}: {e.error}", file=sys.stderr)
            elif e.changed:
                action = "WOULD MIGRATE" if args.check else "MIGRATED"
                svs_tag = " (SVS OK)" if e.svs_equivalent else ""
                print(f"[{action}] {e.path}: {', '.join(e.changes)}{svs_tag}")
            else:
                print(f"[OK] {e.path}: already {e.to_schema}")
        print(
            f"Summary: total={report.total_files}, changed={report.changed_files}, "
            f"already_v02={report.already_v02}, failed={report.failed_files}"
        )
    return 0 if report.ok else 1


def _cmd_simulators(args: argparse.Namespace) -> int:
    from .sim import detect_simulators

    info = detect_simulators()
    if args.json:
        print(json.dumps(info, indent=2, ensure_ascii=False))
        return 0
    for name, meta in info.items():
        status = f"available ({meta['binary']})" if meta["available"] else "not found"
        print(f"{name:10s} ext={meta['netlist_ext']:5s} {status}")
    return 0



def _cmd_measure_serdes(args: argparse.Namespace) -> int:
    from .measure import read_transient_series
    from .measure_serdes import extract_rising_edges, measure_nrz_eye, measure_pll_lock, measure_tone_nonuniform, prbs7
    from .raw_parser import parse_raw_file

    try:
        sigs = [args.signal, args.ref_signal] if args.mode == "pll-lock" else [args.signal]
        if args.mode == "pll-lock" and not args.ref_signal:
            raise ValueError("--ref-signal is required for pll-lock mode.")
        t, data = read_transient_series(parse_raw_file(Path(args.raw_file)), sigs)
        y = data[args.signal]
        if args.mode == "eye":
            res = measure_nrz_eye(t, y, prbs7(args.prbs_bits), ui=args.ui, t0=args.t0, first_bit=args.first_bit, phases=args.phases).to_dict()
        elif args.mode == "pll-lock":
            res = measure_pll_lock(
                extract_rising_edges(t, data[args.ref_signal], args.threshold), extract_rising_edges(t, y, args.threshold),
                period=args.period, freq_tol_ppm=args.freq_tol_ppm, hold_s=args.hold,
            ).to_dict()
        else:
            stop = t[-1] if args.stop is None else args.stop
            res = measure_tone_nonuniform(t, y, freq_hz=args.freq_hz, start=args.start, stop=stop).to_dict()
    except (FileNotFoundError, KeyError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2))
    return 0


def _cmd_bench(args: argparse.Namespace) -> int:
    from .bench import format_bench_markdown, run_benchmark_suite
    from .schematic import SchematicCompilerUnavailableError

    try:
        report = run_benchmark_suite(
            suite=args.suite, benchmarks_root=args.benchmarks_root or None, k=args.k, solver=args.solver,
            compiler=args.compiler, external_dir=args.external_dir or None,
            external_cache=args.external_cache or None, fetch_external=bool(args.fetch_external),
            skip_render=bool(getattr(args, "skip_render", False)),
            external_sources=[args.external_source] if getattr(args, "external_source", "") else None,
        )
    except SchematicCompilerUnavailableError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if report["task_count"] == 0:
        print(f"ERROR: Suite '{args.suite}' has 0 tasks under benchmarks root. Pass --benchmarks-root DIR.", file=sys.stderr)
        return 1
    text = format_bench_markdown(report) if args.format == "markdown" else json.dumps(report, indent=2) + "\n"
    if args.output:
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"Wrote benchmark report to {out}")
    else:
        print(text, end="")
    return 0 if report["metrics"]["pass_at_1"] == 1.0 else 1


def _cmd_catalog(args: argparse.Namespace) -> int:
    from .bench import query_subcircuit_catalog

    res = query_subcircuit_catalog(benchmarks_root=args.benchmarks_root or None, query=args.query, motif=args.motif, suite=args.suite, limit=args.limit)
    print(json.dumps(res, indent=2))
    return 0


def _cmd_info(_args: argparse.Namespace) -> int:
    from .schematic import list_schematic_compilers
    from .sim import list_simulators

    print(f"CktIR v{__version__}")
    print(f"Registered backends: {', '.join(list_backends())}")
    print(f"Registered simulators: {', '.join(list_simulators())}")
    print(f"Registered schematic compilers: {', '.join(list_schematic_compilers())}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cktir", description="CktIR: Open-source Circuit IR & EDA compiler")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Validate a .ckt.json/.jsonc/.yaml file, its imports, and run ERC checks")
    p_val.add_argument("file", help="Path to root CktIR file")
    p_val.add_argument("--json", action="store_true", help="Output JSON diagnostics")
    p_val.add_argument("--strict", action="store_true", help="Treat warnings as errors (exit non-zero)")
    p_val.set_defaults(func=_cmd_validate)

    p_net = sub.add_parser("netlist", help="Compile a CktIR design to a target netlist")
    p_net.add_argument("file", help="Path to root CktIR file")
    p_net.add_argument("-b", "--backend", default="spice", help="Backend plugin name (default: spice)")
    p_net.add_argument("-o", "--output", default="", help="Optional output file path")
    p_net.set_defaults(func=_cmd_netlist)

    p_ren = sub.add_parser("render", help="Render an analog schematic SVG")
    p_ren.add_argument("file", help="Path to root CktIR file")
    p_ren.add_argument("-m", "--module", default="", help="Module name (defaults to root module)")
    p_ren.add_argument("-o", "--output", default="", help="Output SVG file path")
    p_ren.add_argument("--dc-op", default="", help="Optional .dc_op.json sidecar path for DC voltage overlays")
    p_ren.add_argument("--instance", default="", help="Optional hierarchical instance prefix in .dc_op.json (e.g. X_DUT)")
    p_ren.add_argument("--solver", choices=["grid", "sa", "milp"], default="grid", help="Placement solver: grid (default), sa, or milp")
    p_ren.add_argument("--compiler", default="default", help="Schematic compiler plugin name (default: auto-discover, e.g. flow)")
    p_ren.set_defaults(func=_cmd_render)

    p_fmt = sub.add_parser("fmt", help="Format a .ckt.json file and normalize engineering suffixes")
    p_fmt.add_argument("file", help="Path to .ckt.json file")
    p_fmt.add_argument("-w", "--write", action="store_true", help="Rewrite file in-place")
    p_fmt.add_argument("--check", action="store_true", help="Exit non-zero if file is not formatted")
    p_fmt.add_argument("--no-normalize", action="store_true", help="Keep original numeric literals unchanged")
    p_fmt.set_defaults(func=_cmd_fmt)

    p_sim = sub.add_parser("sim", help="Run progressive SPICE simulation (dry-run / short / full)")
    p_sim.add_argument("file", help="Path to root CktIR testbench file")
    p_sim.add_argument("--mode", choices=["dry-run", "short", "full"], default="full", help="Simulation mode")
    p_sim.add_argument("--sim", "--simulator", dest="simulator", default="ngspice", help="Simulator runner or executable (default: ngspice)")
    p_sim.add_argument("--mpi-ranks", type=int, default=1, help="MPI ranks for parallel runners such as Xyce (default: 1)")
    def _add_pex_args(p: argparse.ArgumentParser, *, req: bool = False) -> None:
        p.add_argument("--pex", **({"required": True} if req else {"default": ""}), help="Extracted RC parasitic .spice file")
        p.add_argument("--pex-subckt", default="", help="Schematic target subcircuit name to replace")
        p.add_argument("--pex-source-subckt", default="", help="Extracted .subckt name inside --pex (requires --pex-subckt)")
    _add_pex_args(p_sim)
    p_sim.add_argument("-b", "--backend", default="spice", help="Netlist backend plugin (default: spice)")
    p_sim.add_argument("--work-dir", default="", help="Optional working directory for netlist/raw/log artifacts")
    p_sim.add_argument("--dc-op-out", default="", help="Optional output path for .dc_op.json sidecar")
    p_sim.add_argument("--json", action="store_true", help="Output JSON summary")
    p_sim.set_defaults(func=_cmd_sim)

    p_idx = sub.add_parser("index", help="Build a 1-line-per-module topological index with Merkle hashes")
    p_idx.add_argument("path", help="Path to a root CktIR file or directory tree")
    p_idx.add_argument("--module", default="", help="Filter index to a specific root module")
    p_idx.add_argument("--depth", type=int, default=None, help="Dependency traversal depth (0 = root only)")
    p_idx.add_argument("--view", choices=("full", "summary", "entries"), default="full", help="Output view mode")
    p_idx.add_argument("-o", "--output", default="", help="Optional output path (e.g. cktir.index.txt)")
    p_idx.add_argument("--json", action="store_true", help="Output JSON index")
    p_idx.set_defaults(func=_cmd_index)

    p_svs = sub.add_parser("svs", help="Verify Schematic-vs-Schematic equivalence via 1-WL isomorphism")
    p_svs.add_argument("file_a", help="Path to reference CktIR design")
    p_svs.add_argument("file_b", help="Path to refactored CktIR design")
    p_svs.add_argument("--ignore-port-names", action="store_true", help="Allow root port renaming and discover bijection")
    p_svs.add_argument("--json", action="store_true", help="Output JSON result")
    p_svs.set_defaults(func=_cmd_svs)

    p_edit = sub.add_parser("edit", help="Guarded AST refactoring commands")
    edit_sub = p_edit.add_subparsers(dest="edit_command", required=True)

    p_set = edit_sub.add_parser("set-device", help="Update device parameters with automatic match-group sync")
    p_set.add_argument("file", help="Path to .ckt.json file")
    p_set.add_argument("ref", help="Target device reference designator")
    p_set.add_argument("params", nargs="+", help="Parameter updates as key=value pairs")
    p_set.add_argument("--no-sync-match", action="store_true", help="Do not propagate updates to matched peers")
    p_set.add_argument("--json", action="store_true", help="Output JSON edit summary")
    p_set.set_defaults(func=_cmd_edit_set_device)

    p_rn = edit_sub.add_parser("rename-net", help="Safely rename an internal net across devices and instances")
    p_rn.add_argument("file", help="Path to .ckt.json file")
    p_rn.add_argument("old_net", help="Existing internal net name")
    p_rn.add_argument("new_net", help="New internal net name")
    p_rn.add_argument("--json", action="store_true", help="Output JSON edit summary")
    p_rn.set_defaults(func=_cmd_edit_rename_net)

    p_mat = sub.add_parser("materialize", help="Materialize native EDA schematic/project files (kicad / ltspice)")
    p_mat.add_argument("file", help="Path to root CktIR file")
    p_mat.add_argument("-b", "--backend", required=True, help="Materializer backend name (e.g. kicad, ltspice)")
    p_mat.add_argument("-o", "--output", default="out_eda", help="Output directory path")
    p_mat.set_defaults(func=_cmd_materialize)

    p_size = sub.add_parser("size", help="Physics-guided open-PDK gm/Id MOSFET sizing helper")
    p_size.add_argument("--kind", choices=["nmos", "pmos"], required=True, help="MOSFET polarity")
    p_size.add_argument("--gmid", type=float, required=True, help="Target gm/Id in 1/V (e.g. 12)")
    p_size.add_argument("--id", required=True, help="Target drain current (e.g. 100u)")
    p_size.add_argument("--l", dest="length", required=True, help="Channel length (e.g. 180n)")
    p_size.add_argument("--pdk", default="sky130", help="Open-PDK preset (default: sky130)")
    p_size.add_argument("--json", action="store_true", help="Output JSON recommendation")
    p_size.set_defaults(func=_cmd_size)

    p_aud = sub.add_parser("audit", help="Audit MOSFET SOA voltage ratings and saturation margin against .dc_op.json")
    p_aud.add_argument("file", help="Path to CktIR module file")
    p_aud.add_argument("--dc-op", required=True, help="Path to .dc_op.json sidecar")
    p_aud.add_argument("--pdk", default="sky130", help="Open-PDK preset (default: sky130)")
    p_aud.add_argument("--min-margin", type=float, default=0.05, help="Minimum |Vds|-Vov margin in V (default: 0.05)")
    p_aud.add_argument("--instance", default="", help="Optional hierarchical instance prefix in .dc_op.json (e.g. X_DUT)")
    p_aud.add_argument("--json", action="store_true", help="Output JSON report")
    p_aud.set_defaults(func=_cmd_audit)

    p_mcp = sub.add_parser("mcp", help="Start the native MCP JSON-RPC 2.0 stdio server")
    p_mcp.set_defaults(func=_cmd_mcp)

    p_srv = sub.add_parser("serve", help="Start the local CktIR Workbench Web Viewer")
    p_srv.add_argument("file", help="Path to CktIR file")
    p_srv.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_srv.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    p_srv.set_defaults(func=_cmd_serve)

    p_meas = sub.add_parser("measure", help="Extract AC, transient step, noise, or PSRR/CMRR metrics from a .raw file")
    p_meas.add_argument("raw_file", help="Path to SPICE .raw file")
    p_meas.add_argument("--kind", choices=["ac", "tran", "noise", "psrr", "cmrr"], default="ac", help="Analysis metric kind (default: ac)")
    p_meas.add_argument("--out", dest="out_node", default="", help="Output node name (required for ac/tran/psrr/cmrr)")
    p_meas.add_argument("--in", dest="in_node", default="", help="Optional input reference node")
    p_meas.add_argument("--supply", default="v_dd", help="Supply voltage source name for DC power (default: v_dd)")
    p_meas.add_argument("--supply-node", default="vdd", help="Supply rail node name (default: vdd)")
    p_meas.add_argument("--settle-tol", type=float, default=0.01, help="Transient settling tolerance fraction (default: 0.01)")
    p_meas.add_argument("--step-time", type=float, default=0.0, help="Transient step start time in seconds (default: 0.0)")
    p_meas.add_argument("--spot-freq", type=float, default=0.0, help="Spot noise frequency in Hz (default: geometric mid-band)")
    p_meas.add_argument("--gain-db", type=float, default=0.0, help="Reference differential gain in dB for PSRR/CMRR")
    p_meas.add_argument("--f-band", type=float, default=1e6, help="Upper frequency bound in Hz for in-band PSRR/CMRR (default: 1e6)")
    p_meas.add_argument("--spec-file", default="", help="Optional .ckt.json file with @spec gates")
    p_meas.add_argument("-o", "--output", default="", help="Optional .metrics.json output path")
    p_meas.add_argument("--json", action="store_true", help="Output JSON metrics")
    p_meas.set_defaults(func=_cmd_measure)

    p_imp = sub.add_parser("import-spice", help="Import a SPICE .sp/.cir netlist into canonical .ckt.json file(s)")
    p_imp.add_argument("spice_file", help="Path to SPICE netlist file")
    p_imp.add_argument("-o", "--output", default="imported_cktir", help="Output directory for .ckt.json files")
    p_imp.add_argument("--decompose", action="store_true", help="Automatically decompose large flat modules into hierarchical sub-blocks")
    p_imp.add_argument("--max-block-devices", type=int, default=40, help="Max devices per sub-block when --decompose is set (default: 40)")
    p_imp.add_argument("--pdk", choices=["auto", "sky130", "gf180mcu", "ihp_sg13g2", "none"], default="auto", help="Open-PDK primitive recognition profile (default: auto)")
    p_imp.set_defaults(func=_cmd_import_spice)

    p_madc = sub.add_parser("measure-adc", help="Compute pure-stdlib Radix-2 FFT ADC dynamic metrics (ENOB/SNDR/SFDR) from a transient .raw file")
    p_madc.add_argument("raw_file", help="Path to SPICE transient .raw file")
    p_madc.add_argument("--signal", required=True, help="Output signal node name (e.g. v_adc)")
    p_madc.add_argument("--clk", default="", help="Optional clock node name for rising/falling edge sampling")
    p_madc.add_argument("--fs", type=float, default=1.0, help="Sampling frequency in Hz (default: 1.0)")
    p_madc.add_argument("--threshold", type=float, default=0.9, help="Clock edge crossing threshold in V (default: 0.9)")
    p_madc.add_argument("--edge", choices=["rising", "falling"], default="rising", help="Clock edge polarity (default: rising)")
    p_madc.add_argument("--window", choices=["hann", "blackman_harris", "rect"], default="hann", help="FFT window (default: hann)")
    p_madc.add_argument("--full-scale", type=float, default=0.0, help="Optional full-scale Vpp reference for dBFS calculation")
    p_madc.add_argument("--spec-file", default="", help="Optional .ckt.json testbench path containing declarative @spec gates")
    p_madc.add_argument("-o", "--output", default="", help="Optional output JSON report path")
    p_madc.set_defaults(func=_cmd_measure_adc)

    p_ms = sub.add_parser("measure-serdes", help="Compute pure-stdlib SerDes eye, PLL lock, or non-uniform tone metrics from .raw")
    p_ms.add_argument("raw_file", help="Path to SPICE transient .raw file")
    p_ms.add_argument("--mode", choices=["eye", "pll-lock", "tone"], required=True)
    p_ms.add_argument("--signal", required=True, help="Target signal node name")
    p_ms.add_argument("--ref-signal", default="", help="Reference clock node for pll-lock mode")
    for flag, typ, dflt in (
        ("--ui", float, 200e-12), ("--t0", float, 0.0), ("--prbs-bits", int, 127), ("--first-bit", int, 16),
        ("--phases", int, 64), ("--threshold", float, 0.9), ("--period", float, 4e-9), ("--freq-tol-ppm", float, 100.0),
        ("--hold", float, 320e-9), ("--freq-hz", float, 1e9), ("--start", float, 0.0), ("--stop", float, None),
    ):
        p_ms.add_argument(flag, type=typ, default=dflt)
    p_ms.set_defaults(func=_cmd_measure_serdes)

    p_cpdk = sub.add_parser("char-pdk", help="Characterize and cache an open-PDK gm/Id LUT via ngspice")
    p_cpdk.add_argument("--pdk", default="sky130", help="Target PDK name (default: sky130)")
    p_cpdk.add_argument("--corner", default="tt", help="Process corner label (default: tt)")
    p_cpdk.add_argument("--temp", type=float, default=27.0, help="Temperature in C (default: 27)")
    p_cpdk.add_argument("--vbs", type=float, default=0.0, help="Body-source bias Vbs in V (default: 0.0)")
    p_cpdk.add_argument("--pdk-root", default="", help="Optional external PDK_ROOT directory or model file")
    p_cpdk.add_argument("--l-grid", default="180n,360n,500n", help="Comma-separated channel lengths")
    p_cpdk.add_argument("--sim", "--simulator", dest="simulator", default="ngspice", help="Simulator runner or binary (default: ngspice)")
    p_cpdk.set_defaults(func=_cmd_char_pdk)

    p_sb = sub.add_parser("sim-batch", help="Run parallel multi-temperature/PVT SPICE simulations")
    p_sb.add_argument("file", help="Path to root CktIR testbench file")
    p_sb.add_argument("--temps", default="-40,27,125", help="Comma-separated temperatures in C")
    p_sb.add_argument("--mode", choices=["dry-run", "short", "full"], default="full")
    p_sb.add_argument("--sim", "--simulator", dest="simulator", default="ngspice", help="Simulator runner or executable (default: ngspice)")
    p_sb.add_argument("--mpi-ranks", type=int, default=1, help="MPI ranks for parallel runners such as Xyce (default: 1)")
    p_sb.add_argument("-b", "--backend", default="spice")
    p_sb.add_argument("--workers", type=int, default=4)
    p_sb.add_argument("--timeout", type=float, default=60.0)
    p_sb.set_defaults(func=_cmd_sim_batch)

    p_mc = sub.add_parser("mc", help="Run seeded parallel Monte Carlo simulations with Gaussian parameter spreads")
    p_mc.add_argument("file", help="Path to CktIR testbench file")
    p_mc.add_argument("--spread", action="append", required=True, help="Parameter spread 'name=nominal:rel_sigma' (repeatable)")
    p_mc.add_argument("--runs", type=int, default=10, help="Number of Monte Carlo samples (default: 10)")
    p_mc.add_argument("--seed", type=int, default=42, help="Random seed for reproducibility (default: 42)")
    p_mc.add_argument("--out", dest="out_node", default="", help="Optional AC output node for gain/BW/PM stats")
    p_mc.add_argument("--in", dest="in_node", default="", help="Optional AC input reference node")
    p_mc.add_argument("--dc-node", default="", help="Optional DC OP node voltage to track")
    p_mc.add_argument("--sim", "--simulator", dest="simulator", default="ngspice", help="Simulator runner or executable (default: ngspice)")
    p_mc.add_argument("--workers", type=int, default=4, help="Max parallel simulator workers (default: 4)")
    p_mc.add_argument("--work-dir", default="", help="Optional simulation output directory")
    p_mc.set_defaults(func=_cmd_mc)

    p_pchk = sub.add_parser("plugin-check", help="Run standardized compliance checks on a BackendPlugin")
    p_pchk.add_argument("backend", help="Registered backend plugin name (e.g. spice, sky130, kicad, xschem, ltspice, rnl)")
    p_pchk.add_argument("file", help="Path to reference CktIR design file")
    p_pchk.set_defaults(func=_cmd_plugin_check)

    p_pex = sub.add_parser("pex-delta", help="Run Pre-Layout vs. Post-Layout PEX simulation and emit FrozenRunSnapshot delta report")
    p_pex.add_argument("file", help="Path to CktIR testbench file")
    _add_pex_args(p_pex, req=True)
    p_pex.add_argument("--out", dest="out_node", required=True, help="Output signal node to measure")
    p_pex.add_argument("--in", dest="in_node", default="", help="Optional input reference node")
    p_pex.add_argument("--kind", choices=["ac", "tran", "adc"], default="ac", help="Analysis metric kind (default: ac)")
    p_pex.add_argument("--sim", "--simulator", dest="simulator", default="ngspice", help="Simulator runner (default: ngspice)")
    p_pex.add_argument("-b", "--backend", default="spice", help="Netlist backend (default: spice)")
    p_pex.add_argument("--pdk", default="sky130", help="PDK manifest for FrozenRunSnapshot (default: sky130)")
    p_pex.add_argument("--work-dir", default="", help="Optional simulation output directory")
    p_pex.add_argument("--json", action="store_true", help="Output JSON delta report")
    p_pex.set_defaults(func=_cmd_pex_delta)

    p_ec = sub.add_parser("export-constraints", help="Export physical layout constraints (ALIGN .const.json, KLayout, or Netgen LVS deck)")
    p_ec.add_argument("file", help="Path to CktIR file")
    p_ec.add_argument("--format", choices=["align", "klayout", "netgen"], default="align", help="Target layout/LVS format (default: align)")
    p_ec.add_argument("-m", "--module", default="", help="Optional submodule name (defaults to root module)")
    p_ec.add_argument("-o", "--output", default="", help="Output file path (align/klayout) or directory (netgen)")
    p_ec.add_argument("--layout-spice", default="layout.spice", help="Layout extracted SPICE filename for Netgen LVS")
    p_ec.add_argument("--setup-file", default="setup.tcl", help="PDK Netgen setup TCL file")
    p_ec.add_argument("--json", action="store_true", help="Output JSON summary")
    p_ec.set_defaults(func=_cmd_export_constraints)

    p_mig = sub.add_parser("migrate", help="Deterministically migrate cktir/v0.1 files to cktir/v0.2 with 1-WL SVS verification")
    p_mig.add_argument("path", help="Path to a CktIR file or directory tree")
    p_mig.add_argument("--check", action="store_true", help="Dry-run check: exit non-zero if any file requires migration")
    p_mig.add_argument("--no-svs", action="store_true", help="Skip 1-WL SVS equivalence check after migration")
    p_mig.add_argument("--no-normalize", action="store_true", help="Preserve original numeric formatting during migration")
    p_mig.add_argument("--json", action="store_true", help="Output JSON migration report")
    p_mig.set_defaults(func=_cmd_migrate)

    p_sims = sub.add_parser("simulators", help="List registered simulator runners and PATH availability")
    p_sims.add_argument("--json", action="store_true", help="Output JSON simulator registry")
    p_sims.set_defaults(func=_cmd_simulators)

    p_bench = sub.add_parser("bench", help="Run standardized v3.0 agent evaluation harness across Pillar 1/2 suites")
    p_bench.add_argument("--suite", choices=["analog_ip", "sar_adc", "external_pdk", "external_rf", "all"], default="analog_ip", help="Benchmark suite")
    p_bench.add_argument("--external-dir", default="", help="Local directory containing external_rf source repo")
    p_bench.add_argument("--external-source", default="", help="Optional source ID filter in external_rf/sources.json")
    p_bench.add_argument("--external-cache", default="", help="Cache directory for on-demand fetched external_rf files")
    p_bench.add_argument("--fetch-external", action="store_true", help="Opt-in on-demand HTTPS fetch for external_rf sources")
    p_bench.add_argument("--k", type=int, default=1, help="Pass@k parameter (default: 1)")
    p_bench.add_argument("--solver", choices=["grid", "sa", "milp"], default="grid", help="Schematic solver")
    p_bench.add_argument("--compiler", default="default", help="Schematic compiler plugin name (default: auto-discover, e.g. flow)")
    p_bench.add_argument("--skip-render", action="store_true", help="Skip schematic rendering and run IR/ERC/SVS checks only")
    p_bench.add_argument("--format", choices=["json", "markdown"], default="markdown", help="Output format")
    p_bench.add_argument("--benchmarks-root", default="", help="Optional benchmarks corpus directory")
    p_bench.add_argument("-o", "--output", default="", help="Optional output file path")
    p_bench.set_defaults(func=_cmd_bench)

    p_cat = sub.add_parser("catalog", help="Query the verified Merkle-hashed subcircuit skill catalog")
    p_cat.add_argument("--query", default="", help="Keyword filter (module, port, motif)")
    p_cat.add_argument("--motif", default="", help="Motif filter (e.g. diff_pair, current_mirror)")
    p_cat.add_argument("--suite", default="", help="Suite filter (analog_ip or sar_adc)")
    p_cat.add_argument("--limit", type=int, default=8, help="Max entries to return")
    p_cat.add_argument("--benchmarks-root", default="", help="Optional benchmarks corpus directory")
    p_cat.set_defaults(func=_cmd_catalog)

    p_info = sub.add_parser("info", help="Show version, registered backends, and simulators")
    p_info.set_defaults(func=_cmd_info)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
