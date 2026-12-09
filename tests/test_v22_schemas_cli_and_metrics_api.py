"""v2.2 regression tests: v0.2 JSON Schemas, CLI measure-adc & import-spice --decompose, and version alignment."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from cktir.cli import main as cli_main
from cktir.parser import load_design
from cktir.sdk import create_frozen_run_snapshot, sky130_manifest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMAS_DIR = REPO_ROOT / "schemas"
SAR_ADC_DIR = REPO_ROOT / "benchmarks" / "sar_adc"


@pytest.mark.unit
def test_v02_json_schemas_well_formed_and_cover_sar_adc_and_snapshots() -> None:
    s_ir = json.loads((SCHEMAS_DIR / "cktir-v0.2.schema.json").read_text(encoding="utf-8"))
    s_snap = json.loads((SCHEMAS_DIR / "frozen-run-snapshot-v0.2.schema.json").read_text(encoding="utf-8"))

    assert "cktir/v0.2" in s_ir["properties"]["$schema"]["enum"]
    assert "specs" in s_ir["properties"]

    # Every SAR ADC benchmark file must only use top-level properties allowed by cktir-v0.2.schema.json
    allowed_keys = set(s_ir["properties"].keys())
    for jf in sorted(SAR_ADC_DIR.glob("*.ckt.json")):
        doc = json.loads(jf.read_text(encoding="utf-8"))
        assert set(doc.keys()).issubset(allowed_keys), f"Unexpected keys in {jf.name}: {set(doc.keys()) - allowed_keys}"
        assert doc["$schema"] in s_ir["properties"]["$schema"]["enum"]

    # FrozenRunSnapshot dict keys must match frozen-run-snapshot-v0.2.schema.json required keys exactly
    snap = create_frozen_run_snapshot(ir_merkle_hash="deadbeef", manifest=sky130_manifest())
    assert set(snap.to_dict().keys()) == set(s_snap["required"])


@pytest.mark.unit
def test_cli_import_spice_decompose_flag(tmp_path: Path) -> None:
    lines = ["* 120-device flat chain", ".subckt CHAIN120 IN OUT VDD VSS"]
    for i in range(40):
        n_in = "IN" if i == 0 else f"N{i}"
        n_out = "OUT" if i == 39 else f"N{i + 1}"
        lines.append(f"R{i}A {n_in} M{i} 1k")
        lines.append(f"R{i}B M{i} {n_out} 1k")
        lines.append(f"C{i} M{i} VSS 10f")
    lines.append(".ends CHAIN120")
    sp_file = tmp_path / "chain120.sp"
    sp_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out_dir = tmp_path / "decomposed"
    rc = cli_main(["import-spice", str(sp_file), "-o", str(out_dir), "--decompose", "--max-block-devices", "30"])
    assert rc == 0
    top_json = out_dir / "chain120.ckt.json"
    assert top_json.is_file()
    design = load_design(top_json)
    assert design.ok, design.diagnostics
    assert len(design.root.instances) >= 4


@pytest.mark.sim
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_cli_measure_adc_with_live_raw_and_spec_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sp_netlist = """* Live CLI measure-adc test
V_CLK clk 0 PULSE(0 1.8 25n 1n 1n 48n 100n)
V_IN vin 0 SIN(0.9 0.88 859.375k 0 0)
B_ADC v_adc 0 V = floor((V(vin) / 1.8) * 256 + 0.5) * (1.8 / 256)
R_LOAD v_adc 0 100k
.tran 5n 13.0u 0 5n
.end
"""
    sp_path = tmp_path / "adc.sp"
    raw_path = tmp_path / "adc.raw"
    out_json = tmp_path / "adc_metrics.json"
    sp_path.write_text(sp_netlist, encoding="utf-8")
    proc = subprocess.run(["ngspice", "-b", "-r", str(raw_path), str(sp_path)], capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr

    rc = cli_main(
        [
            "measure-adc",
            str(raw_path),
            "--signal",
            "v_adc",
            "--clk",
            "clk",
            "--fs",
            "10000000",
            "--window",
            "rect",
            "--full-scale",
            "1.8",
            "--spec-file",
            str(SAR_ADC_DIR / "sar_adc_tb.ckt.json"),
            "-o",
            str(out_json),
        ]
    )
    assert rc == 0
    assert out_json.is_file()
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["metrics"]["enob"] >= 7.5
    assert payload["spec_report"]["all_passed"] is True
