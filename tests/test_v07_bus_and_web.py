"""Unit tests for CktIR v0.7 bus/array expansion, package-mode lint, and interactive Web Viewer."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pytest  # noqa: E402

from cktir import list_schematic_compilers, parse_design_dict  # noqa: E402


class TestV07BusAndWeb(unittest.TestCase):
    def test_array_bus_expansion_ascending_and_descending(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "R_LADDER",
                "ports": {"IN": "in", "OUT": "out", "TAP<0:2>": "out", "VSS": "inout power v=0"},
                "devices": {
                    "R_TOP": "res (IN N0) 1k",
                    "R<0:2>": "res (N<0:2> N<1:3>) 1k",
                    "C<2:0>": "cap (N<2:0> VSS) 100f",
                    "R_BOT": "res (N3 OUT) 1k",
                    "R_TAP<0:2>": "res (N<0:2> TAP<0:2>) 100",
                },
            }
        )
        self.assertTrue(design.ok, [d.to_dict() for d in design.diagnostics])
        self.assertIn("TAP0", design.root.ports)
        self.assertIn("TAP2", design.root.ports)
        self.assertEqual(design.root.devices["R0"].pins, {"P": "N0", "N": "N1"})
        self.assertEqual(design.root.devices["R2"].pins, {"P": "N2", "N": "N3"})
        self.assertEqual(design.root.devices["C2"].pins, {"P": "N2", "N": "VSS"})
        self.assertEqual(design.root.devices["C0"].pins, {"P": "N0", "N": "VSS"})

    def test_bus_width_mismatch_rejected(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "BAD_BUS",
                "ports": {"VSS": "inout power v=0"},
                "devices": {"C<0:3>": "cap (N<0:1> VSS) 100f"},
            }
        )
        self.assertFalse(design.ok)
        self.assertTrue(any(d.code == "BUS_WIDTH_MISMATCH" for d in design.diagnostics))

    def test_package_mode_module_too_large_warning(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "BIG_ARRAY",
                "ports": {"A": "in", "B": "out"},
                "devices": {"R<0:104>": "res (A B) 1k"},
            }
        )
        self.assertTrue(design.ok)
        self.assertTrue(any(d.code == "MODULE_TOO_LARGE" for d in design.diagnostics))

    def test_interactive_web_viewer_and_preview_svg_asset(self) -> None:
        if not list_schematic_compilers():
            pytest.skip("requires cktir[schematic]")
        from cktir_flow.viewer import build_viewer_html

        html = build_viewer_html(ROOT / "examples" / "diff_stage.ckt.json")
        self.assertIn("showTab('netlist'", html)
        self.assertIn("setZoom(", html)
        self.assertIn("id=\"inspector\"", html)

        preview_svg = (ROOT / "docs" / "assets" / "diff_stage_preview.svg").read_text(encoding="utf-8")
        self.assertIn("<svg ", preview_svg)
        self.assertIn("0.32V", preview_svg)
        self.assertIn("0.90V", preview_svg)


if __name__ == "__main__":
    unittest.main()
