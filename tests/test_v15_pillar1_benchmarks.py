"""v1.5 Box IR schematic compiler & Pillar 1 Analog IP benchmark visual/structural gates."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from cktir.backend import SpiceBackend
from cktir.erc import lint_design
from cktir.motifs import detect_motifs
from cktir.parser import load_design
from cktir.schematic import compile_schematic, list_schematic_compilers

PILLAR1_DIR = Path(__file__).resolve().parent.parent / "benchmarks" / "analog_ip"
PILLAR1_FILES = sorted(PILLAR1_DIR.glob("*.ckt.json"))


def test_pillar1_benchmark_count() -> None:
    assert len(PILLAR1_FILES) >= 12


@pytest.mark.parametrize("ckt_path", PILLAR1_FILES, ids=[p.stem for p in PILLAR1_FILES])
def test_pillar1_erc_netlist_and_visual_hard_gates(ckt_path: Path) -> None:
    design = load_design(ckt_path)
    diags = lint_design(design)
    assert not diags, f"ERC failed for {ckt_path.name}: {diags}"

    netlist = SpiceBackend().emit_netlist(design)
    assert f".subckt {design.root.name}" in netlist

    t0 = time.perf_counter()
    if not list_schematic_compilers():
        pytest.skip("requires cktir[schematic]")
    compiled = compile_schematic(design.root)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    m = compiled.metrics
    assert m.device_overlaps == 0, f"{ckt_path.name}: device_overlaps={m.device_overlaps}"
    assert m.wire_device_crossings == 0, f"{ckt_path.name}: wire_device_crossings={m.wire_device_crossings}"
    assert m.label_collisions == 0, f"{ckt_path.name}: label_collisions={m.label_collisions}"
    assert m.floating_ports == 0, f"{ckt_path.name}: floating_ports={m.floating_ports}"
    assert m.distant_net_stubs == 0, f"{ckt_path.name}: distant_net_stubs={m.distant_net_stubs}"
    assert m.hard_gates_passed is True
    assert m.aspect_ratio <= 3.5, f"{ckt_path.name}: aspect_ratio={m.aspect_ratio}"
    assert elapsed_ms < 150.0, f"{ckt_path.name}: render took {elapsed_ms:.1f}ms"
    assert len(compiled.boxes) >= 1
    assert compiled.svg.startswith("<svg ")


def test_strongarm_cross_coupled_box_ir_and_45_deg_primitive() -> None:
    design = load_design(PILLAR1_DIR / "10_strongarm_comparator.ckt.json")
    motifs = detect_motifs(design.root)
    xc_motifs = [m for m in motifs if m.kind == "cross_coupled_pair"]
    assert len(xc_motifs) == 2


    if not list_schematic_compilers():
        pytest.skip("requires cktir[schematic]")
    compiled = compile_schematic(design.root)
    assert compiled.metrics.hard_gates_passed is True
    assert 'stroke-linecap="round"' in compiled.svg


def test_pluggable_placement_solver_protocol() -> None:
    design = load_design(PILLAR1_DIR / "01_five_t_ota.ckt.json")
    if not list_schematic_compilers():
        pytest.skip("requires cktir[schematic]")
    compiled = compile_schematic(design.root)
    assert compiled.metrics.hard_gates_passed is True
    assert compiled.metrics.device_count == 5


def test_pr_s2_zero_active_devices_above_vdd_across_all_benchmarks() -> None:
    """PR-S2 hard invariant: no active transistor (MOS/BJT) sits above the unified VDD top rail."""
    import xml.etree.ElementTree as ET

    if not list_schematic_compilers():
        pytest.skip("requires cktir[schematic]")

    from cktir.schematic.api import parse_svg_path_segments as _parse_svg_path_segments

    bench_root = Path(__file__).resolve().parent.parent / "benchmarks"
    all_benchmarks = sorted(bench_root.rglob("*.ckt.json"))
    assert len(all_benchmarks) >= 23

    for ckt_path in all_benchmarks:
        mod = load_design(ckt_path).root
        compiled = compile_schematic(mod)
        root = ET.fromstring(compiled.svg)
        vdd_ys = [
            y1
            for el in root
            if el.tag.rsplit("}", 1)[-1] == "path" and el.attrib.get("stroke") == "#dc2626"
            for _x1, y1, _x2, y2 in _parse_svg_path_segments(el.attrib.get("d", ""))
            if abs(y1 - y2) < 0.5
        ]
        if not vdd_ys:
            continue
        vdd_rail_y = min(vdd_ys)
        for ref, dev in mod.devices.items():
            if dev.kind in ("nmos", "pmos", "npn", "pnp"):
                pin_ys = [
                    compiled.pin_coords[(ref, pn)][1]
                    for pn in ("D", "S", "G", "C", "E", "B")
                    if (ref, pn) in compiled.pin_coords
                ]
                if pin_ys:
                    assert min(pin_ys) >= vdd_rail_y, (
                        f"{ckt_path.name}: {ref} has pin at y={min(pin_ys)} above VDD rail y={vdd_rail_y}"
                    )


def test_pr_s2_dc_potential_rows_and_bandgap_horizontal_mirror_unfolding() -> None:
    """PR-S2 stratifies DC potential rows and unfolds MP1/MP2/MP3 horizontally with aligned branch loads."""
    from cktir.motifs import classify_rails
    if not list_schematic_compilers():
        pytest.skip("requires cktir[schematic]")
    from cktir_flow.layer_c.dc_stratify import _compute_dc_potential_rows

    design = load_design(PILLAR1_DIR / "08_bandgap_ref.ckt.json")
    mod = design.root
    pr, gr = classify_rails(mod)
    rows = _compute_dc_potential_rows(mod, detect_motifs(mod), pr, gr)
    assert rows["MP1"] == 0 and rows["MP2"] == 0 and rows["MP3"] == 0
    assert rows["M5"] == 2
    assert rows["Q1"] == 2 and rows["Q2"] == 2 and rows["Q3"] == 2

    compiled = compile_schematic(mod)
    assert compiled.metrics.hard_gates_passed is True
    # MP1, MP2, MP3 share the top PMOS mirror row and unfold horizontally left-to-right
    s_ys = [compiled.pin_coords[(r, "S")][1] for r in ("MP1", "MP2", "MP3")]
    s_xs = [compiled.pin_coords[(r, "S")][0] for r in ("MP1", "MP2", "MP3")]
    assert len(set(s_ys)) == 1
    assert s_xs[0] < s_xs[1] < s_xs[2]
    # Downstream loads align vertically beneath their mirror legs
    assert compiled.pin_coords[("Q1", "E")][0] == compiled.pin_coords[("MP1", "D")][0]
    assert compiled.pin_coords[("R1", "P")][0] == compiled.pin_coords[("MP2", "D")][0]
    assert compiled.pin_coords[("Q2", "E")][0] == compiled.pin_coords[("MP2", "D")][0]
    assert compiled.pin_coords[("R2", "P")][0] == compiled.pin_coords[("MP3", "D")][0]
    assert compiled.pin_coords[("Q3", "E")][0] == compiled.pin_coords[("MP3", "D")][0]
