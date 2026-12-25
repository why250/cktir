"""v1.7 regression tests: cktir/v0.2 schema, dual-track FrozenRunSnapshot, D4 alignment, XschemBackend, and EDA roundtrip SVS."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from cktir.backend import get_backend, list_backends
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

cktir_eda = pytest.importorskip("cktir_eda")
D4_ORIENTS = cktir_eda.D4_ORIENTS
XschemBackend = cktir_eda.XschemBackend
_build_neighbor_target_anchors = cktir_eda._build_neighbor_target_anchors
apply_d4 = cktir_eda.apply_d4
solve_d4_zero_jog_origin = cktir_eda.solve_d4_zero_jog_origin
verify_eda_roundtrip_svs = cktir_eda.verify_eda_roundtrip_svs
verify_xschem_extraction = cktir_eda.verify_xschem_extraction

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
    assert any(s in sch_text for s in ("devices/lab_pin.sym", "devices/iopin.sym", "devices/ipin.sym", "devices/opin.sym"))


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
    net_to_pins = {"IN": [(160.0, 90.0)], "MID": [(160.0, 150.0)]}
    anchors = _build_neighbor_target_anchors(c1, {}, net_to_pins, ignore_nets={"VSS"})
    assert anchors == {"P": (160.0, 150.0)}

    cap_offsets = XschemBackend._PIN_OFFSETS["devices/capa.sym"]
    orient, ox, oy, err = solve_d4_zero_jog_origin(
        cap_offsets,
        anchors,
        grid_step=20.0,
        allowed_orients=("R0", "R90", "R180", "R270"),
    )
    assert err == 0.0
    dx, dy = apply_d4(cap_offsets["P"][0], cap_offsets["P"][1], orient)
    assert (ox + dx, oy + dy) == (160.0, 150.0)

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
        ANALOG_IP_DIR / "08_bandgap_ref.ckt.json",
        ANALOG_IP_DIR / "10_strongarm_comparator.ckt.json",
        REPO_ROOT / "benchmarks" / "sar_adc" / "strongarm_comp.ckt.json",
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
                if sym in ("devices/lab_pin.sym", "devices/ipin.sym", "devices/opin.sym", "devices/iopin.sym"):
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

        # Zero wire-to-unrelated-pin shorts and zero cross-net wire overlaps or T-junctions
        for i, (x1, y1, x2, y2, wnet) in enumerate(wires):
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
            for ox1, oy1, ox2, oy2, onet in wires[i + 1 :]:
                if onet == wnet:
                    continue
                if x1 == x2 == ox1 == ox2 and max(min(y1, y2), min(oy1, oy2)) <= min(max(y1, y2), max(oy1, oy2)):
                    pytest.fail(f"Xschem vertical wire overlap in {path.name}: {wnet} vs {onet} at x={x1}")
                if y1 == y2 == oy1 == oy2 and max(min(x1, x2), min(ox1, ox2)) <= min(max(x1, x2), max(ox1, ox2)):
                    pytest.fail(f"Xschem horizontal wire overlap in {path.name}: {wnet} vs {onet} at y={y1}")
                if x1 == x2 and oy1 == oy2 and min(ox1, ox2) <= x1 <= max(ox1, ox2) and oy1 in (y1, y2):
                    pytest.fail(f"Xschem wire T-junction in {path.name}: {wnet} endpoint hits {onet} at ({x1},{oy1})")
                if y1 == y2 and ox1 == ox2 and min(oy1, oy2) <= y1 <= max(oy1, oy2) and ox1 in (x1, x2):
                    pytest.fail(f"Xschem wire T-junction in {path.name}: {wnet} endpoint hits {onet} at ({ox1},{y1})")


def test_h6_verify_xschem_extraction_and_broken_wire_negative_control(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify saved .sch re-extraction SVS, broken-wire rejection, companion label, and strict native error."""
    import shutil


    repo_root = Path(__file__).resolve().parents[1]
    ota_path = repo_root / "benchmarks" / "analog_ip" / "06_fully_diff_ota_cmfb.ckt.json"
    design = load_design(ota_path)
    assert design.ok

    # Companion-netlist check is explicitly labeled separately
    comp_rep = verify_eda_roundtrip_svs(design, "xschem", tmp_path / "comp")
    assert comp_rep["ok"] is True
    assert comp_rep["verification_method"] == "companion_netlist"

    # Saved .sch re-extraction passes SVS
    written = XschemBackend().materialize(design, tmp_path / "mat")
    sch = next(f for f in written if f.suffix == ".sch")
    svs_ok = verify_xschem_extraction(design, sch, tmp_path / "ext_ok", require_native=False)
    assert svs_ok.equivalent is True

    # Negative control: break one wire segment -> SVS must reject
    lines = sch.read_text(encoding="utf-8").splitlines()
    removed = False
    broken_lines = []
    for ln in lines:
        if not removed and ln.startswith("N "):
            removed = True
            continue
        broken_lines.append(ln)
    assert removed
    broken_sch = tmp_path / "broken.sch"
    broken_sch.write_text("\n".join(broken_lines) + "\n", encoding="utf-8")
    svs_bad = verify_xschem_extraction(design, broken_sch, tmp_path / "ext_bad", require_native=False)
    assert svs_bad.equivalent is False

    # Strict native mode must reject missing xschem binary
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(FileNotFoundError, match="Native 'xschem' binary not found"):
        verify_xschem_extraction(design, sch, tmp_path / "ext_strict", require_native=True)


def test_h6_ota_cmfb_engineering_workflow_and_missing_crossing(tmp_path: Path) -> None:
    """Verify OTA TB strict validation, missing unity crossing -> None PM, and live ngspice H6 workflow."""
    import importlib.util
    import json
    import shutil

    repo_root = Path(__file__).resolve().parents[1]
    tb_path = repo_root / "benchmarks" / "engineering" / "ota_cmfb_tb.ckt.json"
    d = load_design(tb_path)
    assert d.ok and not any(x.severity == "warning" for x in d.diagnostics)

    runner_path = repo_root / "benchmarks" / "engineering" / "run_ota.py"
    spec = importlib.util.spec_from_file_location("run_ota_mod", runner_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # Missing unity crossing (gain always < 0 dB) leaves PM unevaluated (None)
    gain_db, ugbw, pm = mod._extract_loop_metrics([1.0, 10.0, 100.0], [0.5 + 0j, 0.2 + 0j, 0.05 + 0j])
    assert gain_db < 0.0
    assert ugbw is None and pm is None

    if shutil.which("ngspice") is not None:
        out_dir = tmp_path / "ota_h6"
        comp = mod.run_ota_workflow(out_dir=out_dir, require_native=False)
        assert (out_dir / "comparison.json").is_file()
        loaded = json.loads((out_dir / "comparison.json").read_text(encoding="utf-8"))
        assert loaded["changed_refs"] == ["M1", "M2"]
        assert loaded["native_svs"]["before_equivalent"] is True
        assert loaded["native_svs"]["after_equivalent"] is True
        assert loaded["native_svs"]["broken_wire_rejected"] is True
        assert loaded["rollback_verified"] is True
        assert loaded["restored_hash"] == loaded["before"]["merkle_hash"]
        assert loaded["after"]["metrics"]["diff_gain_db"] > loaded["before"]["metrics"]["diff_gain_db"]
        assert comp["before"]["spec_report"]["all_passed"] is True
        assert comp["after"]["spec_report"]["all_passed"] is True


def test_v2_verify_xschem_extraction_enforces_port_identity_and_mutations(tmp_path: Path) -> None:
    import re


    ota_path = Path(__file__).resolve().parents[1] / "benchmarks" / "analog_ip" / "06_fully_diff_ota_cmfb.ckt.json"
    design = load_design(ota_path)
    assert design.ok
    mat = XschemBackend().materialize(design, tmp_path / "orig")
    sch = next(p for p in mat if p.suffix == ".sch")
    orig_text = sch.read_text(encoding="utf-8")

    # 1. Original OTA passes strict port identity (default allow_port_rename=False)
    res_orig = verify_xschem_extraction(design, sch, tmp_path / "svs_orig")
    assert res_orig.equivalent is True

    # 2. Removed wire fails (place mutated .sch inside sch.parent so native xschem sees xschemrc & symbols)
    wire_lines = orig_text.splitlines()
    rm_idx = next(i for i, ln in enumerate(wire_lines) if ln.startswith("N "))
    sch_nowire = sch.parent / "no_wire.sch"
    sch_nowire.write_text("\n".join(wire_lines[:rm_idx] + wire_lines[rm_idx + 1 :]) + "\n", encoding="utf-8")
    res_nowire = verify_xschem_extraction(design, sch_nowire, tmp_path / "svs_nowire")
    assert res_nowire.equivalent is False and res_nowire.device_count_b == res_orig.device_count_a

    # 3. Width change fails
    sch_wchg = sch.parent / "w_change.sch"
    w_mut = re.sub(r"\bw=20u\b", "w=99u", orig_text, count=1)
    assert w_mut != orig_text
    sch_wchg.write_text(w_mut, encoding="utf-8")
    res_wchg = verify_xschem_extraction(design, sch_wchg, tmp_path / "svs_wchg")
    assert res_wchg.equivalent is False and res_wchg.device_count_b == res_orig.device_count_a

    # 4. INP/INM label swap fails strict mode, passes only with explicit allow_port_rename=True
    def _swap_labels(text: str, a: str, b: str) -> str:
        tmp_tok = "__SWAP_PORT_TOKEN__"
        t1 = text.replace(f"lab={a}", f"lab={tmp_tok}")
        t2 = t1.replace(f"lab={b}", f"lab={a}")
        return t2.replace(f"lab={tmp_tok}", f"lab={b}")

    sch_inp_swap = sch.parent / "inp_inm_swap.sch"
    sch_inp_swap.write_text(_swap_labels(orig_text, "INP", "INM"), encoding="utf-8")
    res_inp_strict = verify_xschem_extraction(design, sch_inp_swap, tmp_path / "svs_inp_strict")
    assert res_inp_strict.equivalent is False and res_inp_strict.device_count_b == res_orig.device_count_a
    assert verify_xschem_extraction(design, sch_inp_swap, tmp_path / "svs_inp_relaxed", allow_port_rename=True).equivalent is True

    # 5. VBN/VCM_REF label swap fails strict mode
    sch_bias_swap = sch.parent / "vbn_vcm_swap.sch"
    sch_bias_swap.write_text(_swap_labels(orig_text, "VBN", "VCM_REF"), encoding="utf-8")
    res_bias_strict = verify_xschem_extraction(design, sch_bias_swap, tmp_path / "svs_bias_strict")
    assert res_bias_strict.equivalent is False and res_bias_strict.device_count_b == res_orig.device_count_a


def test_xschem_extraction_strongarm_and_bandgap_bjt_parity(tmp_path: Path) -> None:
    import shutil


    require_native = shutil.which("xschem") is not None
    for rel in ("benchmarks/sar_adc/strongarm_comp.ckt.json", "benchmarks/analog_ip/08_bandgap_ref.ckt.json"):
        design = load_design(REPO_ROOT / rel)
        assert design.ok
        out_dir = tmp_path / design.root.name
        written = XschemBackend().materialize(design, out_dir)
        sch = next(p for p in written if p.suffix == ".sch")
        if design.root.name == "BANDGAP_REF":
            sch_text = sch.read_text(encoding="utf-8")
            assert "name=Q2 model=pnp" in sch_text and "m=8" in sch_text
        res = verify_xschem_extraction(design, sch, out_dir / "svs", require_native=require_native)
        assert res.equivalent is True, f"{rel} failed SVS (native={require_native}): {res.summary} {res.mismatches}"
@pytest.mark.unit
def test_kicad_and_ltspice_collision_free_wires_and_svs_roundtrip(tmp_path: Path) -> None:
    """E1: Shared _eda_routing eliminates unrelated-pin collisions in KiCad & LTspice outputs."""
    KiCadBackend, LTspiceBackend = cktir_eda.KiCadBackend, cktir_eda.LTspiceBackend

    kb, lb = KiCadBackend(), LTspiceBackend()
    circuits = (
        REPO_ROOT / "examples" / "diff_stage.ckt.json",
        REPO_ROOT / "examples" / "two_stage_opamp.ckt.json",
        ANALOG_IP_DIR / "01_five_t_ota.ckt.json",
        ANALOG_IP_DIR / "04_folded_cascode_ota.ckt.json",
    )
    for idx, cpath in enumerate(circuits):
        design = load_design(cpath)
        assert design.ok
        assert verify_eda_roundtrip_svs(design, "kicad", tmp_path / f"k_{idx}")["ok"] is True
        assert verify_eda_roundtrip_svs(design, "ltspice", tmp_path / f"l_{idx}")["ok"] is True

        # Verify LTspice WIRE segments never pass through unrelated component pin coordinates
        asc = lb.render_ltspice_asc(design.root)
        pin_nets: dict[tuple[int, int], set[str]] = {}
        wires: list[tuple[int, int, int, int]] = []
        cur_sym: tuple[str, int, int] | None = None
        for line in asc.splitlines():
            if line.startswith("SYMBOL "):
                parts = line.split()
                cur_sym = (parts[1], int(parts[2]), int(parts[3]))
            elif line.startswith("SYMATTR InstName ") and cur_sym is not None:
                ref = line.split()[2]
                sym, ox, oy = cur_sym
                dev = design.root.devices.get(ref)
                if dev and sym in lb._PIN_OFFSETS:
                    for pname, net in dev.pins.items():
                        if pname in lb._PIN_OFFSETS[sym]:
                            dx, dy = lb._PIN_OFFSETS[sym][pname]
                            pin_nets.setdefault((ox + dx, oy + dy), set()).add(net)
            elif line.startswith("WIRE "):
                _, x1, y1, x2, y2 = line.split()
                wires.append((int(x1), int(y1), int(x2), int(y2)))

        for x1, y1, x2, y2 in wires:
            end_nets = pin_nets.get((x1, y1), set()) | pin_nets.get((x2, y2), set())
            if not end_nets:
                continue
            for (px, py), pnets in pin_nets.items():
                if (x1 == x2 == px and min(y1, y2) <= py <= max(y1, y2)) or (
                    y1 == y2 == py and min(x1, x2) <= px <= max(x1, x2)
                ):
                    assert pnets & end_nets, f"{cpath.name}: LTspice wire {(x1,y1,x2,y2)} hits unrelated pin {(px,py)} ({pnets})"

        # Verify KiCad schematic emits wires and passes basic S-expression balance
        ksch = kb.render_kicad_sch(design.root)
        assert "(wire " in ksch
        assert ksch.count("(") == ksch.count(")")


def test_materialize_layout_compiler_builtin_and_missing_flow_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cktir.schematic as sch_mod
    from cktir.schematic import SchematicCompilerUnavailableError

    ota_path = ANALOG_IP_DIR / "01_five_t_ota.ckt.json"
    out_builtin = tmp_path / "mat_builtin"
    assert cli_main(["materialize", str(ota_path), "-b", "xschem", "-o", str(out_builtin), "--layout-compiler", "builtin"]) == 0
    assert any(out_builtin.glob("*.sch"))

    def _raise_missing(_name: str) -> object:
        raise SchematicCompilerUnavailableError("missing flow")

    monkeypatch.setattr(sch_mod, "get_schematic_compiler", _raise_missing)
    out_auto = tmp_path / "mat_auto"
    assert cli_main(["materialize", str(ota_path), "-b", "kicad", "-o", str(out_auto), "--layout-compiler", "auto"]) == 0
    assert cli_main(["materialize", str(ota_path), "-b", "kicad", "-o", str(tmp_path / "mat_flow"), "--layout-compiler", "flow"]) == 2
