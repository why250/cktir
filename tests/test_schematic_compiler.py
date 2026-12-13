"""Unit tests for CktIR v0.3 motif recognition and analog schematic SVG compiler."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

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


def test_h4_schematic_api_v1_exports_and_frozen_signatures() -> None:
    """Verify cktir.schematic.api v1 exports and frozen parameter lists."""
    import inspect

    from cktir.schematic import api

    assert api.API_VERSION == 1
    assert api.ASTAR_MAX_EXPANSIONS == 25000
    for cls_name in (
        "CompiledSchematic",
        "LayoutMetrics",
        "PlacementResult",
        "GridSlotPlacementSolver",
        "HighsMilpPlacementSolver",
    ):
        assert hasattr(api, cls_name)

    expected_sigs = {
        "render_device_symbol": ["dev", "cx", "cy", "flip_x", "horizontal"],
        "parse_svg_path_segments": ["d_attr"],
        "compute_compactness_metrics": ["bboxes"],
        "count_overlaps": ["bboxes"],
        "ground_flag_bbox": ["x", "y"],
        "power_flag_bbox": ["x", "y"],
        "port_badge_bbox": ["x", "y", "label", "side"],
        "count_wire_crossings": ["segments", "obstacles", "aux_obstacles"],
        "segment_hits_box": ["x1", "y1", "x2", "y2", "box", "inset"],
        "route_net_orthogonal": [
            "net", "points", "dc_val", "obstacles", "occupancy", "used_labels",
            "prefer_outer_lane", "other_pins", "prior_segs", "aux_obstacles",
            "allow_distant_stubs", "min_stub_span_x", "history_cost", "max_expansions",
        ],
        "stagger_y": ["target_y", "used_ys", "min_gap"],
    }
    for fn_name, expected_params in expected_sigs.items():
        fn = getattr(api, fn_name)
        assert list(inspect.signature(fn).parameters.keys()) == expected_params


def test_h4_layout_metrics_viewbox_and_above_vdd_hard_gates() -> None:
    """Forced viewbox_clipping and inverted_above_vdd independently fail hard_gates_passed."""
    from cktir.schematic.api import LayoutMetrics

    base = LayoutMetrics(
        device_count=2, instance_count=0, motif_count=1, device_overlaps=0,
        total_wire_length=100.0, wire_bends=2, layout_score=95.0,
    )
    assert base.hard_gates_passed is True
    assert base.audited_metrics == ()

    clipped = LayoutMetrics(
        device_count=2, instance_count=0, motif_count=1, device_overlaps=0,
        total_wire_length=100.0, wire_bends=2, layout_score=95.0,
        viewbox_clipping=1, audited_metrics=("viewbox_clipping",),
    )
    assert clipped.hard_gates_passed is False

    above_vdd = LayoutMetrics(
        device_count=2, instance_count=0, motif_count=1, device_overlaps=0,
        total_wire_length=100.0, wire_bends=2, layout_score=95.0,
        inverted_above_vdd=1, audited_metrics=("inverted_above_vdd",),
    )
    assert above_vdd.hard_gates_passed is False


def test_h4_placement_solver_discovery_fallback_and_broken_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test entry-point discovery, absent-plugin Grid fallback, and broken-plugin error reporting."""
    import importlib
    import importlib.metadata
    import importlib.util

    from cktir.schematic import _solvers
    from cktir.schematic.api import GridSlotPlacementSolver

    design = load_design(Path(__file__).resolve().parents[1] / "examples" / "diff_stage.ckt.json")
    assert design.ok

    # 1. Entry-point factories for 'sa' and 'milp'
    calls: list[str] = []

    class _FakeSA:
        def __init__(self, *, seed: int = 42, iterations: int = 120) -> None:
            self.seed = seed
            self.iterations = iterations

        def solve(self, module, motifs, boxes, power_rails, ground_rails):
            calls.append(f"sa:{self.seed}:{self.iterations}")
            return GridSlotPlacementSolver().solve(module, motifs, boxes, power_rails, ground_rails)

    class _FakeMILP:
        def __init__(self, *, time_limit_s: float = 2.0) -> None:
            self.time_limit_s = time_limit_s

        def solve(self, module, motifs, boxes, power_rails, ground_rails):
            calls.append(f"milp:{self.time_limit_s}")
            return GridSlotPlacementSolver().solve(module, motifs, boxes, power_rails, ground_rails)

    class _FakeEP:
        def __init__(self, name: str, obj: object, *, boom: bool = False) -> None:
            self.name = name
            self.value = f"fake:{name}"
            self._obj = obj
            self._boom = boom

        def load(self) -> object:
            if self._boom:
                raise ImportError("broken plugin dependency")
            return self._obj

    class _FakeEPs:
        def __init__(self, items: list[_FakeEP]) -> None:
            self._items = items

        def select(self, *, group: str = "") -> list[_FakeEP]:
            return self._items if group == _solvers.PLACEMENT_SOLVER_ENTRY_POINT_GROUP else []

    monkeypatch.setattr(importlib.metadata, "entry_points", lambda: _FakeEPs([_FakeEP("sa", _FakeSA), _FakeEP("milp", _FakeMILP)]))
    cs_sa = compile_schematic(design.root, solver="sa")
    assert cs_sa.solver_used == "sa"
    assert cs_sa.fallback_reason == ""
    cs_milp = compile_schematic(design.root, solver="milp")
    assert cs_milp.solver_used == "milp"
    assert cs_milp.fallback_reason == ""
    assert calls == ["sa:42:120", "milp:2.0"]

    # 2. Absent plugin -> clean fallback to Grid with visible fallback_reason
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda: _FakeEPs([]))
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None if name.startswith("cktir_flow") else importlib.machinery.ModuleSpec(name, None))
    cs_fb = compile_schematic(design.root, solver="sa")
    assert cs_fb.solver_used == "grid"
    assert "optional_plugin_absent" in cs_fb.fallback_reason
    assert cs_fb.metrics.hard_gates_passed is True

    # 3. Broken entry point -> raises RuntimeError (never silent fallback)
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda: _FakeEPs([_FakeEP("sa", None, boom=True)]))
    with pytest.raises(RuntimeError, match="Failed to load placement solver plugin"):
        compile_schematic(design.root, solver="sa")

    # 4. Installed but broken cktir_flow.solvers -> raises RuntimeError
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda: _FakeEPs([]))
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object() if name == "cktir_flow.solvers" else None)

    def _broken_import(name: str):
        if name == "cktir_flow.solvers":
            raise ImportError("corrupted solver wheel")
        return importlib.import_module(name)

    monkeypatch.setattr(_solvers.importlib, "import_module", _broken_import)
    with pytest.raises(RuntimeError, match="Installed 'cktir_flow.solvers' failed to import"):
        compile_schematic(design.root, solver="milp")


def test_v4_candidate_key_and_sar12_top_builtin_strict_clean(tmp_path: Path) -> None:
    from cktir import compile_schematic, import_spice_file, load_design
    from cktir.schematic import ConnectivityAuditReport, audit_svg_connectivity
    from cktir.schematic._compiler import _candidate_key

    clean = ConnectivityAuditReport(opens=(), shorts=(), passed=True, floating_ports=())
    dirty = ConnectivityAuditReport(opens=("NET_A",), shorts=(), passed=False, floating_ports=())
    assert _candidate_key(clean, 10, 20) < _candidate_key(dirty, 0, 0)
    assert _candidate_key(clean, 5, 30) < _candidate_key(clean, 6, 10)

    src = Path(__file__).resolve().parents[1] / "benchmarks" / "external_pdk" / "netlists" / "sky130_sar12_top_sch.spice"
    import_spice_file(src, tmp_path, pdk_profile="sky130")
    mod = load_design(tmp_path / "sar_adc_12bit.ckt.json").root
    p1 = compile_schematic(mod, compiler="builtin", solver="grid")
    p2 = compile_schematic(mod, compiler="builtin", solver="grid")
    assert p1.svg == p2.svg
    rep = audit_svg_connectivity(p1, mod)
    assert rep.passed and not rep.opens and not rep.shorts and not rep.floating_ports
    assert p1.metrics.hard_gates_passed is True


def test_h1_plugin_first_dispatch_and_unavailable_error() -> None:
    """Default compiler prefers installed external plugins and raises SchematicCompilerUnavailableError if empty."""
    import warnings
    from unittest.mock import patch

    from cktir import (
        CompiledSchematic,
        LayoutMetrics,
        SchematicCompilerUnavailableError,
        get_schematic_compiler,
    )
    from cktir.schematic import _plugin as plugin_mod
    from cktir.schematic import api as schematic_api

    class _FakeFlow:
        name = "flow"

        def compile(self, module, *, dc_op=None, solver="default"):
            return CompiledSchematic(svg="<svg/>", metrics=LayoutMetrics(0, 0, 0, 0, 0.0, 0, 100.0))

    class _FakeAlpha:
        name = "alpha"

        def compile(self, module, *, dc_op=None, solver="default"):
            return CompiledSchematic(svg="<svg/>", metrics=LayoutMetrics(0, 0, 0, 0, 0.0, 0, 100.0))

    with (
        patch.dict(plugin_mod._COMPILERS, {"builtin": plugin_mod.BuiltinSchematicCompiler(), "flow": _FakeFlow()}, clear=True),
        patch.object(plugin_mod, "_DISCOVERED", True),
    ):
        assert get_schematic_compiler("default").name == "flow"
        assert get_schematic_compiler("").name == "flow"
        assert get_schematic_compiler("builtin").name == "builtin"

    with (
        patch.dict(plugin_mod._COMPILERS, {"builtin": plugin_mod.BuiltinSchematicCompiler(), "alpha": _FakeAlpha()}, clear=True),
        patch.object(plugin_mod, "_DISCOVERED", True),
    ):
        assert get_schematic_compiler("default").name == "alpha"

    with (
        patch.dict(plugin_mod._COMPILERS, {}, clear=True),
        patch.object(plugin_mod, "_DISCOVERED", True),
    ):
        with pytest.raises(SchematicCompilerUnavailableError, match=r"cktir\[schematic\]"):
            get_schematic_compiler("default")
        with pytest.raises(SchematicCompilerUnavailableError):
            get_schematic_compiler("flow")

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", DeprecationWarning)
        _ = schematic_api.route_net_orthogonal
    assert any(issubclass(w.category, DeprecationWarning) for w in caught)
