"""Command-line interface for CktIR."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .backend import emit_netlist, list_backends
from .fmt import format_ckt_json
from .parser import load_design
from .render_svg import render_module_svg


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
    svg = render_module_svg(target_mod)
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


def _cmd_info(_args: argparse.Namespace) -> int:
    print(f"CktIR v{__version__}")
    print(f"Registered backends: {', '.join(list_backends())}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cktir", description="CktIR: Open-source Circuit IR & EDA compiler")
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="Validate a .ckt.json file, its imports, and run ERC checks")
    p_val.add_argument("file", help="Path to root .ckt.json file")
    p_val.add_argument("--json", action="store_true", help="Output JSON diagnostics")
    p_val.add_argument("--strict", action="store_true", help="Treat warnings as errors (exit non-zero)")
    p_val.set_defaults(func=_cmd_validate)

    p_net = sub.add_parser("netlist", help="Compile a .ckt.json design to a target netlist")
    p_net.add_argument("file", help="Path to root .ckt.json file")
    p_net.add_argument("-b", "--backend", default="spice", help="Backend plugin name (default: spice)")
    p_net.add_argument("-o", "--output", default="", help="Optional output file path")
    p_net.set_defaults(func=_cmd_netlist)

    p_ren = sub.add_parser("render", help="Render a topological SVG preview")
    p_ren.add_argument("file", help="Path to root .ckt.json file")
    p_ren.add_argument("-m", "--module", default="", help="Module name (defaults to root module)")
    p_ren.add_argument("-o", "--output", default="", help="Output SVG file path")
    p_ren.set_defaults(func=_cmd_render)

    p_fmt = sub.add_parser("fmt", help="Format a .ckt.json file and normalize engineering suffixes")
    p_fmt.add_argument("file", help="Path to .ckt.json file")
    p_fmt.add_argument("-w", "--write", action="store_true", help="Rewrite file in-place")
    p_fmt.add_argument("--check", action="store_true", help="Exit non-zero if file is not formatted")
    p_fmt.add_argument("--no-normalize", action="store_true", help="Keep original numeric literals unchanged")
    p_fmt.set_defaults(func=_cmd_fmt)

    p_info = sub.add_parser("info", help="Show version and registered backends")
    p_info.set_defaults(func=_cmd_info)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
