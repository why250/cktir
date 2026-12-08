"""Command-line interface for CktIR."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .backend import emit_netlist, get_backend, list_backends
from .fmt import format_ckt_json
from .index import build_design_index, build_directory_index, format_index_text
from .parser import load_design
from .refactor import rename_net, set_device_params
from .render_svg import render_module_svg
from .sim import SimulatorNotFoundError, run_simulation
from .svs import check_svs


def _cmd_validate(args: argparse.Namespace) -> int:
    design = load_design(args.file)
    has_warnings = any(d.severity == "warning" for d in design.diagnostics)
    passed = design.ok and (not args.strict or not has_warnings)

    if args.json:
        payload = {
            "ok": passed,
            "root": design.root.name,
            "modules": sorted(design.modules),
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
    svg = render_module_svg(target_mod, dc_op=dc_op_nodes)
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
            design,
            mode=args.mode,
            simulator=args.simulator,
            backend=args.backend,
            work_dir=args.work_dir or None,
            dc_op_out=args.dc_op_out or None,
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
    target = Path(args.path)
    entries = build_directory_index(target) if target.is_dir() else build_design_index(load_design(target))
    if args.json:
        output = json.dumps([e.to_dict() for e in entries], indent=2, ensure_ascii=False) + "\n"
    else:
        output = format_index_text(entries)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output, encoding="utf-8")
        print(f"Wrote topological index ({len(entries)} module(s)) to {out_path}")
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
    result = check_svs(design_a, design_b)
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


def _cmd_info(_args: argparse.Namespace) -> int:
    print(f"CktIR v{__version__}")
    print(f"Registered backends: {', '.join(list_backends())}")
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
    p_sim.add_argument("--simulator", default="ngspice", help="Simulator executable (default: ngspice)")
    p_sim.add_argument("-b", "--backend", default="spice", help="Netlist backend plugin (default: spice)")
    p_sim.add_argument("--work-dir", default="", help="Optional working directory for netlist/raw/log artifacts")
    p_sim.add_argument("--dc-op-out", default="", help="Optional output path for .dc_op.json sidecar")
    p_sim.add_argument("--json", action="store_true", help="Output JSON summary")
    p_sim.set_defaults(func=_cmd_sim)

    p_idx = sub.add_parser("index", help="Build a 1-line-per-module topological index with Merkle hashes")
    p_idx.add_argument("path", help="Path to a root CktIR file or directory tree")
    p_idx.add_argument("-o", "--output", default="", help="Optional output path (e.g. cktir.index.txt)")
    p_idx.add_argument("--json", action="store_true", help="Output JSON index")
    p_idx.set_defaults(func=_cmd_index)

    p_svs = sub.add_parser("svs", help="Verify Schematic-vs-Schematic equivalence via 1-WL isomorphism")
    p_svs.add_argument("file_a", help="Path to reference CktIR design")
    p_svs.add_argument("file_b", help="Path to refactored CktIR design")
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

    p_info = sub.add_parser("info", help="Show version and registered backends")
    p_info.set_defaults(func=_cmd_info)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
