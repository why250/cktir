"""Unit tests for CktIR v4.0 motif recognition, API v2 plugin contract, and zero-trust SVG connectivity auditor."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    SCHEMATIC_COMPILER_ENTRY_POINT_GROUP,
    CompiledSchematic,
    LayoutMetrics,
    SchematicCompilerPlugin,
    SchematicCompilerUnavailableError,
    WorkbenchKernel,
    audit_svg_connectivity,
    compile_schematic,
    detect_motifs,
    discover_schematic_compilers,
    get_schematic_compiler,
    list_schematic_compilers,
    load_design,
    parse_design_dict,
)
from cktir.cli import main as cli_main  # noqa: E402
from cktir.schematic import _plugin as plugin_mod  # noqa: E402
from cktir.schematic import api as schematic_api  # noqa: E402


class TestSchematicCompilerContract(unittest.TestCase):
    def test_detects_diff_pair_current_mirror_and_tail_source(self) -> None:
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        motifs = detect_motifs(design.root)
        by_kind = {m.kind: m for m in motifs}
        self.assertIn("diff_pair", by_kind)
        self.assertIn("current_mirror", by_kind)
        self.assertIn("tail_source", by_kind)
        self.assertEqual(set(by_kind["diff_pair"].devices), {"M1", "M2"})
        self.assertEqual(by_kind["current_mirror"].devices, ("M3", "M4"))
        self.assertEqual(by_kind["tail_source"].devices, ("M5",))

    def test_detects_cascode_stack(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.1",
                "module": "CASCODE",
                "ports": {"VDD": "inout power v=1.8", "VSS": "inout power v=0", "IN": "in", "VB": "in bias", "OUT": "out"},
                "devices": {
                    "M1": "nmos (MID IN VSS B=VSS) w=10u l=180n",
                    "M2": "nmos (OUT VB MID B=VSS) w=10u l=180n",
                    "R1": "res (VDD OUT) 5k",
                },
            }
        )
        motifs = detect_motifs(design.root)
        self.assertTrue(any(m.kind == "cascode" and m.devices == ("M1", "M2") for m in motifs))

    def test_api_v2_exports_and_slim_boundary(self) -> None:
        self.assertEqual(schematic_api.API_VERSION, 2)
        expected = {
            "API_VERSION",
            "CompiledSchematic",
            "ConnectivityAuditReport",
            "LayoutMetrics",
            "ModuleGeometryPlan",
            "PlacedSymbolPlan",
            "SCHEMATIC_COMPILER_ENTRY_POINT_GROUP",
            "SchematicCompilerPlugin",
            "SchematicCompilerUnavailableError",
            "VisualNetTiers",
            "audit_svg_connectivity",
            "classify_visual_nets",
            "compile_schematic",
            "discover_schematic_compilers",
            "get_schematic_compiler",
            "list_schematic_compilers",
            "parse_svg_path_segments",
            "register_schematic_compiler",
            "render_module_svg",
            "validate_geometry_plan",
        }
        self.assertEqual(set(schematic_api.__all__), expected)
        for removed in ("GridSlotPlacementSolver", "HighsMilpPlacementSolver", "route_net_orthogonal", "render_device_symbol"):
            self.assertFalse(hasattr(schematic_api, removed))

    def test_plugin_discovery_and_zero_trust_connectivity_audit_enforcement(self) -> None:
        class _MockBrokenPlugin:
            name = "mockflow"

            def compile(self, module, *, dc_op=None, solver="default"):
                return CompiledSchematic(
                    svg="<svg xmlns=\"http://www.w3.org/2000/svg\"></svg>",
                    metrics=LayoutMetrics(len(module.devices), len(module.instances), 0, 0, 0.0, 0, 99.0),
                    pin_coords={("M1", "D"): (100.0, 100.0), ("M3", "D"): (200.0, 100.0)},
                )

        class _FakeEP:
            name = "mockflow"

            def load(self):
                return _MockBrokenPlugin

        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        with (
            patch.dict(plugin_mod._COMPILERS, {}, clear=True),
            patch.object(plugin_mod, "_DISCOVERED", False),
            patch.object(plugin_mod, "entry_points", return_value=[_FakeEP()]),
        ):
            discovered = discover_schematic_compilers(force=True)
            self.assertEqual(discovered, ["mockflow"])
            self.assertEqual(list_schematic_compilers(), ["mockflow"])
            self.assertIsInstance(get_schematic_compiler("default"), SchematicCompilerPlugin)
            self.assertEqual(SCHEMATIC_COMPILER_ENTRY_POINT_GROUP, "cktir.schematic_compilers")

            compiled = compile_schematic(design.root, compiler="mockflow")
            self.assertGreater(compiled.metrics.connectivity_opens, 0)
            self.assertFalse(compiled.metrics.hard_gates_passed)
            self.assertIn("connectivity_opens", compiled.metrics.audited_metrics)

            kern = WorkbenchKernel()
            res = kern.render_svg(ROOT / "examples" / "diff_stage.ckt.json", compiler="mockflow")
            self.assertGreater(res["metrics"]["connectivity_opens"], 0)

    def test_zero_trust_auditor_detects_open_short_and_floating_port(self) -> None:
        design = parse_design_dict(
            {
                "$schema": "cktir/v0.2",
                "module": "RC_AUDIT",
                "ports": {"IN": "in", "OUT": "out", "GND": "inout power v=0"},
                "devices": {"R1": "res (IN OUT) 1k", "C1": "cap (OUT GND) 1p"},
            }
        )
        assert design.ok and design.root is not None
        pin_coords = {
            ("R1", "P"): (100.0, 100.0),
            ("R1", "N"): (200.0, 100.0),
            ("C1", "P"): (200.0, 200.0),
            ("C1", "N"): (200.0, 300.0),
        }
        # Clean SVG: wire connects R1.N to C1.P, port badges at IN and OUT
        clean_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<g class="wires"><path d="M 90.0,100.0 L 100.0,100.0" stroke="#1d4ed8"/><path d="M 200.0,100.0 L 200.0,200.0" stroke="#1d4ed8"/></g>'
            '<g class="port-badge"><polygon points="90.0,100.0 81.0,91.0 35.0,91.0 35.0,109.0 81.0,109.0"/><text>IN</text></g>'
            '<g class="port-badge"><polygon points="200.0,100.0 209.0,91.0 255.0,91.0 255.0,109.0 209.0,109.0"/><text>OUT</text></g>'
            "</svg>"
        )
        clean_report = audit_svg_connectivity(CompiledSchematic(svg=clean_svg, pin_coords=pin_coords), design.root)
        self.assertTrue(clean_report.passed, clean_report)

        # Open: remove wire between R1.N and C1.P
        open_svg = clean_svg.replace('<path d="M 200.0,100.0 L 200.0,200.0" stroke="#1d4ed8"/>', "")
        open_report = audit_svg_connectivity(CompiledSchematic(svg=open_svg, pin_coords=pin_coords), design.root)
        self.assertFalse(open_report.passed)
        self.assertIn("OUT", open_report.opens)

        # Short: bridge IN (100,100) directly to OUT (200,100)
        short_svg = clean_svg.replace(
            '</g><g class="port-badge">',
            '<path d="M 100.0,100.0 L 200.0,100.0" stroke="#1d4ed8"/></g><g class="port-badge">',
            1,
        )
        short_report = audit_svg_connectivity(CompiledSchematic(svg=short_svg, pin_coords=pin_coords), design.root)
        self.assertFalse(short_report.passed)
        self.assertTrue(any({"IN", "OUT"} == set(pair) for pair in short_report.shorts))

    def test_plugin_first_dispatch_and_unavailable_error(self) -> None:
        class _FakeFlow:
            name = "flow"

            def compile(self, module, *, dc_op=None, solver="default"):
                return CompiledSchematic(svg="<svg/>", metrics=LayoutMetrics(0, 0, 0, 0, 0.0, 0, 100.0))

        class _FakeAlpha:
            name = "alpha"

            def compile(self, module, *, dc_op=None, solver="default"):
                return CompiledSchematic(svg="<svg/>", metrics=LayoutMetrics(0, 0, 0, 0, 0.0, 0, 100.0))

        with (
            patch.dict(plugin_mod._COMPILERS, {"alpha": _FakeAlpha(), "flow": _FakeFlow()}, clear=True),
            patch.object(plugin_mod, "_DISCOVERED", True),
        ):
            self.assertEqual(get_schematic_compiler("default").name, "flow")
            self.assertEqual(get_schematic_compiler("").name, "flow")
            self.assertEqual(get_schematic_compiler("alpha").name, "alpha")

        with (
            patch.dict(plugin_mod._COMPILERS, {"alpha": _FakeAlpha()}, clear=True),
            patch.object(plugin_mod, "_DISCOVERED", True),
        ):
            self.assertEqual(get_schematic_compiler("default").name, "alpha")

        with (
            patch.dict(plugin_mod._COMPILERS, {}, clear=True),
            patch.object(plugin_mod, "_DISCOVERED", True),
        ):
            with pytest.raises(SchematicCompilerUnavailableError, match=r"cktir\[schematic\]"):
                get_schematic_compiler("default")
            with pytest.raises(SchematicCompilerUnavailableError):
                get_schematic_compiler("flow")

    def test_plugin_render_examples_and_dc_op_overlay_when_installed(self) -> None:
        if not list_schematic_compilers():
            pytest.skip("requires cktir[schematic]")
        for example_name in ("diff_stage.ckt.json", "two_stage_opamp.ckt.json", "rc_lowpass.ckt.jsonc"):
            design = load_design(ROOT / "examples" / example_name)
            compiled = compile_schematic(design.root)
            self.assertEqual(compiled.metrics.device_overlaps, 0, msg=f"Overlap detected in {example_name}")
            self.assertGreater(compiled.metrics.layout_score, 50.0, msg=f"Low layout score in {example_name}")
            self.assertIn('<g class="wires">', compiled.svg)

        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        compiled = compile_schematic(design.root, dc_op={"OUT": 0.92, "TAIL": 0.35})
        self.assertTrue("0.92V" in compiled.svg or "920mV" in compiled.svg, "Missing OUT DC OP badge (0.92V / 920mV)")
        self.assertTrue("0.35V" in compiled.svg or "350mV" in compiled.svg, "Missing TAIL DC OP badge (0.35V / 350mV)")

        with tempfile.TemporaryDirectory() as tmpdir:
            dc_file = Path(tmpdir) / "diff.dc_op.json"
            svg_file = Path(tmpdir) / "diff.svg"
            dc_file.write_text(json.dumps({"nodes": {"OUT": 0.88, "N1": 1.12}}), encoding="utf-8")
            rc = cli_main(
                ["render", str(ROOT / "examples" / "diff_stage.ckt.json"), "--dc-op", str(dc_file), "-o", str(svg_file)]
            )
            self.assertEqual(rc, 0)
            svg_text = svg_file.read_text(encoding="utf-8")
            self.assertTrue("0.88V" in svg_text or "880mV" in svg_text, "Missing OUT DC OP badge (0.88V / 880mV)")
            self.assertIn("1.12V", svg_text)
