"""H6 engineering proof: reversible matched OTA width edit (M1/M2 20u->22u) with Xschem re-extraction."""
from __future__ import annotations

import argparse
import cmath
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from cktir.backend import emit_netlist
from cktir.backend_xschem import XschemBackend, verify_xschem_extraction
from cktir.index import build_design_index
from cktir.measure import evaluate_specs, measure_dc_power, resolve_specs
from cktir.parser import load_design
from cktir.raw_parser import extract_dc_op, parse_raw_file
from cktir.refactor import transact_edits

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_OTA = REPO_ROOT / "benchmarks" / "analog_ip" / "06_fully_diff_ota_cmfb.ckt.json"
SRC_TB = REPO_ROOT / "benchmarks" / "engineering" / "ota_cmfb_tb.ckt.json"


def _root_merkle(path: Path) -> str:
    design = load_design(path)
    assert design.ok, [d.to_dict() for d in design.diagnostics]
    entries = build_design_index(design)
    return next(e.merkle_hash for e in entries if e.name == design.root.name)


def _extract_loop_metrics(freqs: list[float], hs: list[complex]) -> tuple[float, float | None, float | None]:
    """Return (dc_gain_db, ugbw_hz, phase_margin_deg); missing unity crossing leaves PM as None."""
    gains = [20.0 * math.log10(max(abs(h), 1e-30)) for h in hs]
    phases = [math.degrees(cmath.phase(h)) for h in hs]
    unwrapped = [phases[0]]
    for deg in phases[1:]:
        prev = unwrapped[-1]
        unwrapped.append(prev + ((deg - prev + 180.0) % 360.0) - 180.0)

    ugbw: float | None = None
    pm: float | None = None
    for i in range(len(freqs) - 1):
        if gains[i] >= 0.0 > gains[i + 1]:
            t = (0.0 - gains[i]) / (gains[i + 1] - gains[i])
            ugbw = math.exp(math.log(freqs[i]) * (1.0 - t) + math.log(freqs[i + 1]) * t)
            ph = unwrapped[i] * (1.0 - t) + unwrapped[i + 1] * t
            ref_ph = round(unwrapped[0] / 180.0) * 180.0
            pm = 180.0 + (ph - ref_ph)
            break
    return round(gains[0], 4), (round(ugbw, 3) if ugbw is not None else None), (round(pm, 3) if pm is not None else None)


def _measure_ota_revision(tb_path: Path, work_dir: Path) -> dict[str, Any]:
    """Run independent differential and CMFB return-ratio AC sweeps preserving DC bias."""
    if shutil.which("ngspice") is None:
        raise FileNotFoundError("ngspice binary not found on PATH; cannot run OTA AC return-ratio sweeps.")
    work_dir.mkdir(parents=True, exist_ok=True)
    design = load_design(tb_path)
    assert design.ok, [d.to_dict() for d in design.diagnostics]

    # 1. Differential return-ratio sweep (directly from tb_path)
    diff_sp = work_dir / "diff_sweep.sp"
    diff_raw = work_dir / "diff_sweep.raw"
    diff_deck = emit_netlist(design, backend="spice")
    diff_sp.write_text(diff_deck, encoding="utf-8")
    cp_d = subprocess.run(["ngspice", "-b", "-r", str(diff_raw), str(diff_sp)], capture_output=True, text=True, check=False)
    if cp_d.returncode != 0 or not diff_raw.is_file():
        raise RuntimeError(f"Differential sweep failed: {cp_d.stderr[-400:]}")
    rf_d = parse_raw_file(diff_raw)
    nodes_d, _ = extract_dc_op(rf_d)
    ac_d = rf_d.find_plot("ac")
    assert ac_d is not None
    freqs_d = [float(x.real) for x in ac_d.data["frequency"]]
    hs_d = [complex(p) - complex(m) for p, m in zip(ac_d.data["v(outp)"], ac_d.data["v(outm)"], strict=True)]
    diff_gain_db, diff_ugbw_hz, diff_pm_deg = _extract_loop_metrics(freqs_d, hs_d)
    vout_cm_v = round(0.5 * (nodes_d["outp"] + nodes_d["outm"]), 6)
    supply_power_w = measure_dc_power(rf_d, supply_source="v_dd", supply_node="vdd")

    # 2. Independent CMFB return-ratio sweep (AC injected on VCM_REF, differential inputs AC-shorted to DC feedback)
    cm_lines: list[str] = []
    for ln in diff_deck.splitlines():
        low = ln.strip().lower()
        if low.startswith("v_cm "):
            cm_lines.append("V_CM VCM_REF 0 DC 0.9 AC 1")
        elif low.startswith("v_injp "):
            cm_lines.append("V_INJP INP FB_P DC 0")
        elif low.startswith("v_injm "):
            cm_lines.append("V_INJM INM FB_M DC 0")
        elif low.startswith("c_acp ") or low.startswith("c_acm "):
            continue
        else:
            cm_lines.append(ln)
    cm_sp = work_dir / "cm_sweep.sp"
    cm_raw = work_dir / "cm_sweep.raw"
    cm_sp.write_text("\n".join(cm_lines) + "\n", encoding="utf-8")
    cp_c = subprocess.run(["ngspice", "-b", "-r", str(cm_raw), str(cm_sp)], capture_output=True, text=True, check=False)
    if cp_c.returncode != 0 or not cm_raw.is_file():
        raise RuntimeError(f"CMFB sweep failed: {cp_c.stderr[-400:]}")
    rf_c = parse_raw_file(cm_raw)
    ac_c = rf_c.find_plot("ac")
    assert ac_c is not None
    freqs_c = [float(x.real) for x in ac_c.data["frequency"]]
    hs_c = []
    for p, m in zip(ac_c.data["v(outp)"], ac_c.data["v(outm)"], strict=True):
        h_cl = 0.5 * (complex(p) + complex(m))
        hs_c.append(h_cl / (1.0 - h_cl) if abs(1.0 - h_cl) > 1e-12 else complex(1e12, 0.0))
    cm_gain_db, cm_ugbw_hz, cm_pm_deg = _extract_loop_metrics(freqs_c, hs_c)

    metrics = {
        "diff_gain_db": diff_gain_db,
        "diff_ugbw_hz": diff_ugbw_hz,
        "diff_phase_margin_deg": diff_pm_deg,
        "cm_gain_db": cm_gain_db,
        "cm_ugbw_hz": cm_ugbw_hz,
        "cm_phase_margin_deg": cm_pm_deg,
        "vout_cm_v": vout_cm_v,
        "supply_power_w": round(supply_power_w, 9) if supply_power_w is not None else None,
    }
    spec_report = evaluate_specs(resolve_specs(design.root), metrics, run_complete=True)
    return {"metrics": metrics, "spec_report": spec_report}


def _break_one_wire(sch_path: Path, broken_path: Path) -> bool:
    """Remove a single signal wire segment from an Xschem .sch file as a negative control."""
    lines = sch_path.read_text(encoding="utf-8").splitlines()
    removed = False
    out_lines: list[str] = []
    for ln in lines:
        if not removed and ln.startswith("N "):
            removed = True
            continue
        out_lines.append(ln)
    broken_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return removed


def run_ota_workflow(*, out_dir: Path, require_native: bool = False) -> dict[str, Any]:
    """Execute the full reversible matched OTA edit, Xschem extraction SVS, negative control, and rollback."""
    out_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / "disposable_copy"
    work.mkdir(parents=True, exist_ok=True)

    # Copy OTA cell + TB into disposable workspace so repo files are never modified
    ota_copy = work / "06_fully_diff_ota_cmfb.ckt.json"
    tb_copy = work / "ota_cmfb_tb.ckt.json"
    shutil.copy2(SRC_OTA, ota_copy)
    tb_doc = json.loads(SRC_TB.read_text(encoding="utf-8"))
    tb_doc["imports"]["FULLY_DIFF_OTA_CMFB"] = "./06_fully_diff_ota_cmfb.ckt.json"
    tb_copy.write_text(json.dumps(tb_doc, indent=2) + "\n", encoding="utf-8")

    xschem = XschemBackend()
    before_hash = _root_merkle(ota_copy)
    ota_before_design = load_design(ota_copy)
    mat_before = xschem.materialize(ota_before_design, out_dir / "xschem_before")
    sch_before = next(p for p in mat_before if p.suffix == ".sch")
    svs_before = verify_xschem_extraction(
        ota_before_design, sch_before, out_dir / "svs_before", require_native=require_native, allow_port_rename=False
    )
    before_meas = _measure_ota_revision(tb_copy, out_dir / "sim_before")

    # Preview guarded matched edit M1 w: 20u -> 22u (expect M2 synchronized automatically)
    ops = [{"op": "set_device", "ref": "M1", "updates": {"w": "22u"}, "sync_match": True}]
    preview = transact_edits(ota_copy, ops, expected_merkle=before_hash, dry_run=True)
    assert preview.ok and not preview.applied
    assert sorted(preview.updated_targets) == ["M1", "M2"], preview.to_dict()

    # Apply approved diff
    applied = transact_edits(ota_copy, ops, expected_merkle=before_hash, dry_run=False)
    assert applied.ok and applied.applied
    changed_refs = sorted(applied.updated_targets)
    after_hash = _root_merkle(ota_copy)
    assert after_hash != before_hash

    ota_after_design = load_design(ota_copy)
    mat_after = xschem.materialize(ota_after_design, out_dir / "xschem_after")
    sch_after = next(p for p in mat_after if p.suffix == ".sch")
    svs_after = verify_xschem_extraction(
        ota_after_design, sch_after, out_dir / "svs_after", require_native=require_native, allow_port_rename=False
    )
    after_meas = _measure_ota_revision(tb_copy, out_dir / "sim_after")

    # Negative control: break one wire in saved schematic -> extraction SVS must reject
    broken_sch = out_dir / "xschem_after" / "FULLY_DIFF_OTA_CMFB_broken.sch"
    wire_removed = _break_one_wire(sch_after, broken_sch)
    svs_broken = verify_xschem_extraction(
        ota_after_design, broken_sch, out_dir / "svs_broken", require_native=require_native, allow_port_rename=False
    )
    broken_wire_rejected = bool(wire_removed and not svs_broken.equivalent)

    # Deliberately failed spec -> rollback in disposable copy and verify original Merkle hash restored
    impossible_rep = evaluate_specs(
        [{"name": "diff_gain_db", "condition": ">= 120", "unit": "dB"}],
        after_meas["metrics"],
        run_complete=True,
    )
    assert not impossible_rep["all_passed"]
    rollback_ops = [{"op": "set_device", "ref": "M1", "updates": {"w": "20u"}, "sync_match": True}]
    rb = transact_edits(ota_copy, rollback_ops, expected_merkle=after_hash, dry_run=False)
    assert rb.ok and rb.applied
    restored_hash = _root_merkle(ota_copy)

    comparison = {
        "$schema": "cktir/ota_engineering_comparison/v1",
        "conditions": {
            "vdd_v": 1.8,
            "vcm_ref_v": 0.9,
            "vbn_v": 0.7,
            "c_load_f": 1e-12,
            "temp_c": 27.0,
            "corner": "tt_generic_l1",
            "diff_feedback": "L_FBP/L_FBM=1G + C_ACP/C_ACM=1F AC injection on V_INJP/V_INJM",
            "cm_feedback": "Independent AC injection on VCM_REF with closed DC bias (T_cm = H_cm / (1 - H_cm))",
        },
        "before": {"merkle_hash": before_hash, **before_meas},
        "after": {"merkle_hash": after_hash, **after_meas},
        "changed_refs": changed_refs,
        "native_svs": {
            "mode": "native_xschem" if shutil.which("xschem") else "geometric_sch_extractor",
            "before_equivalent": svs_before.equivalent,
            "after_equivalent": svs_after.equivalent,
            "broken_wire_rejected": broken_wire_rejected,
        },
        "rollback_verified": restored_hash == before_hash,
        "restored_hash": restored_hash,
    }
    (out_dir / "comparison.json").write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
    return comparison


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run reversible matched OTA edit & Xschem extraction proof.")
    ap.add_argument("--out", required=True, help="Output directory for disposable copy and comparison.json")
    ap.add_argument("--require-native", action="store_true", help="Fail if native xschem binary is absent")
    args = ap.parse_args(argv)
    comp = run_ota_workflow(out_dir=Path(args.out), require_native=args.require_native)
    print(json.dumps(comp, indent=2))
    ok = (
        comp["changed_refs"] == ["M1", "M2"]
        and comp["native_svs"]["before_equivalent"]
        and comp["native_svs"]["after_equivalent"]
        and comp["native_svs"]["broken_wire_rejected"]
        and comp["rollback_verified"]
        and comp["before"]["spec_report"]["all_passed"]
        and comp["after"]["spec_report"]["all_passed"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
