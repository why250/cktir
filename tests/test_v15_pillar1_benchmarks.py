"""v1.5 Box IR schematic compiler & Pillar 1 Analog IP benchmark visual/structural gates."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from cktir.backend import SpiceBackend
from cktir.erc import lint_design
from cktir.motifs import build_box_ir, detect_motifs
from cktir.parser import load_design
from cktir.render_svg import GridSlotPlacementSolver, compile_schematic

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
    compiled = compile_schematic(design.root)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    m = compiled.metrics
    assert m.device_overlaps == 0, f"{ckt_path.name}: device_overlaps={m.device_overlaps}"
    assert m.wire_device_crossings == 0, f"{ckt_path.name}: wire_device_crossings={m.wire_device_crossings}"
    assert m.label_collisions == 0, f"{ckt_path.name}: label_collisions={m.label_collisions}"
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

    boxes = build_box_ir(design.root, motifs)
    xc_boxes = [b for b in boxes if b.kind == "cross_coupled_pair"]
    assert len(xc_boxes) == 2
    assert all(b.internal_45_cross and b.lane == "latch" for b in xc_boxes)

    compiled = compile_schematic(design.root)
    assert compiled.metrics.hard_gates_passed is True
    assert 'stroke-linecap="round"' in compiled.svg


def test_pluggable_placement_solver_protocol() -> None:
    design = load_design(PILLAR1_DIR / "01_five_t_ota.ckt.json")
    compiled = compile_schematic(design.root, solver=GridSlotPlacementSolver())
    assert compiled.metrics.hard_gates_passed is True
    assert compiled.metrics.device_count == 5
