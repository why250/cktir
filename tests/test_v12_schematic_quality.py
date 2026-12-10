"""Unit tests for CktIR v1.2 quantified schematic layout metrics, path merging, and distant stubs."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import compile_schematic, load_design, parse_design_dict  # noqa: E402


class TestV12SchematicQuality(unittest.TestCase):
    def test_single_path_conductors_and_compactness_metrics(self) -> None:
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        compiled = compile_schematic(design.root)
        self.assertEqual(compiled.metrics.device_overlaps, 0)
        self.assertGreater(compiled.metrics.area_utilization, 0.15)
        self.assertLessEqual(compiled.metrics.aspect_ratio, 3.5)
        self.assertIn("<path d=", compiled.svg)
        self.assertIn('stroke-linejoin="miter"', compiled.svg)
        self.assertNotIn("non-scaling-stroke", compiled.svg)

    def test_distant_cross_block_net_converts_to_labeled_stubs(self) -> None:
        # 7 devices force 3+ grid columns (> 360px horizontal span between first and last device)
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "LONG_CHAIN",
                "ports": {"VDD": "inout power v=1.8", "VSS": "inout power v=0", "IN": "in", "OUT": "out"},
                "devices": {
                    "R1": "res (IN N1) 1k",
                    "R2": "res (N1 N2) 1k",
                    "R3": "res (N2 N3) 1k",
                    "R4": "res (N3 N4) 1k",
                    "R5": "res (N4 N5) 1k",
                    "R6": "res (N5 N6) 1k",
                    "R7": "res (N6 N7) 1k",
                    "R8": "res (N7 OUT) 1k",
                    "C_FB": "cap (IN OUT) 1p",
                },
            }
        )
        compiled_solid = compile_schematic(design.root)
        self.assertEqual(compiled_solid.metrics.device_overlaps, 0)
        self.assertEqual(compiled_solid.metrics.distant_net_stubs, 0)
        self.assertTrue(compiled_solid.metrics.hard_gates_passed)

        compiled = compile_schematic(design.root, max_stub_span_x=360.0)
        self.assertEqual(compiled.metrics.device_overlaps, 0)
        self.assertGreaterEqual(compiled.metrics.distant_net_stubs, 1)


if __name__ == "__main__":
    unittest.main()
