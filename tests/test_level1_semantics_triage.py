"""Tests for Wave 1D: Level-0 -> Level-1 SerDes progressive SPICE triage benchmark."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_BENCH_RF_DIR = Path(__file__).resolve().parents[1] / "benchmarks" / "external_rf"
if str(_BENCH_RF_DIR) not in sys.path:
    sys.path.insert(0, str(_BENCH_RF_DIR))

from run_serdes_level1_triage import (  # noqa: E402
    OVERLAY_DIR,
    SERDES_LEVEL1_TARGETS,
    compare_level0_vs_level1,
    format_comparison_markdown,
    run_triage,
)


@pytest.mark.unit
def test_serdes_level1_progressive_triage_all_four_blocks_pass_strict_audit(tmp_path: Path) -> None:
    results = run_triage(tmp_path)
    assert [r.block_id for r in results] == ["ctle_5g", "lc_vco_5g", "cp_v5", "slicer_5g"]
    for r in results:
        assert r.synthetic_pins == 0, f"{r.block_id} emitted synthetic P1..Pk pins"
        assert r.design_ok is True, f"{r.block_id} failed design validation"
        assert r.strict_warnings == 0, f"{r.block_id} emitted {r.strict_warnings} strict warnings"
        assert r.audit_ok is True, f"{r.block_id} failed G_sig semantics audit"
        assert r.stale_count == 0 and r.dangling_count == 0
        assert r.fresh_count >= 1


@pytest.mark.unit
def test_serdes_ssot_overlays_exist_and_have_zero_coordinates() -> None:
    forbidden = {"x", "y", "col", "row", "placements", "slots", "grid", "bbox", "width", "height", "orient", "rotation"}
    for target in SERDES_LEVEL1_TARGETS:
        p = OVERLAY_DIR / target["overlay"]
        assert p.is_file(), f"Missing SSOT overlay {p}"
        data = json.loads(p.read_text(encoding="utf-8"))
        assert data.get("schema") == "cktir-semantics/v0.2"
        assert not (set(data.keys()) & forbidden)


@pytest.mark.unit
def test_serdes_level0_vs_level1_comparison_preserves_svs_merkle_and_hard_gates(tmp_path: Path) -> None:
    from cktir import list_schematic_compilers

    if not list_schematic_compilers():
        pytest.skip("requires cktir[schematic]")
    comps = compare_level0_vs_level1(tmp_path)
    assert [c.block_id for c in comps] == ["ctle_5g", "lc_vco_5g", "cp_v5", "slicer_5g"]
    for c in comps:
        assert c.svs_invariant is True
        assert c.merkle_invariant is True
        assert c.audit_ok is True and c.stale_count == 0 and c.dangling_count == 0
        assert c.level0.hard_gates_passed is True
        assert c.level1.hard_gates_passed is True
    md = format_comparison_markdown(comps)
    assert "Touchstone 3" in md and "ctle_5g" in md and "slicer_5g" in md
