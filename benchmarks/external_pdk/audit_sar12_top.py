"""Independent SKY130 12-bit SAR ADC top-level schematic connectivity audit (V3)."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from cktir import compile_schematic, import_spice_file, load_design
from cktir.schematic import audit_svg_connectivity, list_schematic_compilers

DEFAULT_SOURCE = Path(__file__).resolve().parent / "netlists" / "sky130_sar12_top_sch.spice"
VALID_COMPILERS = ("flow",)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_top_module(source: Path):
    """Import a SPICE hierarchy or load a .ckt.json root module cleanly."""
    if not source.is_file():
        raise FileNotFoundError(f"Source netlist not found: '{source}'.")
    if source.suffix == ".json" or source.name.endswith(".ckt.json"):
        design = load_design(source)
        if not design.ok:
            raise ValueError(f"Design failed validation: {[d.code for d in design.diagnostics]}")
        return design.root
    with TemporaryDirectory() as tmp:
        out_files = import_spice_file(source, Path(tmp), pdk_profile="sky130")
        target = next((p for p in out_files if p.name == "sar_adc_12bit.ckt.json"), None)
        if target is None:
            if len(out_files) != 1:
                raise ValueError(f"Expected sar_adc_12bit.ckt.json or a single root module, found {[p.name for p in out_files]}")
            target = out_files[0]
        design = load_design(target)
        if not design.ok:
            raise ValueError(f"Imported top failed validation: {[d.code for d in design.diagnostics]}")
        return design.root


def audit_top(
    source: Path,
    compiler: str,
    out_dir: Path,
    *,
    expected_instances: int | None = None,
) -> dict[str, object]:
    """Compile the top-level schematic with the requested compiler and write top.svg + audit.json."""
    if compiler not in VALID_COMPILERS:
        raise ValueError(f"Unsupported compiler '{compiler}'. Expected one of: {', '.join(VALID_COMPILERS)}.")
    available = set(list_schematic_compilers())
    if compiler not in available:
        raise ValueError(
            f"Requested compiler '{compiler}' is not installed (available: {sorted(available)}). "
            "Install cktir[schematic] (cktir-flow>=0.8.0) to run top-level schematic audits."
        )

    source_bytes = source.read_bytes() if source.is_file() else b""
    mod = _load_top_module(source)
    if expected_instances is not None and len(mod.instances) != expected_instances:
        raise ValueError(f"Expected {expected_instances} instances in '{mod.name}', found {len(mod.instances)}.")

    page = compile_schematic(mod, compiler=compiler, solver="grid")
    report = audit_svg_connectivity(page, mod)
    svg_bytes = page.svg.encode("utf-8")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "top.svg").write_bytes(svg_bytes)

    result: dict[str, object] = {
        "$schema": "cktir/sar12_top_audit/v1",
        "source_sha256": _sha256_bytes(source_bytes),
        "module": mod.name,
        "instances": len(mod.instances),
        "compiler": compiler,
        "solver": "grid",
        "opens": sorted(report.opens),
        "shorts": [list(pair) for pair in sorted(report.shorts)],
        "floating_ports": sorted(report.floating_ports),
        "stubs": int(page.metrics.distant_net_stubs),
        "bends": int(page.metrics.wire_bends),
        "hard_gates_passed": bool(page.metrics.hard_gates_passed and report.passed),
        "svg_sha256": _sha256_bytes(svg_bytes),
    }
    (out_dir / "audit.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Independent SKY130 SAR12 top-level schematic audit.")
    ap.add_argument("--source", default=str(DEFAULT_SOURCE), help="Path to SAR12 top SPICE or .ckt.json file")
    ap.add_argument("--compiler", default="flow", help="Schematic compiler plugin name (default: flow)")
    ap.add_argument("--out", required=True, help="Output directory for top.svg and audit.json")
    ap.add_argument("--strict", action="store_true", help="Exit 1 if any connectivity or hard-gate violation is found")
    args = ap.parse_args(argv)

    src = Path(args.source)
    expected_insts = 11 if src.resolve() == DEFAULT_SOURCE.resolve() else None
    try:
        res = audit_top(src, args.compiler, Path(args.out), expected_instances=expected_insts)
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(res, indent=2))
    has_violation = bool(
        res["opens"] or res["shorts"] or res["floating_ports"] or not res["hard_gates_passed"]
    )
    if args.strict and has_violation:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
