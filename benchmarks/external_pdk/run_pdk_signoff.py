"""Offline & containerized live open-PDK electrical/PEX signoff runner (v3.4.0)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from cktir.backend import emit_netlist
from cktir.index import build_design_index
from cktir.measure import (
    evaluate_specs,
    measure_ac_response,
    measure_dc_power,
    measure_transient_pulse,
    parse_spec_number,
    resolve_specs,
)
from cktir.measure_fft import compute_adc_fft_metrics, measure_transient_adc, sample_at_clock_edges
from cktir.parser import load_design
from cktir.raw_parser import parse_raw_file
from cktir.sdk import create_frozen_run_snapshot, get_builtin_manifest
from cktir.sim import bind_pex_netlist, run_pex_delta, run_simulation

TB_ROOT = Path(__file__).resolve().parent / "testbenches"
NL_ROOT = Path(__file__).resolve().parent / "netlists"

SIGNOFF_CASES: tuple[dict[str, Any], ...] = (
    {
        "id": "gf180_inv1",
        "pdk": "gf180mcu",
        "model_kind": "paired_pre_and_pex",
        "tb": "gf180_inv1_signoff_tb.ckt.json",
        "pex": "gf180_inv1_pex.spice",
        "pex_subckt": "inv1",
        "kind": "tran",
        "out_node": "vout",
        "supply_source": "v_dd",
        "supply_node": "dvdd",
        "pdk_libs": (
            ("gf180mcuD/libs.tech/ngspice/design.ngspice", None),
            ("gf180mcuD/libs.tech/ngspice/sm141064.ngspice", "typical"),
        ),
        "spiceinit_rel": "",
    },
    {
        "id": "ihp_inv_pex",
        "pdk": "ihp_sg13g2",
        "model_kind": "extracted_only",
        "tb": "ihp_inv_pex_signoff_tb.ckt.json",
        "pex": "",
        "pex_subckt": "",
        "kind": "tran",
        "out_node": "vout",
        "supply_source": "v_dd",
        "supply_node": "vdd",
        "pdk_libs": (
            ("ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib", "mos_tt"),
        ),
        "spiceinit_rel": "ihp-sg13g2/libs.tech/ngspice/.spiceinit",
    },
    {
        "id": "sky130_opamp_cascode",
        "pdk": "sky130",
        "model_kind": "schematic_only",
        "tb": "sky130_opamp_cascode_signoff_tb.ckt.json",
        "pex": "",
        "pex_subckt": "",
        "kind": "ac",
        "out_node": "out",
        "supply_source": "v_cc",
        "supply_node": "vcc",
        "pdk_libs": (
            ("sky130A/libs.tech/ngspice/sky130.lib.spice", "tt"),
        ),
        "spiceinit_rel": "sky130A/libs.tech/ngspice/spinit",
    },
    {
        "id": "sky130_sar12_preamp",
        "pdk": "sky130",
        "model_kind": "paired_pre_and_pex",
        "tb": "sky130_sar12_preamp_signoff_tb.ckt.json",
        "pex": "sky130_sar12_preamp_pex.spice",
        "pex_subckt": "preamplifier",
        "kind": "ac",
        "out_node": "out_p",
        "supply_source": "v_dd",
        "supply_node": "vdd",
        "pdk_libs": (
            ("sky130A/libs.tech/ngspice/sky130.lib.spice", "tt"),
            ("sky130A/libs.ref/sky130_fd_sc_hd/spice/sky130_fd_sc_hd.spice", None),
        ),
        "spiceinit_rel": "sky130A/libs.tech/ngspice/spinit",
    },
    {
        "id": "sky130_sar12_adc",
        "pdk": "sky130",
        "model_kind": "schematic_only",
        "tb": "sky130_sar12_adc_fft_tb.ckt.json",
        "pex": "",
        "pex_subckt": "",
        "kind": "sar_fft",
        "out_node": "data",
        "clk_node": "clk_data",
        "n_bits": 12,
        "mux_half_bus": True,
        "fs_hz": 1.25e6,
        "v_thresh": 0.9,
        "supply_source": "v_dd",
        "supply_node": "vdd",
        "pdk_libs": (
            ("sky130A/libs.tech/ngspice/sky130.lib.spice", "tt"),
            ("sky130A/libs.ref/sky130_fd_sc_hd/spice/sky130_fd_sc_hd.spice", None),
        ),
        "spiceinit_rel": "sky130A/libs.tech/ngspice/spinit",
    },
)


def _find_pdk_root() -> Path | None:
    for cand in (os.environ.get("PDK_ROOT", "").strip(), "/foss/pdks"):
        if cand and Path(cand).is_dir():
            return Path(cand)
    return None


def _resolve_pdk_directives(pdk_libs: tuple[tuple[str, str | None], ...]) -> tuple[str, ...] | None:
    root = _find_pdk_root()
    if root is None:
        return None
    directives: list[str] = []
    for rel_path, corner in pdk_libs:
        full = root / rel_path
        if not full.is_file():
            return None
        if corner:
            directives.append(f'.lib "{full}" {corner}')
        else:
            directives.append(f'.include "{full}"')
    return tuple(directives)


def _stage_spiceinit(dest_dir: Path, rel_path: str) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    root = _find_pdk_root()
    lines: list[str] = ["set ngbehavior=hsa", "set ng_nomodcheck"]
    if root and rel_path:
        src = root / rel_path
        osdi_dir = src.parent / "osdi"
        if osdi_dir.is_dir():
            for osdi_file in sorted(osdi_dir.glob("*.osdi")):
                lines.append(f"osdi {osdi_file}")
    (dest_dir / ".spiceinit").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _collect_log_tail(work_dir: Path) -> str:
    parts: list[str] = []
    for lf in sorted(work_dir.rglob("*.log")):
        parts.append(f"--- {lf.relative_to(work_dir)} ---\n" + lf.read_text(encoding="utf-8", errors="replace")[-1200:])
    return "\n".join(parts)


def _sha256_file(path: Path | None) -> str:
    if path is None or not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _ngspice_version() -> str:
    try:
        cp = subprocess.run(["ngspice", "--version"], capture_output=True, text=True, timeout=5)
        for ln in (cp.stdout + "\n" + cp.stderr).splitlines():
            if "ngspice" in ln.lower() and any(ch.isdigit() for ch in ln):
                return ln.strip()[:80]
    except Exception:
        pass
    return "container"


def _root_merkle(design: Any) -> str:
    if not design.ok:
        return "invalid_design"
    entries = build_design_index(design)
    return next((e.merkle_hash for e in entries if e.name == design.root.name), "unknown")


def _pulse_params(design: Any) -> tuple[float, float, float, float]:
    for dev in design.root.devices.values():
        if dev.kind == "vsrc" and dev.variant == "pulse":
            v0, _ = parse_spec_number(dev.params.get("v0", "0"))
            v1, _ = parse_spec_number(dev.params.get("v1", "0"))
            td, _ = parse_spec_number(dev.params.get("td", "0"))
            tr, _ = parse_spec_number(dev.params.get("tr", "0"))
            pw, _ = parse_spec_number(dev.params.get("pw", "0"))
            if None not in (v0, v1, td, tr, pw):
                return abs(float(v1) - float(v0)), float(td), float(tr), float(pw)
    raise ValueError(f"Module '{design.root.name}' is missing a vsrc.pulse stimulus.")


def _measure_mux_sar_fft(rf: Any, case: dict[str, Any]) -> dict[str, Any]:
    """Reconstruct 12-bit codes from 6-bit dual-edge bus (rising=MSB[5:0], falling=LSB[5:0]) and compute FFT."""
    from cktir.measure import _find_var_series

    tran_plot = next(
        (p for p in rf.plots if "transient" in p.plotname.lower() or "time" in p.data),
        None,
    )
    if tran_plot is None:
        return {}
    times = [float(v.real) if isinstance(v, complex) else float(v) for v in _find_var_series(tran_plot.data, "time")]
    clk = [
        float(v.real) if isinstance(v, complex) else float(v)
        for v in _find_var_series(tran_plot.data, str(case.get("clk_node", "clk_data")))
    ]
    if not times or not clk:
        return {}
    thresh = float(case.get("v_thresh", 0.9))
    bus = str(case.get("out_node", "data"))
    half_bits = int(case.get("n_bits", 12)) // 2
    msb_series: list[list[int]] = []
    lsb_series: list[list[int]] = []
    for b in range(half_bits):
        sig = [
            float(v.real) if isinstance(v, complex) else float(v)
            for v in _find_var_series(tran_plot.data, f"{bus}[{b}]")
        ]
        if not sig:
            return {}
        r_vals = sample_at_clock_edges(times, sig, clk, threshold=thresh, edge="rising")
        f_vals = sample_at_clock_edges(times, sig, clk, threshold=thresh, edge="falling")
        msb_series.append([1 if v >= thresh else 0 for v in r_vals])
        lsb_series.append([1 if v >= thresh else 0 for v in f_vals])

    n_codes = min(min(len(s) for s in msb_series), min(len(s) for s in lsb_series))
    if n_codes < 8:
        return {}
    codes: list[float] = []
    for i in range(n_codes):
        msb = sum(msb_series[b][i] << b for b in range(half_bits))
        lsb = sum(lsb_series[b][i] << b for b in range(half_bits))
        codes.append(float((msb << half_bits) | lsb))
    full_scale = float((1 << (half_bits * 2)) - 1)
    fft_res = compute_adc_fft_metrics(
        codes,
        fs_hz=float(case.get("fs_hz", 1.25e6)),
        window=str(case.get("window", "rectangular")),
        full_scale_vpp=full_scale,
    )
    return fft_res.to_dict() if hasattr(fft_res, "to_dict") else {
        "n_fft": fft_res.n_fft,
        "fs_hz": fft_res.fs_hz,
        "fin_bin": fft_res.fin_bin,
        "fin_hz": fft_res.fin_hz,
        "sndr_db": fft_res.sndr_db,
        "enob": fft_res.enob,
        "sfdr_db": fft_res.sfdr_db,
        "snr_db": fft_res.snr_db,
        "thd_db": fft_res.thd_db,
    }


def evaluate_raw_case(
    case: dict[str, Any],
    design: Any,
    raw_path: Path,
    *,
    sim_ok: bool = True,
    spec_override: Sequence[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    """Measure a single-run .raw artifact and evaluate declarative specs strictly."""
    eff_specs = resolve_specs(design.root, spec_override)
    raw_sha = _sha256_file(raw_path)
    measurements: dict[str, Any] = {}
    extra_ok = True

    if sim_ok and raw_path.is_file():
        rf = parse_raw_file(raw_path)
        if case["kind"] == "tran":
            vdd_v, td, tr, pw = _pulse_params(design)
            pm = measure_transient_pulse(rf, case["out_node"], vdd_v=vdd_v, td=td, tr=tr, pw=pw)
            measurements.update(pm)
            extra_ok = bool(pm["swing_ok"] and pm["has_both_edges"])
        elif case["kind"] == "ac":
            ac = measure_ac_response(rf, case["out_node"])
            measurements.update(ac.to_dict())
            p_dc = measure_dc_power(
                rf,
                supply_source=case.get("supply_source", "v_dd"),
                supply_node=case.get("supply_node", "vdd"),
            )
            if p_dc is not None:
                measurements["dc_power_w"] = round(p_dc, 9)
        elif case["kind"] == "sar_fft":
            if case.get("mux_half_bus"):
                fft_dict = _measure_mux_sar_fft(rf, case)
            else:
                fft_m = measure_transient_adc(
                    raw_path,
                    signal_node=case["out_node"],
                    clk_node=str(case.get("clk_node", "")),
                    fs_hz=float(case.get("fs_hz", 1.0)),
                    threshold=float(case.get("v_thresh", 0.9)),
                )
                fft_dict = {
                    "n_fft": fft_m.n_fft,
                    "sndr_db": fft_m.sndr_db,
                    "enob": fft_m.enob,
                    "sfdr_db": fft_m.sfdr_db,
                    "thd_db": fft_m.thd_db,
                }
            measurements.update(fft_dict)
            extra_ok = bool(measurements.get("enob") is not None and (measurements.get("n_fft") or 0) >= 8)
    else:
        extra_ok = False

    numeric_meas = {
        k: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        for k, v in measurements.items()
    }
    spec_report = evaluate_specs(eff_specs, numeric_meas, run_complete=sim_ok, source_sha256=raw_sha)
    passed = bool(sim_ok and extra_ok and spec_report["all_passed"])
    return measurements, spec_report, passed


def run_signoff(
    *,
    live_pdk: bool = False,
    strict_live: bool = False,
    out_dir: Path | None = None,
    spec_overrides: dict[str, Sequence[dict[str, Any]]] | None = None,
    case_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    out = out_dir or Path("/tmp/cktir_pdk_signoff")
    out.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    all_ok = True
    ng_ver = _ngspice_version() if (live_pdk and shutil.which("ngspice")) else "offline"

    selected_cases = (
        tuple(c for c in SIGNOFF_CASES if c['id'] in set(case_ids))
        if case_ids
        else SIGNOFF_CASES
    )
    for case in selected_cases:
        tb_path = TB_ROOT / case["tb"]
        design = load_design(tb_path)
        netlist = emit_netlist(design, backend="spice") if design.ok else ""
        deck_sha = hashlib.sha256(netlist.encode("utf-8")).hexdigest() if netlist else ""
        pex_bound = False
        bound_subckt = ""
        if design.ok and case["pex"]:
            pex_path = NL_ROOT / case["pex"]
            _bound_sp, bound_subckt = bind_pex_netlist(netlist, pex_path, target_subckt=case["pex_subckt"])
            pex_bound = bool(bound_subckt)

        rec: dict[str, Any] = {
            "id": case["id"],
            "case_id": case["id"],
            "pdk": case["pdk"],
            "model_kind": case["model_kind"],
            "erc_ok": bool(design.ok),
            "netlist_lines": len(netlist.splitlines()),
            "pex_bound": pex_bound,
            "bound_subckt": bound_subckt,
            "live_status": "offline-verified",
            "simulation_ok": False,
            "measurements": {},
            "spec_report": None,
            "passed": False,
        }

        override = (spec_overrides or {}).get(case["id"])

        if live_pdk and design.ok:
            directives = _resolve_pdk_directives(case["pdk_libs"])
            if shutil.which("ngspice") is None or not directives:
                rec["live_status"] = "skipped-missing-pdk-or-ngspice"
                if strict_live:
                    all_ok = False
            else:
                case_work = out / case["id"]
                raw_hashes: dict[str, str] = {}
                if case["pex"]:
                    _stage_spiceinit(case_work / "pre", case.get("spiceinit_rel", ""))
                    _stage_spiceinit(case_work / "pex", case.get("spiceinit_rel", ""))
                    delta = run_pex_delta(
                        design,
                        NL_ROOT / case["pex"],
                        kind=case["kind"],
                        out_node=case["out_node"],
                        pex_subckt=case["pex_subckt"],
                        specs=override,
                        pdk=case["pdk"],
                        work_dir=case_work,
                        extra_directives=directives,
                    )
                    pre_ok = bool(delta.pre_spec_report and delta.pre_spec_report.get("all_passed"))
                    pex_ok = bool(delta.pex_spec_report and delta.pex_spec_report.get("all_passed"))
                    pre_swing = (delta.pre_metrics.get("swing_ratio") or 0.0) >= 0.8
                    pex_swing = (delta.pex_metrics.get("swing_ratio") or 0.0) >= 0.8
                    pre_edges = (delta.pre_metrics.get("rising_edges") or 0.0) >= 1 and (
                        delta.pre_metrics.get("falling_edges") or 0.0
                    ) >= 1
                    pex_edges = (delta.pex_metrics.get("rising_edges") or 0.0) >= 1 and (
                        delta.pex_metrics.get("falling_edges") or 0.0
                    ) >= 1
                    passed = bool(delta.ok and pre_ok and pex_ok and pre_swing and pex_swing and pre_edges and pex_edges)
                    rec["simulation_ok"] = bool(delta.pre_metrics and delta.pex_metrics)
                    rec["measurements"] = {"pre": delta.pre_metrics, "pex": delta.pex_metrics, "deltas": delta.deltas}
                    rec["spec_report"] = {"pre": delta.pre_spec_report, "pex": delta.pex_spec_report}
                    rec["passed"] = passed
                    rec["live_status"] = "passed" if passed else "failed"
                    rec["pex_delta"] = delta.to_dict()
                    raw_hashes = {
                        "pre_raw_sha256": _sha256_file(next((case_work / "pre").glob("*.raw"), None)),
                        "pex_raw_sha256": _sha256_file(next((case_work / "pex").glob("*.raw"), None)),
                    }
                    if not passed:
                        rec["log_tail"] = _collect_log_tail(case_work)
                    all_ok = all_ok and passed
                else:
                    _stage_spiceinit(case_work, case.get("spiceinit_rel", ""))
                    sim_res = run_simulation(
                        design,
                        mode="full",
                        work_dir=case_work,
                        extra_directives=directives,
                    )
                    rec["simulation_ok"] = bool(sim_res.ok)
                    raw_path = Path(sim_res.raw_path) if sim_res.raw_path else case_work / "missing.raw"
                    raw_hashes = {"raw_sha256": _sha256_file(raw_path)}
                    meas, spec_rep, passed = evaluate_raw_case(
                        case, design, raw_path, sim_ok=bool(sim_res.ok), spec_override=override
                    )
                    rec["measurements"] = meas
                    rec["spec_report"] = spec_rep
                    rec["passed"] = passed
                    rec["live_status"] = "passed" if passed else "failed"
                    if not passed:
                        rec["errors"] = list(getattr(sim_res, "errors", ()))
                        rec["log_tail"] = _collect_log_tail(case_work)
                    all_ok = all_ok and passed

                snap = create_frozen_run_snapshot(
                    ir_merkle_hash=_root_merkle(design),
                    manifest=get_builtin_manifest(case["pdk"]),
                    simulator="ngspice",
                    simulator_version=ng_ver,
                    solver_options={
                        "live_pdk": True,
                        "model_kind": case["model_kind"],
                        "directives": list(directives),
                        "deck_sha256": deck_sha,
                        **raw_hashes,
                    },
                    verdicts={
                        "status": rec["live_status"],
                        "simulation_ok": rec["simulation_ok"],
                        "passed": rec["passed"],
                        "measurements": rec["measurements"],
                        "spec_report": rec["spec_report"],
                    },
                    track_override="process_exact_pex" if case["pex"] else "process_exact",
                )
                (out / f"{case['id']}_snapshot.json").write_text(
                    json.dumps(snap.to_dict(), indent=2) + "\n", encoding="utf-8"
                )
        else:
            ok_offline = bool(design.ok and (pex_bound if case["pex"] else True))
            rec["passed"] = ok_offline
            all_ok = all_ok and ok_offline

        results.append(rec)

    report = {
        "$schema": "cktir/pdk_signoff_report/v2",
        "mode": "live_pdk" if live_pdk else "offline_check",
        "all_ok": all_ok,
        "cases": results,
    }
    (out / "signoff_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run CktIR open-PDK electrical & PEX signoff checks.")
    ap.add_argument("--live-pdk", action="store_true", help="Run live ngspice against $PDK_ROOT foundry models")
    ap.add_argument("--strict-live", action="store_true", help="Fail if any live PDK case is skipped")
    ap.add_argument("--out", default="/tmp/cktir_pdk_signoff", help="Output directory for signoff artifacts")
    ap.add_argument("--case", action="append", dest="cases", help="Filter to specific signoff case ID(s)")
    args = ap.parse_args(argv)
    rep = run_signoff(live_pdk=args.live_pdk, strict_live=args.strict_live, out_dir=Path(args.out), case_ids=args.cases)
    print(json.dumps(rep, indent=2))
    return 0 if rep["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
