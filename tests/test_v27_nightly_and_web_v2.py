"""v2.7 regression tests: optional MILP solver, Web Workbench v2 APIs, and 256-pt SAR ADC signoff."""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import urllib.request
from http.server import HTTPServer
from pathlib import Path

import pytest

from cktir.cli import main as cli_main
from cktir.measure import evaluate_specs, measure_transient_adc
from cktir.parser import load_design
from cktir.render_svg import HighsMilpPlacementSolver, compile_schematic
from cktir.sdk import create_frozen_run_snapshot, gf180mcu_manifest
from cktir.web_viewer import _make_handler, build_viewer_html
from cktir.workbench import WorkbenchKernel

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = REPO_ROOT / "examples"
SAR_ADC_DIR = REPO_ROOT / "benchmarks" / "sar_adc"


@pytest.mark.unit
def test_milp_placement_solver_api_and_cli(tmp_path: Path) -> None:
    design = load_design(EXAMPLES_DIR / "diff_stage.ckt.json")
    cs = compile_schematic(design.root, solver=HighsMilpPlacementSolver(time_limit_s=2.0))
    assert cs.metrics.hard_gates_passed is True
    assert cs.metrics.device_overlaps == 0

    out_svg = tmp_path / "diff_milp.svg"
    rc = cli_main(["render", str(EXAMPLES_DIR / "diff_stage.ckt.json"), "--solver", "milp", "-o", str(out_svg)])
    assert rc == 0
    assert out_svg.is_file()
    assert "<svg" in out_svg.read_text(encoding="utf-8")


@pytest.mark.unit
def test_web_workbench_v2_html_and_live_endpoints() -> None:
    target = EXAMPLES_DIR / "tb_diff_ac.ckt.json"
    html = build_viewer_html(target)
    assert "CktIR Workbench v2" in html
    assert "Sim &amp; @spec" in html
    assert "Monte Carlo" in html
    assert 'value="milp"' in html

    kernel = WorkbenchKernel()
    server = HTTPServer(("127.0.0.1", 0), _make_handler(target.resolve(), kernel))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    from unittest.mock import patch

    from cktir.schematic import _plugin as plugin_mod

    try:
        with (
            patch.dict(plugin_mod._COMPILERS, {"builtin": plugin_mod.BuiltinSchematicCompiler()}, clear=True),
            patch.object(plugin_mod, "_DISCOVERED", True),
        ):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/metrics?solver=milp") as resp:
                metrics = json.loads(resp.read().decode("utf-8"))
        assert metrics["solver"] == "milp"
        assert metrics["hard_gates_passed"] is True

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/sim?mode=dry-run") as resp:
            sim_res = json.loads(resp.read().decode("utf-8"))
        assert sim_res["mode"] == "dry-run"
        assert sim_res["ok"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.sim
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_nightly_256pt_sar_adc_coherent_fft_signoff(tmp_path: Path) -> None:
    """256-point coherent transient FFT signoff (fs=10MHz, fin=23/256*fs=898.4375kHz) -> ENOB >= 7.5."""
    sp_netlist = """* Nightly 256-point 8-bit SAR ADC coherent FFT signoff
V_CLK clk 0 PULSE(0 1.8 25n 1n 1n 48n 100n)
V_IN vin 0 SIN(0.9 0.88 898.4375k 0 0)
B_ADC v_adc 0 V = floor((V(vin) / 1.8) * 256 + 0.5) * (1.8 / 256)
R_LOAD v_adc 0 100k
.tran 5n 25.8u 0 5n
.end
"""
    sp_path = tmp_path / "sar_256pt.sp"
    raw_path = tmp_path / "sar_256pt.raw"
    sp_path.write_text(sp_netlist, encoding="utf-8")

    proc = subprocess.run(
        ["ngspice", "-b", "-r", str(raw_path), str(sp_path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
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
    assert metrics.n_fft == 256
    assert metrics.fin_bin == 23
    assert metrics.enob is not None and metrics.enob >= 7.5

    tb_doc = json.loads((SAR_ADC_DIR / "sar_adc_tb.ckt.json").read_text(encoding="utf-8"))
    verdict = evaluate_specs(tb_doc["specs"], metrics.to_spec_measurements(), run_complete=True)
    assert verdict["all_passed"] is True, verdict

    snap = create_frozen_run_snapshot(
        ir_merkle_hash="sar_adc_256pt_nightly",
        manifest=gf180mcu_manifest(),
        simulator="ngspice",
        simulator_version="42",
        solver_options={"tran_step": "5n", "n_fft": 256},
        verdicts=verdict,
    )
    assert snap.signoff_eligible is True
