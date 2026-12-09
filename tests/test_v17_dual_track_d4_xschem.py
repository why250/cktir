"""v1.7 regression tests: cktir/v0.2 schema, dual-track FrozenRunSnapshot, D4 alignment, XschemBackend, and EDA roundtrip SVS."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from cktir.backend import get_backend, list_backends
from cktir.backends_eda import (
    D4_ORIENTS,
    XschemBackend,
    apply_d4,
    solve_d4_zero_jog_origin,
    verify_eda_roundtrip_svs,
)
from cktir.cli import main as cli_main
from cktir.parser import load_design, parse_design_dict
from cktir.sdk import (
    VerificationContract,
    check_plugin_compliance,
    create_frozen_run_snapshot,
    ihp_sg13g2_manifest,
    sky130_manifest,
    verify_contract_analysis,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
ANALOG_IP_DIR = REPO_ROOT / "benchmarks" / "analog_ip"


@pytest.mark.unit
def test_schema_v02_accepted_and_invalid_rejected() -> None:
    doc_v02 = {
        "$schema": "cktir/v0.2",
        "module": "RC_V02",
        "ports": {"IN": "in", "OUT": "out", "GND": "inout"},
        "devices": {
            "R1": "res (IN, OUT) 10k",
            "C1": "cap (OUT, GND) 1p",
        },
    }
    design = parse_design_dict(doc_v02)
    assert design.ok, design.diagnostics

    doc_bad = dict(doc_v02, **{"$schema": "cktir/v9.9"})
    bad = parse_design_dict(doc_bad)
    assert not bad.ok
    assert any(d.code == "UNSUPPORTED_SCHEMA" for d in bad.diagnostics)


@pytest.mark.unit
def test_dual_track_frozen_snapshot_and_contract_guardrails() -> None:
    sky = sky130_manifest()
    ihp = ihp_sg13g2_manifest()

    snap1 = create_frozen_run_snapshot(
        ir_merkle_hash="abc123",
        manifest=sky,
        simulator="ngspice",
        simulator_version="39",
        solver_options={"reltol": 1e-4},
        verdicts={"gain_db": {"pass": True, "value": 42.1}},
    )
    snap2 = create_frozen_run_snapshot(
        ir_merkle_hash="abc123",
        manifest=sky,
        simulator="ngspice",
        simulator_version="39",
        solver_options={"reltol": 1e-4},
        verdicts={"gain_db": {"pass": True, "value": 42.1}},
    )
    assert snap1.signoff_eligible is True
    assert snap1.watermark == ""
    assert snap1.contract_track == "process_exact"
    assert snap1.snapshot_sha256 == snap2.snapshot_sha256
    assert snap1.to_dict()["$schema"] == "cktir/frozen_run_snapshot/v0.2"

    fe_manifest = sky130_manifest()
    fe_manifest.contract = VerificationContract(
        track="functional_equiv",
        pdk_name="sky130_equiv",
        approved_analyses=("op", "dc", "ac"),
    )
    fe_snap = create_frozen_run_snapshot(
        ir_merkle_hash="abc123",
        manifest=fe_manifest,
        simulator="ngspice",
        simulator_version="39",
    )
    assert fe_snap.signoff_eligible is False
    assert fe_snap.watermark == "NON_SIGNOFF"
    assert fe_snap.snapshot_sha256 != snap1.snapshot_sha256

    ihp_snap = create_frozen_run_snapshot(ir_merkle_hash="abc123", manifest=ihp)
    assert snap1.pdk_manifest_hash != ihp_snap.pdk_manifest_hash

    assert verify_contract_analysis(fe_manifest.contract, "ac", temp_c=27.0) == []
    denied = verify_contract_analysis(fe_manifest.contract, "pss", temp_c=200.0)
    codes = {d.code for d in denied}
    assert "CONTRACT_ANALYSIS_DENIED" in codes
    assert "CONTRACT_TEMP_OUT_OF_RANGE" in codes


@pytest.mark.unit
def test_d4_transforms_and_zero_jog_origin() -> None:
    for orient in D4_ORIENTS:
        tx, ty = apply_d4(20.0, -40.0, orient)
        assert tx * tx + ty * ty == 20.0 * 20.0 + 40.0 * 40.0

    with pytest.raises(ValueError):
        apply_d4(10.0, 20.0, "INVALID")

    offsets = {"D": (20.0, -40.0), "G": (-20.0, 0.0), "S": (20.0, 40.0)}
    targets = {"D": (180.0, 80.0), "G": (220.0, 120.0), "S": (180.0, 160.0)}
    orient, ox, oy, err = solve_d4_zero_jog_origin(
        offsets,
        targets,
        grid_step=20.0,
        allowed_orients=("R0", "MY"),
    )
    assert orient == "MY"
    assert (ox, oy) == (200.0, 120.0)
    assert err == 0.0


@pytest.mark.unit
def test_xschem_backend_materialization(tmp_path: Path) -> None:
    assert "xschem" in list_backends()
    backend = get_backend("xschem")
    assert isinstance(backend, XschemBackend)

    design = load_design(REPO_ROOT / "examples" / "diff_stage.ckt.json")
    assert design.ok
    files = backend.materialize(design, tmp_path / "xschem_out")
    exts = {p.suffix for p in files}
    assert ".spice" in exts
    assert ".sch" in exts
    sch_files = [p for p in files if p.suffix == ".sch"]
    sch_text = sch_files[0].read_text(encoding="utf-8")
    assert "xschem version=" in sch_text
    assert "devices/lab_pin.sym" in sch_text


@pytest.mark.unit
@pytest.mark.parametrize(
    "design_path",
    [
        REPO_ROOT / "examples" / "diff_stage.ckt.json",
        ANALOG_IP_DIR / "00_mos_gmid_char.ckt.json",
        ANALOG_IP_DIR / "01_five_t_ota.ckt.json",
        ANALOG_IP_DIR / "02_two_stage_miller_ota.ckt.json",
        ANALOG_IP_DIR / "04_folded_cascode_ota.ckt.json",
        ANALOG_IP_DIR / "10_strongarm_comparator.ckt.json",
    ],
)
@pytest.mark.parametrize("backend_name", ["kicad", "xschem", "ltspice"])
def test_eda_roundtrip_svs_across_backends(
    design_path: Path, backend_name: str, tmp_path: Path
) -> None:
    design = load_design(design_path)
    assert design.ok, design.diagnostics
    res = verify_eda_roundtrip_svs(design, backend_name, tmp_path)
    assert res["ok"] is True, f"{backend_name} roundtrip failed for {design_path.name}: {res}"


@pytest.mark.unit
def test_plugin_compliance_all_registered_backends(capsys: pytest.CaptureFixture[str]) -> None:
    design_path = REPO_ROOT / "examples" / "diff_stage.ckt.json"
    design = load_design(design_path)
    for bname in ("spice", "sky130", "kicad", "ltspice", "xschem", "rnl"):
        backend = get_backend(bname)
        res = check_plugin_compliance(backend, design)
        assert res["ok"] is True, f"Plugin compliance failed for {bname}: {res}"

    rc = cli_main(["plugin-check", "xschem", str(design_path)])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["backend"] == "xschem"
