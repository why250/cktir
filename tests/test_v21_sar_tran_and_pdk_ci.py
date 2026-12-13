"""v2.1 regression tests: live ngspice transient ADC FFT -> @spec -> FrozenRunSnapshot, GF180MCU PDK, and SA placement solver."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from cktir.backend import emit_netlist
from cktir.cli import main as cli_main
from cktir.gmid import characterize_pdk_gmid_lut, size_mosfet_gmid
from cktir.measure import evaluate_specs, measure_transient_adc
from cktir.model import Device
from cktir.parser import load_design
from cktir.render_svg import (
    GridSlotPlacementSolver,
    SimulatedAnnealingPlacementSolver,
    compile_schematic,
)
from cktir.sdk import (
    create_frozen_run_snapshot,
    gf180mcu_manifest,
    ihp_sg13g2_manifest,
    sky130_manifest,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SAR_ADC_DIR = REPO_ROOT / "benchmarks" / "sar_adc"
ANALOG_IP_DIR = REPO_ROOT / "benchmarks" / "analog_ip"


@pytest.mark.sim
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_live_ngspice_transient_adc_fft_to_spec_and_frozen_snapshot(tmp_path: Path) -> None:
    """Run real ngspice transient ADC simulation -> .raw -> clock-edge sampling -> stdlib FFT -> @spec -> FrozenRunSnapshot."""
    # Coherent 8-bit ADC transient test: fs=10MHz, N=128 samples, fin = 11/128 * fs = 859.375 kHz
    sp_netlist = """* Live ngspice 8-bit ADC transient FFT verification
V_CLK clk 0 PULSE(0 1.8 25n 1n 1n 48n 100n)
V_IN vin 0 SIN(0.9 0.88 859.375k 0 0)
* 8-bit uniform quantizer (256 levels over 0..1.8V -> LSB = 1.8/256 = 7.03125mV)
B_ADC v_adc 0 V = floor((V(vin) / 1.8) * 256 + 0.5) * (1.8 / 256)
R_LOAD v_adc 0 100k
.tran 5n 13.0u 0 5n
.end
"""
    sp_path = tmp_path / "sar_adc_tran.sp"
    raw_path = tmp_path / "sar_adc_tran.raw"
    sp_path.write_text(sp_netlist, encoding="utf-8")

    proc = subprocess.run(
        ["ngspice", "-b", "-r", str(raw_path), str(sp_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert raw_path.is_file()

    metrics = measure_transient_adc(
        raw_path,
        signal_node="v_adc",
        clk_node="clk",
        fs_hz=10e6,
        threshold=0.9,
        edge="rising",
        window="rect",
        full_scale_vpp=1.8,
    )
    assert metrics.n_fft == 128
    assert metrics.fin_bin == 11
    assert metrics.enob is not None and metrics.enob >= 7.5
    assert metrics.sndr_db is not None and metrics.sndr_db >= 47.0
    assert metrics.sfdr_db is not None and metrics.sfdr_db >= 55.0

    # Evaluate against the exact @spec gates declared in benchmarks/sar_adc/sar_adc_tb.ckt.json
    tb_doc = json.loads((SAR_ADC_DIR / "sar_adc_tb.ckt.json").read_text(encoding="utf-8"))
    verdict = evaluate_specs(tb_doc["specs"], metrics.to_spec_measurements(), run_complete=True)
    assert verdict["all_passed"] is True, verdict

    # Seal into a deterministic FrozenRunSnapshot under process_exact contract
    snap = create_frozen_run_snapshot(
        ir_merkle_hash="sar_adc_8b_tran_v21",
        manifest=gf180mcu_manifest(),
        simulator="ngspice",
        simulator_version="39",
        solver_options={"tran_step": "5n", "n_fft": 128},
        verdicts=verdict,
    )
    assert snap.signoff_eligible is True
    assert snap.watermark == ""
    assert len(snap.snapshot_sha256) == 64


@pytest.mark.pdk
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_gf180mcu_manifest_lowering_and_live_gmid_lut(tmp_path: Path) -> None:
    gf = gf180mcu_manifest()
    sky = sky130_manifest()
    ihp = ihp_sg13g2_manifest()
    assert len({gf.name, sky.name, ihp.name}) == 3

    dev = Device(ref="M1", kind="nmos", variant="svt", pins={"D": "OUT", "G": "IN", "S": "VSS"}, params={"w": "24u", "l": "280n"})
    lowered = gf.lower_device(dev)
    assert lowered["target_model"] == "nfet_03v3"
    assert int(lowered["nf"]) >= 3  # 24u / 10u max finger width -> 3 fingers
    assert lowered["grid_warnings"] == []

    lut, saved = characterize_pdk_gmid_lut(
        pdk="gf180mcu",
        corner="tt",
        temp_c=27.0,
        vds_v=1.65,
        l_grid=(280e-9, 500e-9),
        cache_dir=tmp_path / "luts",
    )
    assert saved is not None and saved.is_file()
    assert lut.pdk == "gf180mcu"
    rec = size_mosfet_gmid(kind="nmos", gm_over_id=12.0, id_a=50e-6, l_m=350e-9, pdk="gf180mcu", lut=lut)
    assert rec.w_m > 0
    assert rec.source == "pdk_lut"


@pytest.mark.unit
def test_simulated_annealing_placement_solver_and_cli(tmp_path: Path) -> None:
    design_path = ANALOG_IP_DIR / "04_folded_cascode_ota.ckt.json"
    d = load_design(design_path)
    assert d.ok

    cs_grid = compile_schematic(d.root, solver=GridSlotPlacementSolver())
    cs_sa1 = compile_schematic(d.root, solver=SimulatedAnnealingPlacementSolver(seed=42, iterations=80))
    cs_sa2 = compile_schematic(d.root, solver=SimulatedAnnealingPlacementSolver(seed=42, iterations=80))

    assert cs_grid.metrics.hard_gates_passed is True
    assert cs_sa1.metrics.hard_gates_passed is True
    assert cs_sa1.metrics.device_overlaps == 0
    assert cs_sa1.svg == cs_sa2.svg  # Deterministic

    out_svg = tmp_path / "folded_sa.svg"
    rc = cli_main(["render", "--compiler", "builtin", "--solver", "sa", str(design_path), "-o", str(out_svg)])
    assert rc == 0
    assert out_svg.is_file() and "<svg" in out_svg.read_text(encoding="utf-8")


@pytest.mark.sim
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_live_ngspice_pillar2_sar_adc_transistor_transient_fft(tmp_path: Path) -> None:
    """Compile and simulate the full transistor-level SAR_ADC_8B_TB (BSIM4, zero B-sources) -> FFT -> @spec -> FrozenRunSnapshot."""
    tb_path = SAR_ADC_DIR / "sar_adc_tb.ckt.json"
    design = load_design(tb_path)
    assert design.ok, design.diagnostics

    sp_netlist = emit_netlist(design, backend="spice")
    # Ensure zero behavioral B-sources anywhere in the compiled transistor netlist
    b_lines = [ln for ln in sp_netlist.splitlines() if ln.strip().upper().startswith("B")]
    assert b_lines == [], f"Unexpected behavioral B-sources in transistor SAR ADC netlist: {b_lines}"

    sp_path = tmp_path / "sar_adc_8b_tb.sp"
    raw_path = tmp_path / "sar_adc_8b_tb.raw"
    sp_path.write_text(sp_netlist, encoding="utf-8")

    proc = subprocess.run(
        ["ngspice", "-b", "-r", str(raw_path), str(sp_path)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert raw_path.is_file()

    metrics = measure_transient_adc(
        raw_path,
        signal_node="v_code",
        clk_node="clk_eoc",
        fs_hz=6.25e6,
        threshold=0.9,
        edge="rising",
        window="rect",
        full_scale_vpp=1.8,
    )
    assert metrics.n_fft == 16
    assert metrics.fin_bin == 3
    assert metrics.enob is not None and metrics.enob >= 7.0
    assert metrics.sndr_db is not None and metrics.sndr_db >= 44.0
    assert metrics.sfdr_db is not None and metrics.sfdr_db >= 52.0

    tb_doc = json.loads(tb_path.read_text(encoding="utf-8"))
    verdict = evaluate_specs(tb_doc["specs"], metrics.to_spec_measurements(), run_complete=True)
    assert verdict["all_passed"] is True, verdict

    snap = create_frozen_run_snapshot(
        ir_merkle_hash="sar_adc_8b_transistor_tran_v241",
        manifest=gf180mcu_manifest(),
        simulator="ngspice",
        simulator_version="39",
        solver_options={"method": "gear", "reltol": "1.5e-3", "n_fft": 16},
        verdicts=verdict,
    )
    assert snap.signoff_eligible is True
    assert snap.watermark == ""
    assert len(snap.snapshot_sha256) == 64
