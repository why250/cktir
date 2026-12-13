"""Offline & containerized live open-PDK electrical/PEX signoff runner (v3.7.0)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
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
from cktir.measure_fft import compute_adc_fft_metrics, measure_transient_adc
from cktir.parser import load_design
from cktir.raw_parser import parse_raw_file
from cktir.sdk import create_frozen_run_snapshot, get_builtin_manifest
from cktir.sim import PexDeltaReport, bind_pex_netlist, run_pex_delta, run_simulation

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from sar12_deck import inspect_sar12_deck, prepare_sar12_deck  # noqa: E402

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
        "required_samples": 256,
        "expected_bin": 67,
        "fs_rel_tol": 0.001,
        "supply_source": "v_dd",
        "supply_node": "vdd",
        "pdk_libs": (
            ("sky130A/libs.tech/ngspice/sky130.lib.spice", "tt"),
            ("sky130A/libs.ref/sky130_fd_sc_hd/spice/sky130_fd_sc_hd.spice", None),
        ),
        "spiceinit_rel": "sky130A/libs.tech/ngspice/spinit",
    },
)


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _select_cases(case_ids: Sequence[str] | None) -> tuple[dict[str, Any], ...]:
    """Validate and resolve requested signoff case IDs before execution."""
    if case_ids is None:
        return SIGNOFF_CASES
    if len(case_ids) == 0:
        raise ValueError("Empty --case selection; omit --case to run all cases.")
    by_id = {c["id"]: c for c in SIGNOFF_CASES}
    unknown = [cid for cid in case_ids if cid not in by_id]
    if unknown:
        valid = ", ".join(by_id)
        raise ValueError(f"Unknown signoff case ID(s): {', '.join(repr(u) for u in unknown)}. Valid: {valid}")
    seen: set[str] = set()
    selected: list[dict[str, Any]] = []
    for cid in case_ids:
        if cid not in seen:
            seen.add(cid)
            selected.append(by_id[cid])
    return tuple(selected)


def _paired_passes(kind: str, delta: PexDeltaReport) -> bool:
    """Judge paired pre-layout vs PEX runs by their own analysis measurements and spec reports."""
    if not delta.ok:
        return False
    pre_ok = bool(delta.pre_spec_report and delta.pre_spec_report.get("all_passed"))
    pex_ok = bool(delta.pex_spec_report and delta.pex_spec_report.get("all_passed"))
    if not (pre_ok and pex_ok):
        return False
    if kind == "tran":
        for metrics in (delta.pre_metrics, delta.pex_metrics):
            if not _is_finite_number(metrics.get("swing_ratio")) or float(metrics["swing_ratio"]) < 0.8:
                return False
            if not _is_finite_number(metrics.get("rising_edges")) or float(metrics["rising_edges"]) < 1.0:
                return False
            if not _is_finite_number(metrics.get("falling_edges")) or float(metrics["falling_edges"]) < 1.0:
                return False
        return True
    if kind == "ac":
        for metrics in (delta.pre_metrics, delta.pex_metrics):
            if not _is_finite_number(metrics.get("dc_gain_db")):
                return False
            if not _is_finite_number(metrics.get("ugbw_hz")):
                return False
        return True
    return False


def _detect_unbound_dut(design: Any) -> str | None:
    """Return the DUT module name if a top-level instance targets an empty blackbox/macro module."""
    if not design or not design.ok:
        return None
    for inst in design.root.instances.values():
        target = design.modules.get(inst.module_name)
        if target is not None and not target.devices and not target.instances:
            return target.name
    return None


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
    if "sky130" in rel_path.lower():
        lines.extend(["set skywaterpdk", "option noinit", "option klu"])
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


def _find_edge_times(times: list[float], clk: list[float], threshold: float) -> tuple[list[tuple[float, int, float]], list[tuple[float, int, float]]]:
    """Return (rising, falling) crossing tuples of (t_cross, seg_idx, alpha)."""
    rising: list[tuple[float, int, float]] = []
    falling: list[tuple[float, int, float]] = []
    for i in range(1, min(len(times), len(clk))):
        c0, c1 = clk[i - 1], clk[i]
        if c0 < threshold <= c1:
            alpha = (threshold - c0) / (c1 - c0) if c1 != c0 else 0.0
            rising.append((times[i - 1] + alpha * (times[i] - times[i - 1]), i, alpha))
        elif c0 > threshold >= c1:
            alpha = (threshold - c0) / (c1 - c0) if c1 != c0 else 0.0
            falling.append((times[i - 1] + alpha * (times[i] - times[i - 1]), i, alpha))
    return rising, falling


def _interp_at(sig: list[float], idx: int, alpha: float) -> float:
    return sig[idx - 1] + alpha * (sig[idx] - sig[idx - 1])


def _measure_mux_sar_fft(rf: Any, case: dict[str, Any]) -> dict[str, Any]:
    """Pair rising/falling clock edges, verify timing, reconstruct 12-bit codes, and compute FFT."""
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
    bus_sigs: list[list[float]] = []
    for b in range(half_bits):
        sig = [
            float(v.real) if isinstance(v, complex) else float(v)
            for v in _find_var_series(tran_plot.data, f"{bus}[{b}]")
        ]
        if not sig or len(sig) != len(times):
            return {}
        bus_sigs.append(sig)

    rising, falling = _find_edge_times(times, clk, thresh)
    if not rising or not falling:
        return {}

    # Pair each rising edge strictly with its immediately following falling edge before the next rising edge
    cycles: list[tuple[tuple[float, int, float], tuple[float, int, float]] | None] = []
    f_idx = 0
    n_f = len(falling)
    for r_i, r_edge in enumerate(rising):
        t_r = r_edge[0]
        t_r_next = rising[r_i + 1][0] if r_i + 1 < len(rising) else math.inf
        while f_idx < n_f and falling[f_idx][0] <= t_r:
            f_idx += 1
        matched: list[tuple[float, int, float]] = []
        scan = f_idx
        while scan < n_f and falling[scan][0] < t_r_next:
            matched.append(falling[scan])
            scan += 1
        if len(matched) == 1:
            cycles.append((r_edge, matched[0]))
            f_idx = scan
        else:
            cycles.append(None)

    req_n = int(case["required_samples"]) if case.get("required_samples") is not None else None
    timing_ok = True
    timing_error = ""

    if req_n is not None:
        if len(cycles) < req_n:
            return {
                "n_codes": sum(1 for c in cycles if c is not None),
                "timing_ok": False,
                "timing_error": f"insufficient_samples:{len(cycles)}<{req_n}",
            }
        window_cycles = cycles[-req_n:]
        if any(c is None for c in window_cycles):
            return {
                "n_codes": sum(1 for c in window_cycles if c is not None),
                "timing_ok": False,
                "timing_error": "missing_interior_falling_edge",
            }
        selected = [c for c in window_cycles if c is not None]
    else:
        # Generic path: take trailing contiguous valid pairs
        trailing: list[tuple[tuple[float, int, float], tuple[float, int, float]]] = []
        for c in reversed(cycles):
            if c is None:
                break
            trailing.append(c)
        selected = list(reversed(trailing))
        if len(selected) < 8:
            return {"n_codes": len(selected), "timing_ok": False, "timing_error": "insufficient_samples"}

    # Verify rising-edge period against configured fs_hz within fs_rel_tol
    fs_cfg = float(case.get("fs_hz", 1.25e6))
    fs_rel_tol = float(case.get("fs_rel_tol", 0.001))
    expected_period = 1.0 / fs_cfg
    periods = [selected[i + 1][0][0] - selected[i][0][0] for i in range(len(selected) - 1)]
    if not periods or any(dt <= 0.0 for dt in periods):
        timing_ok = False
        timing_error = "non_positive_clock_period"
        measured_fs = 0.0
    else:
        mean_period = sum(periods) / len(periods)
        measured_fs = 1.0 / mean_period
        if any(abs(dt - expected_period) / expected_period > fs_rel_tol for dt in periods):
            timing_ok = False
            timing_error = "clock_period_out_of_tolerance"

    codes: list[float] = []
    for r_edge, f_edge in selected:
        _, r_i, r_a = r_edge
        _, f_i, f_a = f_edge
        msb = 0
        lsb = 0
        for b in range(half_bits):
            if _interp_at(bus_sigs[b], r_i, r_a) >= thresh:
                msb |= 1 << b
            if _interp_at(bus_sigs[b], f_i, f_a) >= thresh:
                lsb |= 1 << b
        codes.append(float((msb << half_bits) | lsb))

    full_scale = float((1 << (half_bits * 2)) - 1)
    fft_res = compute_adc_fft_metrics(
        codes,
        fs_hz=measured_fs if measured_fs > 0.0 else fs_cfg,
        window=str(case.get("window", "rectangular")),
        full_scale_vpp=full_scale,
    )
    out_dict = fft_res.to_dict() if hasattr(fft_res, "to_dict") else {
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
    out_dict["n_codes"] = len(codes)
    out_dict["edge_pairs"] = len(selected)
    out_dict["measured_fs_hz"] = measured_fs
    out_dict["timing_ok"] = timing_ok
    out_dict["code_vector"] = [int(round(c)) for c in codes]
    out_dict["spectrum"] = {
        "n_fft": out_dict.get("n_fft"),
        "fin_bin": out_dict.get("fin_bin"),
        "enob": out_dict.get("enob"),
        "sndr_db": out_dict.get("sndr_db"),
        "sfdr_db": out_dict.get("sfdr_db"),
        "snr_db": out_dict.get("snr_db"),
        "thd_db": out_dict.get("thd_db"),
    }
    if timing_error:
        out_dict["timing_error"] = timing_error
    return out_dict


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
                    "fin_bin": fft_m.fin_bin,
                    "sndr_db": fft_m.sndr_db,
                    "enob": fft_m.enob,
                    "sfdr_db": fft_m.sfdr_db,
                    "thd_db": fft_m.thd_db,
                    "timing_ok": True,
                }
            measurements.update(fft_dict)
            req_n = case.get("required_samples")
            exp_bin = case.get("expected_bin")
            n_fft = measurements.get("n_fft") or 0
            enob_ok = _is_finite_number(measurements.get("enob"))
            length_ok = (n_fft == int(req_n)) if req_n is not None else (n_fft >= 8)
            timing_ok = bool(measurements.get("timing_ok", True))
            bin_ok = (measurements.get("fin_bin") == int(exp_bin)) if exp_bin is not None else True
            extra_ok = bool(enob_ok and length_ok and timing_ok and bin_ok)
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
    sar12_top: Path | None = None,
    sar12_controller: Path | None = None,
) -> dict[str, Any]:
    selected_cases = _select_cases(case_ids)
    out = out_dir or Path("/tmp/cktir_pdk_signoff")
    out.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    all_ok = True
    ng_ver = _ngspice_version() if (live_pdk and shutil.which("ngspice")) else "offline"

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
            use_sar12_binding = (
                case["id"] == "sky130_sar12_adc"
                and sar12_top is not None
                and sar12_controller is not None
            )
            sar12_assembled: str | None = None
            sar12_meta: dict[str, Any] = {}
            if use_sar12_binding:
                try:
                    sar12_assembled = prepare_sar12_deck(netlist, sar12_top, sar12_controller)
                except ValueError as exc:
                    rec["live_status"] = "invalid-sar12-deck"
                    rec["errors"] = [str(exc)]
                    rec["simulation_ok"] = False
                    rec["passed"] = False
                    all_ok = False
                    results.append(rec)
                    continue
                sar12_info = inspect_sar12_deck(sar12_assembled)
                ctrl_beh = bool(sar12_info["controller_is_behavioral"])
                rec["model_kind"] = (
                    "mixed_signal_behavioral_controller" if ctrl_beh else "transistor_full"
                )
                sar12_meta = {
                    "unresolved_instances": sar12_info["unresolved_instances"],
                    "controller_sha256": _sha256_file(sar12_controller),
                    "controller_is_behavioral": ctrl_beh,
                }
                rec["unresolved_instances"] = sar12_meta["unresolved_instances"]
                rec["controller_sha256"] = sar12_meta["controller_sha256"]
            else:
                unbound_dut = _detect_unbound_dut(design) if not case["pex"] else None
                if unbound_dut is not None:
                    rec["live_status"] = "unbound-dut"
                    rec["unbound_dut"] = unbound_dut
                    rec["simulation_ok"] = False
                    rec["passed"] = False
                    all_ok = False
                    results.append(rec)
                    continue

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
                    passed = _paired_passes(case["kind"], delta)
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
                    if sar12_assembled is not None:
                        lines_sp = sar12_assembled.splitlines()
                        inject_idx = 1 if lines_sp else 0
                        final_deck = "\n".join([*lines_sp[:inject_idx], *directives, *lines_sp[inject_idx:]]) + "\n"
                        deck_sha = hashlib.sha256(final_deck.encode("utf-8")).hexdigest()
                        deck_path = case_work / f"{design.root.name}.full.sp"
                        raw_path = case_work / f"{design.root.name}.full.raw"
                        log_path = case_work / f"{design.root.name}.full.log"
                        deck_path.write_text(final_deck, encoding="utf-8")
                        cp_sar = subprocess.run(
                            ["ngspice", "-b", "-r", str(raw_path), str(deck_path)],
                            cwd=str(case_work),
                            capture_output=True,
                            text=True,
                            timeout=600,
                            check=False,
                        )
                        log_path.write_text(cp_sar.stdout + "\n" + cp_sar.stderr, encoding="utf-8")
                        sim_ok_flag = cp_sar.returncode == 0 and raw_path.is_file()
                        sim_errors = [] if sim_ok_flag else [cp_sar.stderr.strip()[-400:] or f"ngspice exit {cp_sar.returncode}"]
                        rec["deck_sha256"] = deck_sha
                    else:
                        sim_res = run_simulation(
                            design,
                            mode="full",
                            work_dir=case_work,
                            extra_directives=directives,
                        )
                        sim_ok_flag = bool(sim_res.ok)
                        raw_path = Path(sim_res.raw_path) if sim_res.raw_path else case_work / "missing.raw"
                        sim_errors = list(getattr(sim_res, "errors", ()))
                    rec["simulation_ok"] = sim_ok_flag
                    raw_hashes = {"raw_sha256": _sha256_file(raw_path)}
                    rec["raw_sha256"] = raw_hashes["raw_sha256"]
                    meas, spec_rep, passed = evaluate_raw_case(
                        case, design, raw_path, sim_ok=sim_ok_flag, spec_override=override
                    )
                    rec["measurements"] = meas
                    rec["spec_report"] = spec_rep
                    rec["passed"] = passed
                    rec["live_status"] = "passed" if passed else "failed"
                    if not passed:
                        rec["errors"] = sim_errors
                        rec["log_tail"] = _collect_log_tail(case_work)
                    all_ok = all_ok and passed

                track = (
                    "process_exact_pex"
                    if case["pex"]
                    else ("functional_equiv" if sar12_meta.get("controller_is_behavioral") else "process_exact")
                )
                snap = create_frozen_run_snapshot(
                    ir_merkle_hash=_root_merkle(design),
                    manifest=get_builtin_manifest(case["pdk"]),
                    simulator="ngspice",
                    simulator_version=ng_ver,
                    solver_options={
                        "live_pdk": True,
                        "model_kind": rec["model_kind"],
                        "directives": list(directives),
                        "deck_sha256": deck_sha,
                        **sar12_meta,
                        **raw_hashes,
                    },
                    verdicts={
                        "status": rec["live_status"],
                        "simulation_ok": rec["simulation_ok"],
                        "passed": rec["passed"],
                        "measurements": rec["measurements"],
                        "spec_report": rec["spec_report"],
                    },
                    track_override=track,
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
    ap.add_argument("--sar12-top", type=Path, default=None, help="Approved local SAR12 top SPICE netlist path")
    ap.add_argument("--sar12-controller", type=Path, default=None, help="Approved local SAR12 state_machine SPICE path")
    args = ap.parse_args(argv)
    try:
        rep = run_signoff(
            live_pdk=args.live_pdk,
            strict_live=args.strict_live,
            out_dir=Path(args.out),
            case_ids=args.cases,
            sar12_top=args.sar12_top,
            sar12_controller=args.sar12_controller,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(rep, indent=2))
    return 0 if rep["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
