"""R2 tests: host-side geometry handoff contract validation and --layout-compiler flow/auto semantics."""
from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from cktir import load_design
from cktir.cli import main as cli_main
from cktir.schematic.api import (
    API_VERSION,
    ModuleGeometryPlan,
    PlacedSymbolPlan,
    SchematicCompilerUnavailableError,
    validate_geometry_plan,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
BENCH_OTA = REPO_ROOT / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json"
SAR_TOP = REPO_ROOT / "benchmarks" / "sar_adc" / "sar_adc_top.ckt.json"


def test_validate_geometry_plan_covers_devices_instances_and_rejects_bad_plans() -> None:
    assert API_VERSION == 2
    sar = load_design(SAR_TOP)
    assert sar.ok and len(sar.root.instances) == 7

    # Empty plan for hierarchical top must fail naming missing instances
    empty = SimpleNamespace(module_name=sar.root.name, grid_step=20.0, placements={}, wires={})
    errs = validate_geometry_plan(empty, sar.root)
    assert errs and any("missing placements" in e for e in errs)

    # Complete duck-typed plan passes cleanly
    full_placements = {iname: PlacedSymbolPlan(ref=iname, x=100.0, y=200.0) for iname in sar.root.instances}
    good = ModuleGeometryPlan(
        module_name=sar.root.name,
        grid_step=20.0,
        placements=full_placements,
        wires={"VCM": ((0.0, 0.0, 20.0, 0.0),)},
    )
    assert validate_geometry_plan(good, sar.root) == []

    # Non-finite coordinates and invalid grid_step rejected
    bad_grid = ModuleGeometryPlan(sar.root.name, 0.0, full_placements, {})
    assert any("grid_step" in e for e in validate_geometry_plan(bad_grid, sar.root))
    first_inst = next(iter(sar.root.instances))
    bad_coord = dict(full_placements)
    bad_coord[first_inst] = PlacedSymbolPlan(first_inst, math.nan, 0.0)
    assert any("non-finite" in e for e in validate_geometry_plan(ModuleGeometryPlan(sar.root.name, 20.0, bad_coord, {}), sar.root))


def test_materialize_layout_compiler_flow_fails_loudly_and_auto_falls_back_explicitly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    class _BackendWithPlan:
        def materialize(self, design: object, out_dir: Path, *, geometry_plan: object = None) -> list[Path]:
            out_dir.mkdir(parents=True, exist_ok=True)
            f = out_dir / "out.txt"
            f.write_text("ok", encoding="utf-8")
            return [f]

    class _BackendNoPlan:
        def materialize(self, design: object, out_dir: Path) -> list[Path]:
            out_dir.mkdir(parents=True, exist_ok=True)
            f = out_dir / "out.txt"
            f.write_text("ok", encoding="utf-8")
            return [f]

    # Case 1: Backend cannot consume geometry_plan
    monkeypatch.setattr("cktir.cli._eda.get_backend", lambda _n: _BackendNoPlan())
    out_flow_1 = tmp_path / "c1_flow"
    rc1 = cli_main(["materialize", str(BENCH_OTA), "-b", "dummy", "-o", str(out_flow_1), "--layout-compiler", "flow"])
    assert rc1 == 2 and not out_flow_1.exists()
    assert "does not accept geometry_plan" in capsys.readouterr().err

    out_auto_1 = tmp_path / "c1_auto"
    rc1a = cli_main(["materialize", str(BENCH_OTA), "-b", "dummy", "-o", str(out_auto_1), "--layout-compiler", "auto"])
    assert rc1a == 0 and (out_auto_1 / "out.txt").is_file()
    assert "layout: builtin (flow unavailable:" in capsys.readouterr().out

    # Case 2: Plugin lacks compile_geometry
    monkeypatch.setattr("cktir.cli._eda.get_backend", lambda _n: _BackendWithPlan())
    monkeypatch.setattr("cktir.schematic.api.get_schematic_compiler", lambda _n: SimpleNamespace(name="flow"))
    out_flow_2 = tmp_path / "c2_flow"
    rc2 = cli_main(["materialize", str(BENCH_OTA), "-b", "dummy", "-o", str(out_flow_2), "--layout-compiler", "flow"])
    assert rc2 == 2 and not out_flow_2.exists()
    assert "compile_geometry" in capsys.readouterr().err

    out_auto_2 = tmp_path / "c2_auto"
    rc2a = cli_main(["materialize", str(BENCH_OTA), "-b", "dummy", "-o", str(out_auto_2), "--layout-compiler", "auto"])
    assert rc2a == 0 and "layout: builtin (flow unavailable:" in capsys.readouterr().out

    # Case 3: Plugin returns empty placements for hierarchical SAR_ADC_8B_TOP
    stub_empty = SimpleNamespace(
        name="flow",
        compile_geometry=lambda mod: SimpleNamespace(module_name=mod.name, grid_step=20.0, placements={}, wires={}),
    )
    monkeypatch.setattr("cktir.schematic.api.get_schematic_compiler", lambda _n: stub_empty)
    out_flow_3 = tmp_path / "c3_flow"
    rc3 = cli_main(["materialize", str(SAR_TOP), "-b", "dummy", "-o", str(out_flow_3), "--layout-compiler", "flow"])
    assert rc3 == 2 and not out_flow_3.exists()
    assert "missing placements" in capsys.readouterr().err

    # Case 4: Plugin unavailable
    def _unavail(_n: str) -> object:
        raise SchematicCompilerUnavailableError("flow not installed")

    monkeypatch.setattr("cktir.schematic.api.get_schematic_compiler", _unavail)
    out_flow_4 = tmp_path / "c4_flow"
    rc4 = cli_main(["materialize", str(BENCH_OTA), "-b", "dummy", "-o", str(out_flow_4), "--layout-compiler", "flow"])
    assert rc4 == 2 and not out_flow_4.exists()
    assert "flow not installed" in capsys.readouterr().err
