"""PR-E2 4-gate regression suite over real external open-PDK circuits (SKY130 / IHP SG13G2 / GF180MCU)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cktir.backend import emit_netlist
from cktir.import_spice import (
    decompose_flat_spice_module,
    import_spice_file,
    import_spice_with_ledger,
)
from cktir.motifs import detect_motifs
from cktir.parser import load_design, parse_design_dict
from cktir.schematic import compile_schematic
from cktir.sim import bind_pex_netlist
from cktir.svs import check_svs

CORPUS_ROOT = Path(__file__).resolve().parents[1] / "benchmarks" / "external_pdk"
MANIFEST = json.loads((CORPUS_ROOT / "manifest.json").read_text(encoding="utf-8"))
CIRCUITS: list[dict[str, Any]] = MANIFEST["circuits"]


@pytest.mark.parametrize("entry", CIRCUITS, ids=[c["id"] for c in CIRCUITS])
def test_external_pdk_circuit_four_gates(entry: dict[str, Any], tmp_path: Path) -> None:
    sp_path = CORPUS_ROOT / entry["spice_path"]
    assert sp_path.is_file(), f"Missing corpus file: {sp_path}"
    pdk = entry["pdk"]
    top_mod = entry["top_module"]

    # Gate 1: Lossless SPICE import + strict CktIR ERC + expected analog motifs
    raw_text = sp_path.read_text(encoding="utf-8")
    _mods, ledger = import_spice_with_ledger(raw_text, top_name=top_mod.upper(), pdk_profile=pdk)
    cov = ledger.coverage_report()
    assert cov["complete"] is True, f"{entry['id']} incomplete import: {cov}"
    assert cov["counts"]["unresolved"] == 0
    assert cov["counts"]["refused"] == 0

    out_dir = tmp_path / "imported"
    import_spice_file(sp_path, out_dir, pdk_profile=pdk)
    target_json = out_dir / f"{top_mod.lower()}.ckt.json"
    assert target_json.is_file(), f"Target module '{top_mod}' not emitted from {sp_path.name}"

    design = load_design(target_json)
    assert design.ok and design.root is not None, [d.to_dict() for d in design.diagnostics]

    detected_motifs = {m.kind for m in detect_motifs(design.root)}
    for expected in entry.get("expected_motifs", []):
        assert expected in detected_motifs, f"{entry['id']} missing motif '{expected}' (got {sorted(detected_motifs)})"

    # Gate 2: Emit SPICE -> re-import -> 1-WL SVS exact equivalence (tests parallel-twin fast path)
    emitted = emit_netlist(design, backend="spice")
    re_sp = tmp_path / "roundtrip.spice"
    re_sp.write_text(emitted, encoding="utf-8")
    re_dir = tmp_path / "reimported"
    import_spice_file(re_sp, re_dir, pdk_profile=pdk)
    re_design = load_design(re_dir / f"{top_mod.lower()}.ckt.json")
    assert re_design.ok, [d.to_dict() for d in re_design.diagnostics]
    svs_res = check_svs(design, re_design)
    assert svs_res.equivalent, f"{entry['id']} SVS roundtrip failed: {svs_res.mismatches}"

    # Gate 3: Schematic compilation hard gates (when schematic compiler plugin is installed)
    from cktir import list_schematic_compilers

    if list_schematic_compilers():
        threshold = int(entry.get("decompose_threshold", 40))
        root = design.root
        if len(root.devices) > threshold and not root.instances:
            raw_doc = json.loads(target_json.read_text(encoding="utf-8"))
            sub_mods, rep = decompose_flat_spice_module(
                raw_doc,
                max_devices_per_block=threshold,
                preserve_motifs=True,
            )
            assert rep.split_motif_count == 0, f"{entry['id']} split motifs: {rep}"
            for sm_name, sm_doc in sub_mods.items():
                sd = parse_design_dict(sm_doc, resolve_imports=False)
                assert sd.root is not None
                cs = compile_schematic(sd.root)
                assert cs.metrics.hard_gates_passed, f"{entry['id']}/{sm_name} hard gate failed: {cs.metrics}"
        else:
            cs = compile_schematic(root)
            assert cs.metrics.hard_gates_passed, f"{entry['id']} hard gate failed: {cs.metrics}"

    # Gate 4: ALIGN constraint export succeeds cleanly when cktir[eda] is installed
    try:
        from cktir import export_align_constraints
    except ImportError:
        export_align_constraints = None
    if export_align_constraints is not None:
        align_constraints = export_align_constraints(design)
        assert isinstance(align_constraints, list)


def test_external_pdk_gf180_pre_layout_vs_magic_rc_pex_binding(tmp_path: Path) -> None:
    pre_sp = CORPUS_ROOT / "netlists" / "gf180_inv1_xschem.spice"
    pex_sp = CORPUS_ROOT / "netlists" / "gf180_inv1_pex.spice"
    out_dir = tmp_path / "gf180"
    import_spice_file(pre_sp, out_dir, pdk_profile="gf180mcu")
    design = load_design(out_dir / "inv1.ckt.json")
    assert design.ok

    # Non-invasive PEX binding swaps compiled pre-layout .subckt with real Magic RC PEX
    pre_netlist = emit_netlist(design, backend="spice")
    bound_netlist, bound_name = bind_pex_netlist(pre_netlist, pex_sp, target_subckt="inv1")
    assert bound_name.lower() == "inv1"
    assert "[cktir-pex] bound inv1 from gf180_inv1_pex.spice" in bound_netlist
    # Verify extracted parasitic capacitors from Magic PEX are present in bound netlist
    assert any(ln.strip().upper().startswith("C") for ln in bound_netlist.splitlines())


def test_external_pdk_manifest_and_attribution_integrity() -> None:
    assert MANIFEST["$schema"] == "cktir/external_pdk_manifest/v1"
    assert MANIFEST["circuit_count"] == len(CIRCUITS) == 15
    assert set(MANIFEST["pdks"]) == {"sky130", "ihp_sg13g2", "gf180mcu"}
    attribution = (CORPUS_ROOT / "ATTRIBUTION.md").read_text(encoding="utf-8")
    for entry in CIRCUITS:
        assert entry["upstream_repo"] in attribution
        assert entry["upstream_commit"] in attribution


def test_v313_dual_domain_power_rail_isolation_and_layout_scores(tmp_path: Path) -> None:
    from cktir import list_schematic_compilers

    if not list_schematic_compilers():
        pytest.skip("requires cktir[schematic]")
    # 1. sky130_isolated_switch & cdac_array_8b layout scores via schematic compiler plugin
    iso_sp = CORPUS_ROOT / "netlists" / "sky130_iso_switch.spice"
    import_spice_file(iso_sp, tmp_path / "iso", pdk_profile="sky130")
    iso = load_design(tmp_path / "iso" / "isolated_switch.ckt.json")
    assert iso.ok and iso.root is not None
    cs_iso = compile_schematic(iso.root)
    assert cs_iso.metrics.hard_gates_passed is True
    assert cs_iso.metrics.layout_score >= 50.0

    cdac_path = CORPUS_ROOT.parent / "sar_adc" / "cdac_array_8b.ckt.json"
    cdac = load_design(cdac_path)
    assert cdac.ok and cdac.root is not None
    cs_cdac = compile_schematic(cdac.root)
    assert cs_cdac.metrics.hard_gates_passed is True
    assert cs_cdac.metrics.aspect_ratio <= 4.0
    assert cs_cdac.metrics.layout_score >= 80.0


def test_external_pdk_sky130_sar12_paired_pre_vs_magic_c_pex_binding(tmp_path: Path) -> None:
    pairs = (
        ("sky130_sar12_comp_sch.spice", "sky130_sar12_comp_pex.spice", "latched_comparator"),
        ("sky130_sar12_preamp_sch.spice", "sky130_sar12_preamp_pex.spice", "preamplifier"),
        ("sky130_sar12_offcal_sch.spice", "sky130_sar12_offcal_pex.spice", "offset_calibration"),
    )
    for pre_name, pex_name, subckt in pairs:
        pre_sp = CORPUS_ROOT / "netlists" / pre_name
        pex_sp = CORPUS_ROOT / "netlists" / pex_name
        out_dir = tmp_path / subckt
        import_spice_file(pre_sp, out_dir, pdk_profile="sky130")
        design = load_design(out_dir / f"{subckt}.ckt.json")
        assert design.ok, [d.to_dict() for d in design.diagnostics]

        pre_netlist = emit_netlist(design, backend="spice")
        bound_netlist, bound_name = bind_pex_netlist(pre_netlist, pex_sp, target_subckt=subckt)
        assert bound_name.lower() == subckt
        assert f"[cktir-pex] bound {subckt} from {pex_name}" in bound_netlist
        assert any(ln.strip().upper().startswith("C") for ln in bound_netlist.splitlines())


def test_external_pdk_sky130_sar12_top_hierarchy_import_svs_and_align(tmp_path: Path) -> None:
    top_sp = CORPUS_ROOT / "netlists" / "sky130_sar12_top_sch.spice"
    raw_text = top_sp.read_text(encoding="utf-8")
    _mods, ledger = import_spice_with_ledger(raw_text, top_name="SAR_ADC_12BIT", pdk_profile="sky130")
    cov = ledger.coverage_report()
    assert cov["complete"] is True, f"SAR_ADC_12bit top incomplete import: {cov}"
    assert cov["counts"]["unresolved"] == 0
    assert cov["counts"]["refused"] == 0

    out_dir = tmp_path / "sar12_top"
    import_spice_file(top_sp, out_dir, pdk_profile="sky130")
    design = load_design(out_dir / "sar_adc_12bit.ckt.json")
    assert design.ok and design.root is not None, [d.to_dict() for d in design.diagnostics]
    assert len(design.root.instances) == 11

    # Roundtrip 1-WL SVS equivalence over full 12-bit SAR hierarchy
    emitted = emit_netlist(design, backend="spice")
    re_sp = tmp_path / "sar12_top_rt.spice"
    re_sp.write_text(emitted, encoding="utf-8")
    re_dir = tmp_path / "sar12_top_rt"
    import_spice_file(re_sp, re_dir, pdk_profile="sky130")
    re_design = load_design(re_dir / "sar_adc_12bit.ckt.json")
    assert re_design.ok, [d.to_dict() for d in re_design.diagnostics]
    assert check_svs(design, re_design).equivalent is True

    # ALIGN constraint export succeeds cleanly when cktir[eda] is installed
    try:
        from cktir import export_align_constraints
    except ImportError:
        export_align_constraints = None
    if export_align_constraints is not None:
        assert isinstance(export_align_constraints(design), list)


def test_v343_sar12_cdac_and_switches_layout_folding(tmp_path: Path) -> None:
    from cktir import list_schematic_compilers

    if not list_schematic_compilers():
        pytest.skip("requires cktir[schematic]")
    cdac_sp = CORPUS_ROOT / "netlists" / "sky130_sar12_cdac_pex.spice"
    import_spice_file(cdac_sp, tmp_path / "cdac", pdk_profile="sky130")
    cdac = load_design(tmp_path / "cdac" / "cdac_12bit.ckt.json")
    assert cdac.ok and cdac.root is not None
    cs_cdac = compile_schematic(cdac.root)
    assert cs_cdac.metrics.hard_gates_passed is True
    assert cs_cdac.metrics.device_overlaps == 0
    assert cs_cdac.metrics.wire_device_crossings == 0
    assert cs_cdac.metrics.aspect_ratio <= 4.0
    min_util = 0.03 if cs_cdac.solver_used == "sketch" else 0.20
    assert cs_cdac.metrics.area_utilization >= min_util
    assert cs_cdac.metrics.layout_score >= 35.0

    sw_sp = CORPUS_ROOT / "netlists" / "sky130_sar12_switches_sch.spice"
    import_spice_file(sw_sp, tmp_path / "sw", pdk_profile="sky130")
    sw = load_design(tmp_path / "sw" / "switches.ckt.json")
    assert sw.ok and sw.root is not None
    cs_sw = compile_schematic(sw.root)
    assert cs_sw.metrics.hard_gates_passed is True
    assert cs_sw.metrics.connectivity_opens == 0
    assert cs_sw.metrics.connectivity_shorts == 0


def test_v3_audit_sar12_top_deterministic_and_strict_exit_codes(tmp_path: Path) -> None:
    import json
    import subprocess
    import sys

    from cktir import list_schematic_compilers

    if not list_schematic_compilers():
        pytest.skip("requires cktir[schematic]")
    audit_cli = Path(__file__).resolve().parents[1] / "benchmarks" / "external_pdk" / "audit_sar12_top.py"

    out1 = tmp_path / "run1"
    out2 = tmp_path / "run2"
    r1 = subprocess.run(
        [sys.executable, str(audit_cli), "--compiler", "flow", "--out", str(out1)],
        capture_output=True, text=True, check=False,
    )
    r2 = subprocess.run(
        [sys.executable, str(audit_cli), "--compiler", "flow", "--out", str(out2)],
        capture_output=True, text=True, check=False,
    )
    assert r1.returncode == 0 and r2.returncode == 0
    a1 = json.loads((out1 / "audit.json").read_text(encoding="utf-8"))
    a2 = json.loads((out2 / "audit.json").read_text(encoding="utf-8"))
    assert a1 == a2
    assert (out1 / "top.svg").read_bytes() == (out2 / "top.svg").read_bytes()
    assert a1["module"] == "SAR_ADC_12bit" and a1["instances"] == 11
    for key in (
        "source_sha256", "module", "instances", "compiler", "solver",
        "opens", "shorts", "floating_ports", "stubs", "bends", "hard_gates_passed", "svg_sha256",
    ):
        assert key in a1

    # Invalid compiler & missing source exit 2
    r_bad_comp = subprocess.run(
        [sys.executable, str(audit_cli), "--compiler", "nonexistent", "--out", str(tmp_path / "bad_c")],
        capture_output=True, text=True, check=False,
    )
    assert r_bad_comp.returncode == 2
    r_missing = subprocess.run(
        [sys.executable, str(audit_cli), "--source", str(tmp_path / "missing.spice"), "--compiler", "flow", "--out", str(tmp_path / "bad_s")],
        capture_output=True, text=True, check=False,
    )
    assert r_missing.returncode == 2


def test_v3_svg_audit_detects_broken_wire_and_short_bridge_on_clean_fixture() -> None:
    import re
    from dataclasses import replace

    from cktir import compile_schematic, list_schematic_compilers, load_design
    from cktir.schematic import audit_svg_connectivity

    if not list_schematic_compilers():
        pytest.skip("requires cktir[schematic]")
    fixture = Path(__file__).resolve().parents[1] / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json"
    mod = load_design(fixture).root
    comp = compile_schematic(mod, compiler="flow")
    base = audit_svg_connectivity(comp, mod)
    assert base.passed and not base.opens and not base.shorts

    # 1. Break one signal wire path -> must detect an open or floating port
    wire_pat = re.compile(r'<path[^>]*class="wire"[^>]*d="M [^"]+"[^>]*/>|<path d="M [^"]+" fill="none" stroke="#0369a1"[^>]*/>')
    m = wire_pat.search(comp.svg)
    assert m is not None
    broken_svg = comp.svg[: m.start()] + comp.svg[m.end() :]
    rep_open = audit_svg_connectivity(replace(comp, svg=broken_svg), mod)
    assert not rep_open.passed and (rep_open.opens or rep_open.floating_ports)

    # 2. Bridge two known distinct nets (INP and OUT) -> must detect a short
    p_inp = comp.pin_coords[("M1", "G")]
    p_out = comp.pin_coords[("M2", "D")]
    bridge = (
        f'<path class="wire" d="M {p_inp[0]:.1f} {p_inp[1]:.1f} L {p_out[0]:.1f} {p_inp[1]:.1f} '
        f'L {p_out[0]:.1f} {p_out[1]:.1f}" fill="none" stroke="#0369a1" stroke-width="1.8"/>'
    )
    bridged_svg = comp.svg.replace("</g>\n  <!-- Symbols", f"    {bridge}\n  </g>\n  <!-- Symbols", 1)
    if bridged_svg == comp.svg:
        bridged_svg = comp.svg.replace("</svg>", f'<g class="wires">{bridge}</g></svg>', 1)
    rep_short = audit_svg_connectivity(replace(comp, svg=bridged_svg), mod)
    assert not rep_short.passed and len(rep_short.shorts) >= 1
