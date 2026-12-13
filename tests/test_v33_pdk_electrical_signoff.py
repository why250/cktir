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

    # Capacitive feedthrough overshoot/undershoot spikes outside [0, VDD] must not hide steady-state transitions
    vout_spike = list(vout_good)
    for i, t in enumerate(times):
        if abs(t - 1.0e-9) < 0.06e-9:
            vout_spike[i] = 2.15
        elif abs(t - 1.1e-9) < 0.06e-9:
            vout_spike[i] = -0.98
    raw_spike = tmp_path / "ihp_spike.raw"
    _write_tran_ascii_raw(raw_spike, times, vout_spike)
    pm_spike = measure_transient_pulse(raw_spike, "vout", vdd_v=1.2, td=1e-9, tr=30e-12, pw=4e-9)
    assert pm_spike["has_both_edges"] is True
    assert pm_spike["rising_edges"] >= 1 and pm_spike["falling_edges"] >= 1
    assert pm_spike["t_settle_s"] is not None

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


def _write_mux_sar_raw(
    path: Path,
    *,
    n_samples: int = 256,
    tone_bin: int = 67,
    fs_hz: float = 1.25e6,
    drop_falling_at: int | None = None,
) -> None:
    import math

    dt = 1.0 / (fs_hz * 4.0)
    times: list[float] = []
    clk_vals: list[float] = []
    bit_vals: list[list[float]] = [[] for _ in range(6)]

    for k in range(n_samples):
        val = 0.5 + 0.499 * math.sin(2.0 * math.pi * tone_bin * k / n_samples)
        code = max(0, min(4095, round(val * 4095)))
        msb = (code >> 6) & 0x3F
        lsb = code & 0x3F
        t0 = k * 4 * dt
        phases = [(0.0, msb), (1.8, msb), (1.8, lsb), (0.0, lsb)]
        if drop_falling_at == k:
            # Stay high through phase 3 and next cycle's phase 0 so this cycle has no falling edge
            phases = [(0.0, msb), (1.8, msb), (1.8, lsb), (1.8, lsb)]
        elif drop_falling_at is not None and k == drop_falling_at + 1:
            phases = [(1.8, msb), (1.8, msb), (1.8, lsb), (0.0, lsb)]
        for sub, (c_v, d_word) in enumerate(phases):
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
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_v1_paired_passes_selects_checks_by_analysis_kind() -> None:
    from cktir.sim import PexDeltaReport

    runner_mod = _load_runner_module()
    pass_spec = {"all_passed": True, "verdicts": []}
    fail_spec = {"all_passed": False, "verdicts": []}

    def _mk(kind: str, pre_m: dict[str, Any], pex_m: dict[str, Any], pre_s: Any, pex_s: Any) -> PexDeltaReport:
        return PexDeltaReport(
            ok=True,
            module="TB",
            pex_path="fake.spice",
            bound_subckt="dut",
            simulator="ngspice",
            kind=kind,
            pre_metrics=pre_m,
            pex_metrics=pex_m,
            deltas={},
            pre_spec_report=pre_s,
            pex_spec_report=pex_s,
        )

    # AC paired run passes with gain=36 dB & UGBW=150 MHz and zero synthetic edge/swing fields
    ac_good = _mk("ac", {"dc_gain_db": 36.0, "ugbw_hz": 150e6}, {"dc_gain_db": 35.2, "ugbw_hz": 140e6}, pass_spec, pass_spec)
    assert runner_mod._paired_passes("ac", ac_good) is True

    # Independent pre / pex spec failures or missing metrics must fail
    assert runner_mod._paired_passes(
        "ac", _mk("ac", {"dc_gain_db": 36.0, "ugbw_hz": 150e6}, {"dc_gain_db": 35.2, "ugbw_hz": 140e6}, fail_spec, pass_spec)
    ) is False
    assert runner_mod._paired_passes(
        "ac", _mk("ac", {"dc_gain_db": 36.0, "ugbw_hz": 150e6}, {"dc_gain_db": 35.2, "ugbw_hz": 140e6}, pass_spec, fail_spec)
    ) is False
    assert runner_mod._paired_passes(
        "ac", _mk("ac", {"dc_gain_db": 36.0}, {"dc_gain_db": 35.2, "ugbw_hz": 140e6}, pass_spec, pass_spec)
    ) is False

    # Transient paired run still enforces swing >= 0.8 and both edges
    tran_good = _mk(
        "tran",
        {"swing_ratio": 0.99, "rising_edges": 1, "falling_edges": 1},
        {"swing_ratio": 0.95, "rising_edges": 1, "falling_edges": 1},
        pass_spec,
        pass_spec,
    )
    assert runner_mod._paired_passes("tran", tran_good) is True
    tran_no_edge = _mk(
        "tran",
        {"swing_ratio": 0.99, "rising_edges": 1, "falling_edges": 0},
        {"swing_ratio": 0.95, "rising_edges": 1, "falling_edges": 1},
        pass_spec,
        pass_spec,
    )
    assert runner_mod._paired_passes("tran", tran_no_edge) is False

def test_v1_case_selection_rejects_unknown_mixed_and_empty(tmp_path: Path) -> None:
    runner_mod = _load_runner_module()
    with pytest.raises(ValueError, match="Empty"):
        runner_mod.run_signoff(out_dir=tmp_path / "empty", case_ids=[])
    with pytest.raises(ValueError, match="Unknown"):
        runner_mod.run_signoff(out_dir=tmp_path / "mixed", case_ids=["gf180_inv1", "sky130_sar12_adcc"])

    res_unknown = subprocess.run(
        [sys.executable, str(RUNNER), "--case", "sky130_sar12_adcc", "--out", str(tmp_path / "cli_unknown")],
        capture_output=True, text=True, check=False,
    )
    assert res_unknown.returncode == 2
    res_mixed = subprocess.run(
        [sys.executable, str(RUNNER), "--case", "gf180_inv1", "--case", "unknown", "--out", str(tmp_path / "cli_mixed")],
        capture_output=True, text=True, check=False,
    )
    assert res_mixed.returncode == 2


def test_v1_sar12_fft_rejects_wrong_length_bin_rate_and_missing_falling_edge(tmp_path: Path) -> None:
    runner_mod = _load_runner_module()
    sar_case = next(c for c in runner_mod.SIGNOFF_CASES if c["id"] == "sky130_sar12_adc")
    sar_design = load_design(TB_DIR / sar_case["tb"])

    # Control: 256 samples, bin 67, 1.25 MHz -> PASS
    p_ok = tmp_path / "ok_256.raw"
    _write_mux_sar_raw(p_ok, n_samples=256, tone_bin=67, fs_hz=1.25e6)
    meas_ok, _, pass_ok = runner_mod.evaluate_raw_case(sar_case, sar_design, p_ok, sim_ok=True)
    assert pass_ok is True and meas_ok["fin_bin"] == 67 and meas_ok["timing_ok"] is True

    # 128 samples, bin 13, 1.25 MHz -> REJECT record length
    p_short = tmp_path / "short_128.raw"
    _write_mux_sar_raw(p_short, n_samples=128, tone_bin=13, fs_hz=1.25e6)
    _, _, pass_short = runner_mod.evaluate_raw_case(sar_case, sar_design, p_short, sim_ok=True)
    assert pass_short is False

    # 256 samples, bin 11, 1.25 MHz -> REJECT wrong tone bin
    p_bin = tmp_path / "bin_11.raw"
    _write_mux_sar_raw(p_bin, n_samples=256, tone_bin=11, fs_hz=1.25e6)
    _, _, pass_bin = runner_mod.evaluate_raw_case(sar_case, sar_design, p_bin, sim_ok=True)
    assert pass_bin is False

    # 256 samples, bin 67, 625 kHz -> REJECT wrong clock period
    p_rate = tmp_path / "rate_625k.raw"
    _write_mux_sar_raw(p_rate, n_samples=256, tone_bin=67, fs_hz=625e3)
    meas_rate, _, pass_rate = runner_mod.evaluate_raw_case(sar_case, sar_design, p_rate, sim_ok=True)
    assert pass_rate is False and meas_rate["timing_ok"] is False

    # Missing interior falling edge -> REJECT
    p_drop = tmp_path / "drop_fall.raw"
    _write_mux_sar_raw(p_drop, n_samples=256, tone_bin=67, fs_hz=1.25e6, drop_falling_at=100)
    meas_drop, _, pass_drop = runner_mod.evaluate_raw_case(sar_case, sar_design, p_drop, sim_ok=True)
    assert pass_drop is False and meas_drop["timing_ok"] is False


def test_v1_unbound_sar12_adc_fails_live_mode_and_writes_report(tmp_path: Path) -> None:
    runner_mod = _load_runner_module()
    out_dir = tmp_path / "unbound_live"
    rep = runner_mod.run_signoff(
        live_pdk=True,
        strict_live=True,
        out_dir=out_dir,
        case_ids=["sky130_sar12_adc"],
    )
    assert rep["all_ok"] is False
    assert len(rep["cases"]) == 1
    rec = rep["cases"][0]
    assert rec["live_status"] == "unbound-dut"
    assert rec["simulation_ok"] is False
    assert rec["passed"] is False
    assert (out_dir / "signoff_report.json").is_file()


def _load_sar12_deck_mod():
    import importlib.util

    mod_path = REPO_ROOT / "benchmarks" / "external_pdk" / "sar12_deck.py"
    spec = importlib.util.spec_from_file_location("sar12_deck", mod_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _minimal_state_machine_subckt(
    top_text: str,
    *,
    body: str = "B_CLK CLK_DATA VSS V = 0",
    swap_ports: tuple[str, str] | None = None,
) -> str:
    """Build a port-exact (or deliberately mutated) state_machine subckt from the pinned SAR12 top."""
    lines = top_text.splitlines()
    hdr: list[str] = []
    in_hdr = False
    for ln in lines:
        if ln.strip().lower().startswith(".subckt state_machine"):
            in_hdr = True
            hdr.append(ln)
        elif in_hdr:
            if ln.lstrip().startswith("+"):
                hdr.append(ln)
            else:
                break
    assert hdr, "state_machine header not found in pinned SAR12 top"
    header_text = "\n".join(hdr)
    if swap_ports is not None:
        a, b = swap_ports
        assert a in header_text and b in header_text
        header_text = header_text.replace(a, "__SWAP_TMP__", 1).replace(b, a, 1).replace("__SWAP_TMP__", b, 1)
    return f"{header_text}\n{body}\n.ends state_machine\n"


@pytest.mark.unit
def test_v6_prepare_sar12_deck_valid_and_strips_stale_includes(tmp_path: Path) -> None:
    """V6: prepare_sar12_deck assembles real SAR12 TB + top + controller, strips stale includes, and detects behavioral track."""
    sar12_deck = _load_sar12_deck_mod()
    tb_design = load_design(REPO_ROOT / "benchmarks" / "external_pdk" / "testbenches" / "sky130_sar12_adc_fft_tb.ckt.json")
    assert tb_design.ok
    tb_spice = emit_netlist(tb_design, backend="spice")
    top_path = REPO_ROOT / "benchmarks" / "external_pdk" / "netlists" / "sky130_sar12_top_sch.spice"
    ctrl_path = tmp_path / "state_machine_beh.spice"
    ctrl_path.write_text(
        ".include /stale/abs/path/should_strip.spice\n"
        + _minimal_state_machine_subckt(top_path.read_text(encoding="utf-8")),
        encoding="utf-8",
    )

    assembled = sar12_deck.prepare_sar12_deck(tb_spice, top_path, ctrl_path)
    non_comment = "\n".join(ln for ln in assembled.splitlines() if not ln.lstrip().startswith("*"))
    assert "/opt/pdk/share/pdk/sky130A" not in non_comment
    assert "/stale/abs/path/should_strip.spice" not in non_comment
    info = sar12_deck.inspect_sar12_deck(assembled)
    assert info["unresolved_instances"] == []
    assert info["controller_is_behavioral"] is True
    assert "sar_adc_12bit" in info["defined_subckts"]
    assert "state_machine" in info["defined_subckts"]


@pytest.mark.unit
def test_v6_prepare_sar12_deck_rejects_missing_empty_duplicate_and_swapped_pins(tmp_path: Path) -> None:
    """V6: prepare_sar12_deck strictly rejects missing/empty/duplicate bindings and swapped bus pins."""
    sar12_deck = _load_sar12_deck_mod()
    tb_design = load_design(REPO_ROOT / "benchmarks" / "external_pdk" / "testbenches" / "sky130_sar12_adc_fft_tb.ckt.json")
    tb_spice = emit_netlist(tb_design, backend="spice")
    top_path = REPO_ROOT / "benchmarks" / "external_pdk" / "netlists" / "sky130_sar12_top_sch.spice"
    top_text = top_path.read_text(encoding="utf-8")

    valid_ctrl = tmp_path / "ctrl_ok.spice"
    valid_ctrl.write_text(_minimal_state_machine_subckt(top_text), encoding="utf-8")

    with pytest.raises(ValueError, match="not found"):
        sar12_deck.prepare_sar12_deck(tb_spice, top_path, tmp_path / "missing.spice")

    empty_ctrl = tmp_path / "ctrl_empty.spice"
    empty_ctrl.write_text(_minimal_state_machine_subckt(top_text, body="* comment only"), encoding="utf-8")
    with pytest.raises(ValueError, match="empty body"):
        sar12_deck.prepare_sar12_deck(tb_spice, top_path, empty_ctrl)

    dup_ctrl = tmp_path / "ctrl_dup.spice"
    dup_ctrl.write_text(_minimal_state_machine_subckt(top_text) * 2, encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate"):
        sar12_deck.prepare_sar12_deck(tb_spice, top_path, dup_ctrl)

    swapped_ctrl = tmp_path / "ctrl_swap.spice"
    swapped_ctrl.write_text(
        _minimal_state_machine_subckt(top_text, swap_ports=("VCM_O[10]", "VCM_O[9]")),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="port order mismatch"):
        sar12_deck.prepare_sar12_deck(tb_spice, top_path, swapped_ctrl)

    swapped_top = tmp_path / "top_swap.spice"
    swapped_top.write_text(
        top_text.replace("DATA[5] DATA[4]", "DATA[4] DATA[5]", 1),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="port order mismatch"):
        sar12_deck.prepare_sar12_deck(tb_spice, swapped_top, valid_ctrl)

    unres_ctrl = tmp_path / "ctrl_unres.spice"
    unres_ctrl.write_text(
        _minimal_state_machine_subckt(top_text, body="X_GHOST VDD VSS unknown_local_cell"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Unresolved subcircuit"):
        sar12_deck.prepare_sar12_deck(tb_spice, top_path, unres_ctrl)
