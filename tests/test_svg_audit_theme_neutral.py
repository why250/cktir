"""Wave 0A tests: theme-neutral & <tspan>-aware zero-trust SVG connectivity audit."""
from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from cktir import CompiledSchematic, audit_svg_connectivity, parse_design_dict
from cktir.schematic._audit import _elem_segs, _vis_label


def _make_bias_stage_module():
    doc = {
        "$schema": "cktir/v0.2",
        "module": "THEME_NEUTRAL_STAGE",
        "ports": {
            "v_in": "in signal",
            "v_out": "out signal",
            "v_bp": "in signal",
            "VDD": "inout power",
            "VSS": "inout power",
        },
        "devices": {
            "M1": "nmos (v_out v_in VSS B=VSS) w=2u l=180n",
            "M2": "pmos (v_out v_bp VDD B=VDD) w=4u l=180n",
            "M3": "pmos (v_bp v_bp VDD B=VDD) w=4u l=180n",
        },
    }
    res = parse_design_dict(doc)
    assert res.ok, [d.to_dict() for d in res.diagnostics]
    return res.root


def _stage_pin_coords() -> dict[tuple[str, str], tuple[float, float]]:
    return {
        ("M1", "D"): (100.0, 140.0),
        ("M1", "G"): (70.0, 160.0),
        ("M1", "S"): (100.0, 180.0),
        ("M2", "S"): (100.0, 60.0),
        ("M2", "G"): (70.0, 80.0),
        ("M2", "D"): (100.0, 100.0),
        ("M3", "S"): (200.0, 60.0),
        ("M3", "G"): (170.0, 80.0),
        ("M3", "D"): (200.0, 100.0),
    }


@pytest.mark.unit
def test_vis_label_recursive_tspan_and_anti_spoofing() -> None:
    el_plain = ET.fromstring("<text>V<tspan>DD</tspan></text>")
    assert _vis_label(el_plain, "data-net") == "VDD"

    el_underscore = ET.fromstring('<text data-net="v_bp">v<tspan>bp</tspan></text>')
    assert _vis_label(el_underscore, "data-net") == "v_bp"

    # Anti-spoofing: mismatched data-net must be ignored in favor of visible text
    el_spoof = ET.fromstring('<text data-net="GOOD">B<tspan>AD</tspan></text>')
    assert _vis_label(el_spoof, "data-net") == "BAD"

    # Helper parses both <path> and <line>
    assert _elem_segs(ET.fromstring('<line x1="10" y1="20" x2="30" y2="20"/>')) == [(10.0, 20.0, 30.0, 20.0)]
    assert _elem_segs(ET.fromstring('<path d="M 10 20 L 30 20"/>')) == [(10.0, 20.0, 30.0, 20.0)]


@pytest.mark.unit
def test_theme_neutral_monochrome_svg_with_tspan_passes_audit() -> None:
    mod = _make_bias_stage_module()
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 260 240">
      <g class="wires">
        <path d="M 100 100 L 100 140" stroke="#000000"/>
        <path d="M 100 120 L 140 120" stroke="#000000"/>
        <circle cx="100" cy="120" r="2.5"/>
        <path d="M 40 160 L 70 160" stroke="#000000"/>
        <path d="M 170 80 L 170 100 L 200 100" stroke="#000000"/>
      </g>
      <g class="net-stub">
        <line x1="50" y1="80" x2="70" y2="80" stroke="#000000"/>
        <text x="45" y="80" data-net="v_bp">v<tspan>bp</tspan></text>
      </g>
      <g class="net-stub">
        <line x1="170" y1="80" x2="150" y2="80" stroke="#000000"/>
        <text x="145" y="80" data-net="v_bp">v<tspan>bp</tspan></text>
      </g>
      <g class="power-rail">
        <path d="M 80 40 L 220 40" stroke="#000000"/>
        <line x1="100" y1="40" x2="100" y2="60" stroke="#000000"/>
        <line x1="200" y1="40" x2="200" y2="60" stroke="#000000"/>
        <text x="150" y="32" data-net="VDD">V<tspan>DD</tspan></text>
      </g>
      <g class="rail ground">
        <line x1="100" y1="180" x2="100" y2="200" stroke="#000000"/>
        <text x="100" y="212" data-net="VSS">V<tspan>SS</tspan></text>
      </g>
      <g class="port">
        <circle cx="40" cy="160" r="3" fill="#ffffff" stroke="#000000"/>
        <text x="28" y="160" data-port="v_in">v<tspan>in</tspan></text>
      </g>
      <g class="port">
        <circle cx="140" cy="120" r="3" fill="#ffffff" stroke="#000000"/>
        <text x="148" y="120" data-port="v_out">v<tspan>out</tspan></text>
      </g>
    </svg>"""
    rep = audit_svg_connectivity(CompiledSchematic(svg=svg, pin_coords=_stage_pin_coords()), mod)
    assert rep.passed is True
    assert rep.opens == ()
    assert rep.shorts == ()
    assert rep.floating_ports == ()


@pytest.mark.unit
def test_theme_neutral_audit_catches_genuine_open_and_spoofed_data_net() -> None:
    mod = _make_bias_stage_module()
    # 1. Spoofed data-net="v_bp" wrapping visible text "BAD" must NOT connect M2.G to M3.G
    spoof_svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 260 240">
      <g class="wires">
        <path d="M 100 100 L 100 140"/>
        <path d="M 40 160 L 70 160"/>
        <path d="M 170 80 L 170 100 L 200 100"/>
      </g>
      <g class="net-stub">
        <line x1="50" y1="80" x2="70" y2="80"/>
        <text x="45" y="80" data-net="v_bp">BAD</text>
      </g>
      <g class="net-stub">
        <line x1="170" y1="80" x2="150" y2="80"/>
        <text x="145" y="80" data-net="v_bp">v<tspan>bp</tspan></text>
      </g>
      <g class="power-rail">
        <path d="M 80 40 L 220 40"/>
        <line x1="100" y1="40" x2="100" y2="60"/>
        <line x1="200" y1="40" x2="200" y2="60"/>
        <text x="150" y="32">V<tspan>DD</tspan></text>
      </g>
      <g class="rail ground">
        <line x1="100" y1="180" x2="100" y2="200"/>
        <text x="100" y="212">V<tspan>SS</tspan></text>
      </g>
    </svg>"""
    rep_spoof = audit_svg_connectivity(CompiledSchematic(svg=spoof_svg, pin_coords=_stage_pin_coords()), mod)
    assert rep_spoof.passed is False
    assert "v_bp" in rep_spoof.opens

    # 2. Genuine open: missing M1.D to M2.D wire -> v_out open
    open_svg = spoof_svg.replace('<path d="M 100 100 L 100 140"/>', "")
    rep_open = audit_svg_connectivity(CompiledSchematic(svg=open_svg, pin_coords=_stage_pin_coords()), mod)
    assert rep_open.passed is False
    assert "v_out" in rep_open.opens


@pytest.mark.unit
def test_unmarked_ground_flag_binds_sole_ground_and_rejects_ambiguous_multi_ground() -> None:
    doc_single = {
        "$schema": "cktir/v0.2",
        "module": "SINGLE_GND",
        "ports": {"in": "in signal", "out": "out signal", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "M1": "nmos (out in VSS B=VSS) w=2u l=180n",
            "M2": "nmos (out in VSS B=VSS) w=2u l=180n",
        },
    }
    mod1 = parse_design_dict(doc_single).root
    assert mod1 is not None
    pins1 = {
        ("M1", "D"): (100.0, 60.0), ("M1", "G"): (70.0, 80.0), ("M1", "S"): (100.0, 100.0),
        ("M2", "D"): (200.0, 60.0), ("M2", "G"): (170.0, 80.0), ("M2", "S"): (200.0, 100.0),
    }
    svg1 = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 260 160">
      <g class="wires">
        <path d="M 100 60 L 200 60"/>
        <path d="M 70 80 L 170 80"/>
      </g>
      <g class="ground-flag"><path d="M 100 100 L 100 110"/><path d="M 93 110 L 107 110"/></g>
      <g class="ground-flag"><path d="M 200 100 L 200 110"/><path d="M 193 110 L 207 110"/></g>
    </svg>"""
    rep1 = audit_svg_connectivity(CompiledSchematic(svg=svg1, pin_coords=pins1), mod1)
    assert rep1.passed is True

    # Multi-ground module (AGND + DGND): unmarked ground-flag is ambiguous and must fail audit
    doc_multi = {
        "$schema": "cktir/v0.2",
        "module": "MULTI_GND",
        "ports": {"in": "in signal", "out": "out signal", "AGND": "inout power", "DGND": "inout power"},
        "devices": {
            "M1": "nmos (out in AGND B=AGND) w=2u l=180n",
            "M2": "nmos (out in AGND B=AGND) w=2u l=180n",
            "R1": "res (out DGND) r=1k",
        },
    }
    mod2 = parse_design_dict(doc_multi).root
    assert mod2 is not None
    pins2 = {**pins1, ("R1", "P"): (200.0, 60.0), ("R1", "N"): (240.0, 100.0)}
    rep2 = audit_svg_connectivity(CompiledSchematic(svg=svg1, pin_coords=pins2), mod2)
    assert rep2.passed is False
    assert "AGND" in rep2.opens
