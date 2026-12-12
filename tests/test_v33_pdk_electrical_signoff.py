"""PR-L1 & H3 tests: Open-PDK electrical & RC PEX signoff testbenches, resolve_specs, and measured verdicts."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from cktir.backend import emit_netlist
from cktir.measure import evaluate_specs, measure_transient_pulse, resolve_specs
from cktir.model import Module
from cktir.parser import load_design, parse_design_dict
from cktir.sim import bind_pex_netlist

REPO_ROOT = Path(__file__).resolve().parents[1]
TB_DIR = REPO_ROOT / "benchmarks" / "external_pdk" / "testbenches"
NL_DIR = REPO_ROOT / "benchmarks" / "external_pdk" / "netlists"
RUNNER = REPO_ROOT / "benchmarks" / "external_pdk" / "run_pdk_signoff.py"


def _load_runner_module() -> Any:
    spec = importlib.util.spec_from_file_location("run_pdk_signoff_mod", RUNNER)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_tran_ascii_raw(path: Path, times: list[float], vout: list[float]) -> None:
    lines = [
        "Title: synthetic_tran",
        "Date: Fri Dec 11 00:00:00 2026",
        "Plotname: Transient Analysis",
        "Flags: real",
        "No. Variables: 2",
        f"No. Points: {len(times)}",
        "Variables:",
        "\t0\ttime\ttime",
        "\t1\tv(vout)\tvoltage",
        "Values:",
    ]
    for i, (t, v) in enumerate(zip(times, vout, strict=True)):
        lines.append(f" {i}\t{t:.12e}")
        lines.append(f"\t{v:.12e}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_ac_ascii_raw(path: Path, freqs: list[float], gains_complex: list[complex]) -> None:
    lines = [
        "Title: synthetic_ac",
        "Date: Fri Dec 11 00:00:00 2026",
        "Plotname: AC Analysis",
        "Flags: complex",
        "No. Variables: 2",
        f"No. Points: {len(freqs)}",
        "Variables:",
        "\t0\tfrequency\tfrequency",
        "\t1\tv(out)\tvoltage",
        "Values:",
    ]
    for i, (f, g) in enumerate(zip(freqs, gains_complex, strict=True)):
        lines.append(f" {i}\t{f:.12e},0.000000000000e+00")
        lines.append(f"\t{g.real:.12e},{g.imag:.12e}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_all_three_open_pdk_signoff_testbenches_compile_cleanly() -> None:
    for tb_name in (
        "gf180_inv1_signoff_tb.ckt.json",
        "ihp_inv_pex_signoff_tb.ckt.json",
        "sky130_opamp_cascode_signoff_tb.ckt.json",
        "sky130_sar12_preamp_signoff_tb.ckt.json",
        "sky130_sar12_adc_fft_tb.ckt.json",
    ):
        design = load_design(TB_DIR / tb_name)
        assert design.ok, f"{tb_name} failed ERC: {[d.to_dict() for d in design.diagnostics]}"
        sp = emit_netlist(design, backend="spice")
        assert ".subckt" in sp.lower()
        assert "xdut" in sp.lower()
        assert len(resolve_specs(design.root)) >= 1

    # Both inverter signoff testbenches must use pulse stimuli (not DC 0)
    for inv_tb in ("gf180_inv1_signoff_tb.ckt.json", "ihp_inv_pex_signoff_tb.ckt.json"):
        design = load_design(TB_DIR / inv_tb)
        vin = design.root.devices["V_IN"]
        assert vin.variant == "pulse", f"{inv_tb} V_IN must be vsrc.pulse"
        assert "PULSE(" in emit_netlist(design, backend="spice")


def test_gf180_signoff_tb_noninvasive_magic_rc_pex_binding() -> None:
    design = load_design(TB_DIR / "gf180_inv1_signoff_tb.ckt.json")
    assert design.ok
    sp = emit_netlist(design, backend="spice")
    bound_sp, bound_sub = bind_pex_netlist(sp, NL_DIR / "gf180_inv1_pex.spice", target_subckt="inv1")
    assert bound_sub.lower() == "inv1"
    assert "[cktir-pex] bound inv1 from gf180_inv1_pex.spice" in bound_sp


def test_resolve_specs_precedence_conflict_and_t_settle_alias() -> None:
    # Top-level specs preserved in parser
    doc_top = {
        "$schema": "cktir/v0.2",
        "module": "TOP_SPEC_MOD",
        "kind": "testbench",
        "devices": {"V1": "vsrc.dc (IN 0) 1.0", "R1": "res (IN 0) 1k"},
        "specs": [{"name": "t_settle_s", "condition": "<= 10n", "unit": "s"}],
    }
    d_top = parse_design_dict(doc_top)
    assert d_top.ok
    assert len(d_top.root.specs) == 1
    assert resolve_specs(d_top.root) == doc_top["specs"]

    # Explicit override wins over module specs
    override = [{"name": "dc_gain_db", "condition": ">= 60", "unit": "dB"}]
    assert resolve_specs(d_top.root, override) == override

    # Identical top-level and sim.specs accepted
    m_same = Module(
        name="SAME",
        specs=[{"name": "t_settle_s", "condition": "<= 10n", "unit": "s"}],
        sim={"specs": [{"name": "t_settle_s", "condition": "<= 10n", "unit": "s"}]},
    )
    assert len(resolve_specs(m_same)) == 1

    # Conflicting top-level and sim.specs rejected
    m_conflict = Module(
        name="CONFLICT",
        specs=[{"name": "t_settle_s", "condition": "<= 10n", "unit": "s"}],
        sim={"specs": [{"name": "t_settle_s", "condition": "<= 20n", "unit": "s"}]},
    )
    with pytest.raises(ValueError, match="Conflicting spec declarations"):
        resolve_specs(m_conflict)

    # Alias resolution: t_settle_s <-> settling_time_s without coercing missing values
    rep_pass = evaluate_specs(
        [{"name": "t_settle_s", "condition": "<= 10n", "unit": "s"}],
        {"settling_time_s": 2.5e-9},
        run_complete=True,
    )
    assert rep_pass["all_passed"] is True
    assert rep_pass["verdicts"][0]["value"] == pytest.approx(2.5e-9)

    rep_missing = evaluate_specs(
        [{"name": "t_settle_s", "condition": "<= 10n", "unit": "s"}],
        {"settling_time_s": None},
        run_complete=True,
    )
    assert rep_missing["all_passed"] is False
    assert rep_missing["verdicts"][0]["judgment"] == "not-evaluated"


def test_pulse_measurement_and_runner_verdicts_strict(tmp_path: Path) -> None:
    runner_mod = _load_runner_module()

    # 1. IHP inverter pulse: real falling & rising transitions with 100% swing -> pass; impossible bound -> fail
    times = [i * 0.1e-9 for i in range(101)]  # 0 to 10n
    vout_good: list[float] = []
    for t in times:
        if t < 1.0e-9:
            vout_good.append(1.2)
        elif t < 1.3e-9:
            vout_good.append(1.2 * (1.0 - (t - 1.0e-9) / 0.3e-9))
        elif t < 5.03e-9:
            vout_good.append(0.0)
        elif t < 5.33e-9:
            vout_good.append(1.2 * ((t - 5.03e-9) / 0.3e-9))
        else:
            vout_good.append(1.2)

    raw_ihp = tmp_path / "ihp_good.raw"
    _write_tran_ascii_raw(raw_ihp, times, vout_good)
    pm = measure_transient_pulse(raw_ihp, "vout", vdd_v=1.2, td=1e-9, tr=30e-12, pw=4e-9)
    assert pm["swing_ok"] is True
    assert pm["has_both_edges"] is True
    assert pm["t_settle_s"] is not None and pm["t_settle_s"] < 1e-9

    ihp_case = next(c for c in runner_mod.SIGNOFF_CASES if c["id"] == "ihp_inv_pex")
    ihp_design = load_design(TB_DIR / ihp_case["tb"])
    meas, rep, passed = runner_mod.evaluate_raw_case(ihp_case, ihp_design, raw_ihp, sim_ok=True)
    assert passed is True
    assert rep["all_passed"] is True
    assert meas["swing_ok"] is True

    # Deliberately impossible bound must fail
    _, rep_imp, passed_imp = runner_mod.evaluate_raw_case(
        ihp_case, ihp_design, raw_ihp, sim_ok=True,
        spec_override=[{"name": "t_settle_s", "condition": "<= 1p", "unit": "s"}],
    )
    assert passed_imp is False
    assert rep_imp["all_passed"] is False

    # Flat DC waveform (no transitions, 0% swing) must fail
    raw_flat = tmp_path / "ihp_flat.raw"
    _write_tran_ascii_raw(raw_flat, times, [1.2] * len(times))
    meas_f, rep_f, passed_f = runner_mod.evaluate_raw_case(ihp_case, ihp_design, raw_flat, sim_ok=True)
    assert passed_f is False
    assert meas_f["swing_ok"] is False
    assert meas_f["has_both_edges"] is False
    assert rep_f["all_passed"] is False

    # 2. SKY130 AC opamp: 60 dB DC gain, 10 MHz UGBW, ~90 deg PM -> pass; impossible gain >= 120 dB -> fail
    freqs = [10.0 ** (i * 0.25) for i in range(33)]  # 1 Hz .. 100 MHz
    gains = [1000.0 / (1.0 + 1j * (f / 10e3)) for f in freqs]  # 60 dB DC gain, f_3dB=10kHz, UGBW~10MHz, PM~90deg
    raw_sky = tmp_path / "sky130_ac.raw"
    _write_ac_ascii_raw(raw_sky, freqs, gains)

    sky_case = next(c for c in runner_mod.SIGNOFF_CASES if c["id"] == "sky130_opamp_cascode")
    sky_design = load_design(TB_DIR / sky_case["tb"])
    _, rep_sky, passed_sky = runner_mod.evaluate_raw_case(sky_case, sky_design, raw_sky, sim_ok=True)
    assert passed_sky is True
    assert rep_sky["all_passed"] is True

    _, rep_sky_imp, passed_sky_imp = runner_mod.evaluate_raw_case(
        sky_case, sky_design, raw_sky, sim_ok=True,
        spec_override=[{"name": "dc_gain_db", "condition": ">= 120", "unit": "dB"}],
    )
    assert passed_sky_imp is False
    assert rep_sky_imp["all_passed"] is False


def test_pdk_signoff_runner_offline_mode(tmp_path: Path) -> None:
    out_dir = tmp_path / "signoff_out"
    res = subprocess.run(
        [sys.executable, str(RUNNER), "--out", str(out_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    report = json.loads((out_dir / "signoff_report.json").read_text(encoding="utf-8"))
    assert report["all_ok"] is True
    assert len(report["cases"]) == 5
    assert {c["pdk"] for c in report["cases"]} == {"gf180mcu", "ihp_sg13g2", "sky130"}
    by_id = {c["case_id"]: c for c in report["cases"]}
    assert by_id["gf180_inv1"]["model_kind"] == "paired_pre_and_pex"
    assert by_id["ihp_inv_pex"]["model_kind"] == "extracted_only"
    assert by_id["sky130_opamp_cascode"]["model_kind"] == "schematic_only"
    assert by_id["sky130_sar12_preamp"]["model_kind"] == "paired_pre_and_pex"
    assert by_id["sky130_sar12_preamp"]["pex_bound"] is True
    assert by_id["sky130_sar12_adc"]["model_kind"] == "schematic_only"
    for c in report["cases"]:
        for key in ("case_id", "model_kind", "simulation_ok", "measurements", "spec_report", "passed"):
            assert key in c


def test_v344_sky130_sar12_dual_edge_mux_fft_signoff_verdict(tmp_path: Path) -> None:
    import math

    runner_mod = _load_runner_module()
    n_fft = 256
    n_win = 67
    fs = 1.25e6
    dt = 1.0 / (fs * 4.0)  # 4 points per sample period: low, rising(MSB), high, falling(LSB)

    times: list[float] = []
    clk_vals: list[float] = []
    bit_vals: list[list[float]] = [[] for _ in range(6)]

    for k in range(n_fft):
        val = 0.5 + 0.499 * math.sin(2.0 * math.pi * n_win * k / n_fft)
        code = max(0, min(4095, round(val * 4095)))
        msb = (code >> 6) & 0x3F
        lsb = code & 0x3F
        t0 = k * 4 * dt
        # Phase 0: clk=0, data=msb (setup before rising edge)
        # Phase 1: clk=1.8 (rising edge samples msb)
        # Phase 2: clk=1.8, data=lsb (setup before falling edge)
        # Phase 3: clk=0 (falling edge samples lsb)
        for sub, (c_v, d_word) in enumerate(((0.0, msb), (1.8, msb), (1.8, lsb), (0.0, lsb))):
            times.append(t0 + sub * dt)
            clk_vals.append(c_v)
            for b in range(6):
                bit_vals[b].append(1.8 if ((d_word >> b) & 1) else 0.0)

    lines = [
        "Title: synthetic_sar12_fft",
        "Date: Sat Dec 12 00:00:00 2026",
        "Plotname: Transient Analysis",
        "Flags: real",
        "No. Variables: 8",
        f"No. Points: {len(times)}",
        "Variables:",
        "	0	time	time",
        "	1	v(clk_data)	voltage",
    ]
    for b in range(6):
        lines.append(f"	{b + 2}	v(data[{b}])	voltage")
    lines.append("Values:")
    for i in range(len(times)):
        lines.append(f" {i}	{times[i]:.12e}")
        lines.append(f"	{clk_vals[i]:.12e}")
        for b in range(6):
            lines.append(f"	{bit_vals[b][i]:.12e}")

    raw_sar = tmp_path / "sar12_fft.raw"
    raw_sar.write_text("\n".join(lines) + "\n", encoding="utf-8")

    sar_case = next(c for c in runner_mod.SIGNOFF_CASES if c["id"] == "sky130_sar12_adc")
    sar_design = load_design(TB_DIR / sar_case["tb"])
    meas, rep, passed = runner_mod.evaluate_raw_case(sar_case, sar_design, raw_sar, sim_ok=True)
    assert passed is True
    assert rep["all_passed"] is True
    assert meas["enob"] >= 11.5
    assert meas["sndr_db"] >= 70.0

    _, rep_imp, passed_imp = runner_mod.evaluate_raw_case(
        sar_case,
        sar_design,
        raw_sar,
        sim_ok=True,
        spec_override=[{"name": "enob", "condition": ">= 13.0", "unit": "bit"}],
    )
    assert passed_imp is False
    assert rep_imp["all_passed"] is False
