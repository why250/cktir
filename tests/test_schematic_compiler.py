"""Unit tests for CktIR v0.3 motif recognition and analog schematic SVG compiler."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    compile_schematic,
    detect_motifs,
    load_design,
    parse_design_dict,
)
from cktir.cli import main as cli_main  # noqa: E402


class TestSchematicCompiler(unittest.TestCase):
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

    def test_zero_overlap_hard_gate_across_all_examples(self) -> None:
        for example_name in ("diff_stage.ckt.json", "two_stage_opamp.ckt.json", "rc_lowpass.ckt.jsonc"):
            design = load_design(ROOT / "examples" / example_name)
            compiled = compile_schematic(design.root)
            self.assertEqual(compiled.metrics.device_overlaps, 0, msg=f"Overlap detected in {example_name}")
            self.assertGreater(compiled.metrics.layout_score, 50.0, msg=f"Low layout score in {example_name}")
            self.assertIn('<g class="wires">', compiled.svg)

    def test_dc_op_overlay_renders_voltage_badges_via_api_and_cli(self) -> None:
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        compiled = compile_schematic(design.root, dc_op={"OUT": 0.92, "TAIL": 0.35})
        self.assertIn("0.92V", compiled.svg)
        self.assertIn("0.35V", compiled.svg)

        with tempfile.TemporaryDirectory() as tmpdir:
            dc_file = Path(tmpdir) / "diff.dc_op.json"
            svg_file = Path(tmpdir) / "diff.svg"
            dc_file.write_text(json.dumps({"nodes": {"OUT": 0.88, "N1": 1.12}}), encoding="utf-8")
            rc = cli_main(
                [
                    "render",
                    str(ROOT / "examples" / "diff_stage.ckt.json"),
                    "--dc-op",
                    str(dc_file),
                    "-o",
                    str(svg_file),
                ]
            )
            self.assertEqual(rc, 0)
            svg_text = svg_file.read_text(encoding="utf-8")
            self.assertIn("0.88V", svg_text)
            self.assertIn("1.12V", svg_text)


    def test_backward_compatible_render_svg_shim_imports(self) -> None:
        from cktir.render_svg import (
            BuiltinSchematicCompiler,
            SchematicCompilerPlugin,
            _compute_compactness_metrics,
            _compute_dc_potential_rows,
            _parse_svg_path_segments,
        )

        self.assertTrue(callable(_compute_compactness_metrics))
        self.assertTrue(callable(_compute_dc_potential_rows))
        self.assertTrue(callable(_parse_svg_path_segments))
        self.assertIsInstance(BuiltinSchematicCompiler(), SchematicCompilerPlugin)

    def test_plugin_discovery_cli_render_and_connectivity_audit_enforcement(self) -> None:
        import contextlib
        import io
        from unittest.mock import patch

        from cktir import (
            SCHEMATIC_COMPILER_ENTRY_POINT_GROUP,
            CompiledSchematic,
            LayoutMetrics,
            WorkbenchKernel,
            discover_schematic_compilers,
            list_schematic_compilers,
        )
        from cktir.schematic import _plugin as plugin_mod

        class _MockBrokenPlugin:
            name = "mockflow"

            def compile(self, module, *, dc_op=None, solver="default"):
                # Deliberately return an empty SVG claiming zero opens/floating ports
                return CompiledSchematic(
                    svg=f'<svg data-compiler="mockflow" data-solver="{solver}"></svg>',
                    metrics=LayoutMetrics(
                        device_count=len(module.devices),
                        instance_count=len(module.instances),
                        motif_count=0,
                        device_overlaps=0,
                        total_wire_length=0.0,
                        wire_bends=0,
                        layout_score=99.0,
                        connectivity_opens=0,
                        connectivity_shorts=0,
                        floating_ports=0,
                    ),
                    pin_coords={("M1", "D"): (100.0, 100.0), ("M3", "D"): (100.0, 200.0), ("PORT", "OUT"): (220.0, 100.0)},
                )

        class _FakeEntryPoint:
            name = "mockflow"

            def load(self):
                return _MockBrokenPlugin

        orig_compilers = dict(plugin_mod._COMPILERS)
        orig_discovered = plugin_mod._DISCOVERED
        try:
            with patch.object(plugin_mod, "entry_points", return_value=[_FakeEntryPoint()]) as ep_mock:
                names = discover_schematic_compilers(force=True)
                ep_mock.assert_called_once_with(group=SCHEMATIC_COMPILER_ENTRY_POINT_GROUP)
                self.assertIn("builtin", names)
                self.assertIn("mockflow", names)
                self.assertIn("mockflow", list_schematic_compilers())

            # cktir info prints registered schematic compilers
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_info = cli_main(["info"])
            self.assertEqual(rc_info, 0)
            self.assertIn("Registered schematic compilers:", buf.getvalue())
            self.assertIn("mockflow", buf.getvalue())

            # compile_schematic enforces audit_svg_connectivity() on external plugin output
            design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
            compiled = compile_schematic(design.root, compiler="mockflow", solver="sa")
            self.assertIn('data-compiler="mockflow"', compiled.svg)
            self.assertIn('data-solver="sa"', compiled.svg)
            self.assertGreater(compiled.metrics.connectivity_opens + compiled.metrics.floating_ports, 0)
            self.assertFalse(compiled.metrics.hard_gates_passed)

            # CLI render --compiler mockflow delegates to plugin
            with tempfile.TemporaryDirectory() as tmpdir:
                out_svg = Path(tmpdir) / "mock.svg"
                rc = cli_main(
                    [
                        "render",
                        str(ROOT / "examples" / "diff_stage.ckt.json"),
                        "--compiler",
                        "mockflow",
                        "--solver",
                        "sa",
                        "-o",
                        str(out_svg),
                    ]
                )
                self.assertEqual(rc, 0)
                self.assertIn('data-compiler="mockflow"', out_svg.read_text(encoding="utf-8"))

            # WorkbenchKernel.render_svg passes compiler through
            wb = WorkbenchKernel()
            wb_res = wb.render_svg(ROOT / "examples" / "diff_stage.ckt.json", compiler="mockflow")
            self.assertIn('data-compiler="mockflow"', wb_res["svg"])
        finally:
            plugin_mod._COMPILERS.clear()
            plugin_mod._COMPILERS.update(orig_compilers)
            plugin_mod._DISCOVERED = orig_discovered


if __name__ == "__main__":
    unittest.main()
