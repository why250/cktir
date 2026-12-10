"""v1.7 regression tests: cktir/v0.2 schema, dual-track FrozenRunSnapshot, D4 alignment, XschemBackend, and EDA roundtrip SVS."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from cktir.backend import get_backend, list_backends
from cktir.backends_eda import (
    D4_ORIENTS,
    XschemBackend,
    _build_neighbor_target_anchors,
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
        REPO_ROOT / "examples" / "two_stage_opamp.ckt.json",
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


@pytest.mark.unit
def test_neighbor_anchor_d4_zero_jog_and_xschem_collision_free_wires() -> None:
    """PR-3 (v2.4.3): Direct 2-pin neighbor pairs report err == 0 and Xschem N wires avoid unrelated pins."""
    # Direct 2-pin neighbor pair: R1 (IN -> MID) placed first, C1 (MID -> VSS) aligned to R1.N via D4 anchors
    design = parse_design_dict(
        {
            "$schema": "cktir/v0.2",
            "module": "RC_PAIR",
            "ports": {"IN": "in", "VSS": "inout power"},
            "devices": {
                "R1": "res (IN MID) 10k",
                "C1": "cap (MID VSS) 1p",
            },
        }
    )
    assert design.ok, design.diagnostics
    c1 = design.root.devices["C1"]
    net_to_pins = {"IN": [(160.0, 80.0)], "MID": [(160.0, 160.0)]}
    anchors = _build_neighbor_target_anchors(c1, {}, net_to_pins, ignore_nets={"VSS"})
    assert anchors == {"P": (160.0, 160.0)}

    cap_offsets = XschemBackend._PIN_OFFSETS["devices/capa.sym"]
    orient, ox, oy, err = solve_d4_zero_jog_origin(
        cap_offsets,
        anchors,
        grid_step=20.0,
        allowed_orients=("R0", "R90", "R180", "R270"),
    )
    assert err == 0.0
    dx, dy = apply_d4(cap_offsets["P"][0], cap_offsets["P"][1], orient)
    assert (ox + dx, oy + dy) == (160.0, 160.0)

    # Verify Xschem wire routing across representative analog circuits:
    # 1) Multi-pin internal nets emit N wires without redundant lab_pin.sym labels
    # 2) Zero N wire segments pass through any unrelated symbol pin
    xb = XschemBackend()
    inv_rot_mir = {
        (0, 0): "R0",
        (1, 0): "R90",
        (2, 0): "R180",
        (3, 0): "R270",
        (0, 1): "MY",
        (2, 1): "MX",
        (1, 1): "MYR90",
        (3, 1): "MXR90",
    }
    c_re = re.compile(r"^C \{([^}]+)\} (-?\d+) (-?\d+) (\d+) (\d+) \{([^}]*)\}$")
    n_re = re.compile(r"^N (-?\d+) (-?\d+) (-?\d+) (-?\d+) \{lab=([^}]+)\}$")

    for path in (
        REPO_ROOT / "examples" / "diff_stage.ckt.json",
        REPO_ROOT / "examples" / "two_stage_opamp.ckt.json",
        ANALOG_IP_DIR / "01_five_t_ota.ckt.json",
        ANALOG_IP_DIR / "04_folded_cascode_ota.ckt.json",
        ANALOG_IP_DIR / "10_strongarm_comparator.ckt.json",
    ):
        d = load_design(path)
        assert d.ok, d.diagnostics
        sch = xb.render_xschem_sch(d.root)
        pin_nets: dict[tuple[int, int], set[str]] = {}
        wires: list[tuple[int, int, int, int, str]] = []
        lab_pins_by_net: dict[str, int] = {}

        for line in sch.splitlines():
            mc = c_re.match(line)
            if mc:
                sym, xs, ys, rots, mirs, attrs = mc.groups()
                x, y, rot, mir = int(xs), int(ys), int(rots), int(mirs)
                if sym == "devices/lab_pin.sym":
                    mlab = re.search(r"lab=([^\s}]+)", attrs)
                    if mlab:
                        net = mlab.group(1)
                        lab_pins_by_net[net] = lab_pins_by_net.get(net, 0) + 1
                        pin_nets.setdefault((x, y), set()).add(net)
                elif sym in XschemBackend._PIN_OFFSETS:
                    mname = re.search(r"name=([^\s}]+)", attrs)
                    if mname and mname.group(1) in d.root.devices:
                        dev = d.root.devices[mname.group(1)]
                        ori = inv_rot_mir[(rot, mir)]
                        for pn, net in dev.pins.items():
                            if pn in XschemBackend._PIN_OFFSETS[sym]:
                                ddx, ddy = apply_d4(
                                    XschemBackend._PIN_OFFSETS[sym][pn][0],
                                    XschemBackend._PIN_OFFSETS[sym][pn][1],
                                    ori,
                                )
                                pin_nets.setdefault((int(round(x + ddx)), int(round(y + ddy))), set()).add(net)
                continue
            mn = n_re.match(line)
            if mn:
                x1, y1, x2, y2 = int(mn.group(1)), int(mn.group(2)), int(mn.group(3)), int(mn.group(4))
                wires.append((x1, y1, x2, y2, mn.group(5)))

        assert len(wires) > 0, f"Expected orthogonal N wires in {path.name}"
        if path.name == "diff_stage.ckt.json":
            # Internal multi-pin nets N1 and TAIL should be wired with N segments, not lab_pin.sym clutter
            assert lab_pins_by_net.get("N1", 0) == 0
            assert lab_pins_by_net.get("TAIL", 0) == 0
            assert any(w[4] == "N1" for w in wires)
            assert any(w[4] == "TAIL" for w in wires)

        # Zero wire-to-unrelated-pin shorts
        for x1, y1, x2, y2, wnet in wires:
            assert x1 == x2 or y1 == y2, f"Non-orthogonal wire in {path.name}: {(x1, y1, x2, y2, wnet)}"
            for (px, py), pnets in pin_nets.items():
                if wnet in pnets:
                    continue
                if x1 == x2 and px == x1 and min(y1, y2) <= py <= max(y1, y2):
                    pytest.fail(
                        f"Xschem wire short in {path.name}: net {wnet} ({x1},{y1})->({x2},{y2}) hits pin ({px},{py}) on {pnets}"
                    )
                if y1 == y2 and py == y1 and min(x1, x2) <= px <= max(x1, x2):
                    pytest.fail(
                        f"Xschem wire short in {path.name}: net {wnet} ({x1},{y1})->({x2},{y2}) hits pin ({px},{py}) on {pnets}"
                    )
