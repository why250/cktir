"""Offline regression tests for PR-RF3 (G5 RF substrate-tap resistor folding)."""
from __future__ import annotations

import json
from pathlib import Path

from cktir.import_spice import decompose_flat_spice_module, import_spice_file
from cktir.parser import load_design, parse_design_dict
from cktir.schematic import compile_schematic


def test_g5_rf_vco_substrate_tap_folding_improves_aspect_ratio(tmp_path: Path) -> None:
    """12 rail-tied ntap1/ptap1 substrate taps fold into a compact bottom strip with 0 shorts."""
    lines = [
        ".subckt SYNTH_VCO VDD VCTRL GND FOUT VBGR",
        "MM1 OUTN OUTP VX SUB! sg13_lv_nmos w=20u l=0.13u ng=3",
        "MM2 OUTP OUTN VX SUB! sg13_lv_nmos w=20u l=0.13u ng=3",
        "MM3 OUTN OUTP VDD NW sg13_lv_pmos w=36u l=0.13u ng=5",
        "MM4 OUTP OUTN VDD NW sg13_lv_pmos w=36u l=0.13u ng=5",
        "MM5 VX VGS GND SUB! sg13_lv_nmos w=384u l=1u ng=48",
        "MM6 VGS VGS GND SUB! sg13_lv_nmos w=64u l=1u ng=8",
        "MM7 VGS VBGR VDD NW sg13_lv_pmos w=38u l=1u ng=5",
        "MM8 FOUT OUTP VDD NW sg13_lv_pmos w=15u l=0.13u ng=10",
        "MM9 FOUT OUTP GND SUB! sg13_lv_nmos w=1.5u l=0.13u ng=1",
        "CC1 OUTN OUTP 500f",
    ]
    for i in range(1, 7):
        lines.append(f"RR{i} VDD NW ntap1 A=9e-12 P=6e-5")
    for i in range(7, 13):
        lines.append(f"RR{i} GND SUB! ptap1 A=8e-12 P=5e-5")
    lines.append(".ends")

    sp = tmp_path / "SYNTH_VCO.spice"
    sp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    import_spice_file(sp, out_dir, pdk_profile="ihp_sg13g2")
    design = load_design(out_dir / "synth_vco.ckt.json")
    assert design.ok and design.root is not None

    cs = compile_schematic(design.root)
    assert cs.metrics.hard_gates_passed is True
    assert cs.metrics.connectivity_shorts == 0
    assert cs.metrics.aspect_ratio <= 4.5
    assert cs.metrics.layout_score >= 65.0


def test_g5_large_tap_heavy_block_decomposes_cleanly(tmp_path: Path) -> None:
    """Large (>40 device) tap-heavy analog blocks partition with 0 split motifs & 0 shorts."""
    lines = [
        ".subckt SYNTH_BGR VDD GND VBGR",
        "MM1 N1 N1 VDD VDD sg13_lv_pmos w=10u l=1u ng=2",
        "MM2 N2 N1 VDD VDD sg13_lv_pmos w=10u l=1u ng=2",
        "MM3 N1 INP TAIL GND sg13_lv_nmos w=8u l=1u ng=2",
        "MM4 N2 INN TAIL GND sg13_lv_nmos w=8u l=1u ng=2",
        "MM5 TAIL VBGR GND GND sg13_lv_nmos w=16u l=1u ng=4",
    ]
    for i in range(1, 21):
        lines.append(f"RRN{i} VDD NW ntap1 A=9e-12 P=6e-5")
    for i in range(1, 21):
        lines.append(f"RRP{i} GND SUB! ptap1 A=8e-12 P=5e-5")
    lines.append(".ends")

    sp = tmp_path / "SYNTH_BGR.spice"
    sp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    import_spice_file(sp, out_dir, pdk_profile="ihp_sg13g2")
    raw_doc = json.loads((out_dir / "synth_bgr.ckt.json").read_text(encoding="utf-8"))

    sub_mods, rep = decompose_flat_spice_module(raw_doc, max_devices_per_block=40, preserve_motifs=True)
    assert rep.split_motif_count == 0
    for sm in sub_mods.values():
        sd = parse_design_dict(sm, resolve_imports=False)
        assert sd.root is not None
        cs = compile_schematic(sd.root)
        assert cs.metrics.hard_gates_passed is True
        assert cs.metrics.connectivity_shorts == 0
