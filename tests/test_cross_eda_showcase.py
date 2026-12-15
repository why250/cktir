"""Tests for the v5.4.0 Cross-EDA Migration & SKY130 SerDes Xschem Showcases (S1-S2)."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SHOWCASE_DIR = REPO_ROOT / "examples" / "cross_eda_migration_showcase"


def _load_script(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_committed_bode_parity_svg_is_valid_and_compact() -> None:
    svg_path = SHOWCASE_DIR / "assets" / "migration_bode_parity.svg"
    assert svg_path.is_file(), "Committed migration_bode_parity.svg is missing"
    size = svg_path.stat().st_size
    assert 1_000 < size < 100_000, f"Unexpected SVG size: {size} bytes"
    text = svg_path.read_text(encoding="utf-8")
    assert text.lstrip().startswith("<svg ")
    assert "Cross-EDA Migration Waveform Parity" in text
    assert "DC OP Parity" in text


def test_run_showcase_executes_cleanly(tmp_path: Path) -> None:
    mod = _load_script("cktir_run_showcase", SHOWCASE_DIR / "run_showcase.py")
    svg_out = tmp_path / "bode.svg"
    report = mod.run_showcase(svg_out=svg_out, work_dir=tmp_path / "work")

    if importlib.util.find_spec("cktir_eda") is None:
        assert report["status"] == "skipped_missing_eda_plugins"
        assert "cktir[eda]" in report["hint"]
        return

    assert report["status"] == "passed"
    assert report["extensions_preserved_in_source"] is True
    assert [h["tool"] for h in report["hops"]] == ["xschem", "kicad", "ltspice", "spice"]
    assert all(h["svs_equivalent"] for h in report["hops"])
    if report["simulation"]["ran"]:
        assert report["simulation"]["parity_passed"] is True
        assert report["simulation"]["max_dc_rel_pct"] < 1.0
        assert report["simulation"]["max_ac_gain_delta_db"] < 0.1
        assert svg_out.is_file()


def test_materialize_serdes_xschem_offline_fixture(tmp_path: Path) -> None:
    mod = _load_script("cktir_serdes_xschem", SHOWCASE_DIR / "materialize_serdes_xschem.py")
    out_dir = tmp_path / "serdes_out"
    manifest = mod.materialize_serdes_xschem(out_dir)

    if importlib.util.find_spec("cktir_eda") is None:
        assert manifest["status"] == "skipped_missing_eda_plugins"
        return

    assert manifest["status"] == "passed"
    assert manifest["mode"] == "offline_fixture"
    assert manifest["task_count"] == 1
    task = manifest["tasks"][0]
    assert task["module"] == "SERDES_TCOIL_CTLE_TOP"
    assert task["has_xschemrc"] is True
    assert "CTLE_STAGE.sym" in task["subcircuit_syms"]
    assert {"cktir_mutual.sym", "cktir_vswitch.sym"}.issubset(set(task["primitive_stubs"]))
    assert task["svs_equivalent"] is True

    manifest_file = out_dir / "serdes_xschem_manifest.json"
    assert manifest_file.is_file()
    loaded = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert loaded["status"] == "passed"


@pytest.mark.parametrize("script_name", ["run_showcase.py", "materialize_serdes_xschem.py"])
def test_showcase_scripts_have_help_entrypoint(script_name: str) -> None:
    script = SHOWCASE_DIR / script_name
    assert script.is_file()
    assert "def main(" in script.read_text(encoding="utf-8")
