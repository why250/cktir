"""S2 tests: deterministic 3-tier CMOS visual net classification, LayoutMetrics, and folded array geometry/SVG audit."""
from __future__ import annotations

from pathlib import Path

import pytest

from cktir import (
    CompiledSchematic,
    LayoutMetrics,
    VisualNetTiers,
    audit_svg_connectivity,
    classify_visual_nets,
    load_design,
    parse_design_dict,
)
from cktir.schematic.api import ModuleGeometryPlan, PlacedSymbolPlan, validate_geometry_plan

REPO_ROOT = Path(__file__).resolve().parents[1]
ANALOG_IP_DIR = REPO_ROOT / "benchmarks" / "analog_ip"


def _make_folded_cdac_module():
    doc = {
        "$schema": "cktir/v0.2",
        "module": "CDAC_ARRAY_8B",
        "ports": {"TOP_P": "inout", "TOP_N": "inout", "B_P<0:7>": "in", "B_N<0:7>": "in", "VCM": "inout"},
        "devices": {
            "C_P<0:7>": "cap (TOP_P B_P<0:7>) <16f,32f,64f,128f,256f,512f,1024f,2048f>",
            "C_N<0:7>": "cap (TOP_N B_N<0:7>) <16f,32f,64f,128f,256f,512f,1024f,2048f>",
            "C_DUMMY_P": "cap (TOP_P VCM) 16f",
            "C_DUMMY_N": "cap (TOP_N VCM) 16f",
        },
        "semantics": {"signal_paths": [{"name": "dac_top", "nets": ["TOP_P", "TOP_N"]}]},
    }
    d = parse_design_dict(doc)
    assert d.ok, [x.to_dict() for x in d.diagnostics]
    return d.root


@pytest.mark.unit
def test_layout_metrics_tier1_distant_stubs_default_backward_compatible() -> None:
    m = LayoutMetrics(device_count=2, instance_count=0, motif_count=0, device_overlaps=0, total_wire_length=10.0, wire_bends=0, layout_score=100.0)
    assert m.tier1_distant_stubs is None
    assert m.hard_gates_passed is True
    assert m.to_dict()["tier1_distant_stubs"] is None


@pytest.mark.unit
def test_classify_visual_nets_across_all_12_analog_ip_cells() -> None:
    files = sorted(ANALOG_IP_DIR.glob("*.ckt.json"))
    assert len(files) == 12
    for fp in files:
        design = load_design(fp)
        assert design.ok, fp.name
        tiers = classify_visual_nets(design.root)
        assert isinstance(tiers, VisualNetTiers)
        # Disjoint Tier-1 / Tier-3 partition
        assert (tiers.tier1_signal_nets & tiers.tier3_stub_nets) == frozenset(), fp.name
        for rail in ("VDD", "VSS"):
            if rail in design.root.ports:
                assert rail in tiers.tier3_stub_nets, f"{fp.name}: {rail} should be Tier-3"

    # 5T OTA concrete check: diff_pair gates & output stay Tier-1, diode-tied load & B==S in Tier-2
    ota = load_design(ANALOG_IP_DIR / "01_five_t_ota.ckt.json").root
    ota_tiers = classify_visual_nets(ota)
    assert {"INP", "INM", "OUT"}.issubset(ota_tiers.tier1_signal_nets)
    assert {"VDD", "VSS"}.issubset(ota_tiers.tier3_stub_nets)
    assert any(p1 == "D" and p2 == "G" for _, p1, p2 in ota_tiers.tier2_micro_ties)


@pytest.mark.unit
def test_classify_visual_nets_clock_substrate_high_fanout_and_folded_protection() -> None:
    cdac = _make_folded_cdac_module()
    tiers = classify_visual_nets(cdac, high_fanout_threshold=4)
    # Folded TOP_P/TOP_N only have 2 visual incident pins (C_P<0:7> + C_DUMMY_P) and are protected by signal_paths
    assert "TOP_P" in tiers.tier1_signal_nets
    assert "TOP_N" in tiers.tier1_signal_nets
    assert (tiers.tier1_signal_nets & tiers.tier3_stub_nets) == frozenset()

    # Clock, digital, substrate-only, and unprotected high-fanout nets go to Tier-3
    doc = {
        "$schema": "cktir/v0.2",
        "module": "TIERS_TEST",
        "ports": {
            "CLK": "in clock",
            "EN": "in digital",
            "INP": "in signal",
            "OUT": "out signal",
            "VBIAS_FAN": "in signal",
            "PSUB": "inout signal",
            "VDD": "inout power",
            "VSS": "inout power",
        },
        "devices": {
            "M0": "nmos (OUT INP VSS B=PSUB) w=2u l=180n",
            "M1": "nmos (N1 CLK VSS B=PSUB) w=2u l=180n",
            "M2": "nmos (N2 EN VSS B=PSUB) w=2u l=180n",
            "M3": "nmos (N3 VBIAS_FAN VSS B=VSS) w=2u l=180n",
            "M4": "nmos (N4 VBIAS_FAN VSS B=VSS) w=2u l=180n",
            "M5": "nmos (N5 VBIAS_FAN VSS B=VSS) w=2u l=180n",
            "M6": "nmos (N6 VBIAS_FAN VSS B=VSS) w=2u l=180n",
            "R1": "res (OUT VDD SUB=VDD) 10k",
        },
    }
    mod = parse_design_dict(doc).root
    t = classify_visual_nets(mod, high_fanout_threshold=4)
    assert {"CLK", "EN", "PSUB", "VBIAS_FAN", "VDD", "VSS"}.issubset(t.tier3_stub_nets)
    assert {"INP", "OUT"}.issubset(t.tier1_signal_nets)
    assert ("M3", "B", "S") in t.tier2_micro_ties
    assert ("R1", "SUB", "N") in t.tier2_micro_ties


@pytest.mark.unit
def test_validate_geometry_plan_folded_vs_scalar_and_mixed_rejection() -> None:
    cdac = _make_folded_cdac_module()

    # 1. Valid folded anchor plan
    folded_plan = ModuleGeometryPlan(
        module_name=cdac.name,
        grid_step=10.0,
        placements={
            "C_P<0:7>": PlacedSymbolPlan("C_P<0:7>", 0.0, 0.0),
            "C_N<0:7>": PlacedSymbolPlan("C_N<0:7>", 40.0, 0.0),
            "C_DUMMY_P": PlacedSymbolPlan("C_DUMMY_P", 0.0, 40.0),
            "C_DUMMY_N": PlacedSymbolPlan("C_DUMMY_N", 40.0, 40.0),
        },
        wires={},
    )
    assert validate_geometry_plan(folded_plan, cdac) == []

    # 2. Valid full scalar plan
    scalar_plan = ModuleGeometryPlan(
        module_name=cdac.name,
        grid_step=10.0,
        placements={ref: PlacedSymbolPlan(ref, float(i * 10), 0.0) for i, ref in enumerate(cdac.devices)},
        wires={},
    )
    assert validate_geometry_plan(scalar_plan, cdac) == []

    # 3. Reject mixed folded + scalar partial coverage
    mixed = dict(folded_plan.placements)
    mixed["C_P0"] = PlacedSymbolPlan("C_P0", 10.0, 10.0)
    errs = validate_geometry_plan(ModuleGeometryPlan(cdac.name, 10.0, mixed, {}), cdac)
    assert any("mixed folded anchor" in e for e in errs)

    # 4. Reject missing anchor
    missing = dict(folded_plan.placements)
    del missing["C_N<0:7>"]
    errs_m = validate_geometry_plan(ModuleGeometryPlan(cdac.name, 10.0, missing, {}), cdac)
    assert any("C_N<0:7>" in e for e in errs_m)


@pytest.mark.unit
def test_audit_svg_connectivity_folded_array_pass_open_and_short() -> None:
    cdac = _make_folded_cdac_module()
    pin_coords = {
        ("C_P<0:7>", "P"): (100.0, 100.0),
        ("C_P<0:7>", "N"): (100.0, 140.0),
        ("C_DUMMY_P", "P"): (140.0, 100.0),
        ("C_DUMMY_P", "N"): (140.0, 140.0),
        ("C_N<0:7>", "P"): (200.0, 100.0),
        ("C_N<0:7>", "N"): (200.0, 140.0),
        ("C_DUMMY_N", "P"): (240.0, 100.0),
        ("C_DUMMY_N", "N"): (240.0, 140.0),
    }

    def _svg(extra_wires: str = "", include_bp_wire: bool = True) -> str:
        bp_wire = '<path class="wire" d="M 60 140 L 100 140"/>' if include_bp_wire else ""
        return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 220">
          <g class="wires">
            <path d="M 100 100 L 140 100"/>
            <path d="M 200 100 L 240 100"/>
            <path d="M 140 140 L 140 180 L 240 180 L 240 140"/>
            {bp_wire}
            <path d="M 200 140 L 200 160 L 280 160"/>
            {extra_wires}
          </g>
          <g class="port-badge"><polygon points="60,140 50,135 50,145"/><text x="45" y="140">B_P&lt;0:7&gt;</text></g>
          <g class="port-badge"><polygon points="280,160 290,155 290,165"/><text x="295" y="160">B_N&lt;0:7&gt;</text></g>
        </svg>"""

    # 1. Clean folded SVG passes 0/0/0
    rep_ok = audit_svg_connectivity(CompiledSchematic(svg=_svg(), pin_coords=pin_coords), cdac)
    assert rep_ok.passed is True
    assert rep_ok.opens == () and rep_ok.shorts == () and rep_ok.floating_ports == ()

    # 2. Disconnected B_P<0:7> bus -> open + floating port
    rep_open = audit_svg_connectivity(CompiledSchematic(svg=_svg(include_bp_wire=False), pin_coords=pin_coords), cdac)
    assert rep_open.passed is False
    assert "B_P<0:7>" in rep_open.opens
    assert "B_P<0:7>" in rep_open.floating_ports

    # 3. Shorted B_P<0:7> and B_N<0:7> -> short detected
    short_wire = '<path class="wire" d="M 100 140 L 100 160 L 200 160"/>'
    rep_short = audit_svg_connectivity(CompiledSchematic(svg=_svg(extra_wires=short_wire), pin_coords=pin_coords), cdac)
    assert rep_short.passed is False
    assert ("B_N<0:7>", "B_P<0:7>") in rep_short.shorts
