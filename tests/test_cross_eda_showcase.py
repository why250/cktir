"""Tests for the Cross-EDA Migration & SKY130 SerDes 5G Showcases (S1-S2, M2, L1)."""
from __future__ import annotations

import importlib.util
import json
import sys
import zipfile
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


@pytest.mark.parametrize(
    ("svg_name", "expected_marker"),
    [
        ("migration_bode_parity.svg", "FIVE_T_OTA"),
        ("serdes_migration_bode_parity.svg", "SERDES_TCOIL_CTLE_TOP"),
    ],
)
def test_committed_bode_parity_svgs_are_valid_and_compact(svg_name: str, expected_marker: str) -> None:
    svg_path = SHOWCASE_DIR / "assets" / svg_name
    assert svg_path.is_file(), f"Committed {svg_name} is missing"
    size = svg_path.stat().st_size
    assert 1_000 < size < 100_000, f"Unexpected SVG size: {size} bytes"
    text = svg_path.read_text(encoding="utf-8")
    assert text.lstrip().startswith("<svg ")
    assert "Cross-EDA Migration Waveform Parity" in text
    assert expected_marker in text
    assert "DC OP Parity" in text


@pytest.mark.parametrize("design_kind", ["serdes", "ota"])
def test_run_showcase_executes_cleanly(tmp_path: Path, design_kind: str) -> None:
    mod = _load_script("cktir_run_showcase", SHOWCASE_DIR / "run_showcase.py")
    svg_out = tmp_path / f"bode_{design_kind}.svg"
    report = mod.run_showcase(design=design_kind, svg_out=svg_out, work_dir=tmp_path / f"work_{design_kind}")

    if importlib.util.find_spec("cktir_eda") is None:
        assert report["status"] == "skipped_missing_eda_plugins"
        assert "cktir[eda]" in report["hint"]
        return

    assert report["status"] == "passed"
    assert report["design"] == design_kind
    assert report["extensions_preserved_in_source"] is True
    assert [h["tool"] for h in report["hops"]] == ["xschem", "kicad", "ltspice", "spice"]
    assert all(h["svs_equivalent"] for h in report["hops"])
    if report["simulation"]["ran"]:
        assert report["simulation"]["parity_passed"] is True
        assert report["simulation"]["max_dc_rel_pct"] < 1.0
        assert report["simulation"]["max_ac_gain_delta_db"] < 0.1
        assert svg_out.is_file()


def test_serdes_ac_testbench_fixture_is_valid() -> None:
    from cktir import load_design

    tb_path = SHOWCASE_DIR / "fixtures" / "tb_serdes_tcoil_ctle_ac.ckt.json"
    assert tb_path.is_file()
    tb = load_design(tb_path)
    assert tb.ok, [d.message for d in tb.diagnostics]
    assert tb.root.name == "TB_SERDES_TCOIL_CTLE_AC"


def test_materialize_serdes_xschem_offline_fixture(tmp_path: Path) -> None:
    mod = _load_script("cktir_serdes_xschem", SHOWCASE_DIR / "materialize_serdes_xschem.py")
    out_dir = tmp_path / "serdes_out"
    zip_a = tmp_path / "bundle_a.zip"
    md_out = tmp_path / "scoreboard.md"
    manifest = mod.materialize_serdes_xschem(out_dir, zip_out=zip_a, markdown_table_out=md_out)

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
    assert task["device_count"] == 14
    assert task["sch_count"] >= 2
    assert task["sym_count"] >= 3

    manifest_file = out_dir / "serdes_xschem_manifest.json"
    assert manifest_file.is_file()
    loaded = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert loaded["status"] == "passed"

    assert zip_a.is_file()
    with zipfile.ZipFile(zip_a) as zf:
        names = set(zf.namelist())
        assert "xschemrc" in names
        assert "SERDES_TCOIL_CTLE_TOP.sch" in names
        assert "CTLE_STAGE.sym" in names
        assert "serdes_xschem_manifest.json" in names
        zipped_manifest = json.loads(zf.read("serdes_xschem_manifest.json").decode("utf-8"))
        assert zipped_manifest["status"] == "passed"

    # Re-running into a different directory must produce a byte-identical deterministic zip.
    zip_b = tmp_path / "bundle_b.zip"
    manifest_b = mod.materialize_serdes_xschem(tmp_path / "serdes_out_2", zip_out=zip_b)
    assert manifest["zip_sha256"] == manifest_b["zip_sha256"]

    assert md_out.is_file()
    md_text = md_out.read_text(encoding="utf-8")
    assert "SERDES_TCOIL_CTLE_TOP" in md_text
    assert "**Total (1/1 PASS)**" in md_text


@pytest.mark.parametrize("script_name", ["run_showcase.py", "materialize_serdes_xschem.py"])
def test_showcase_scripts_have_help_entrypoint(script_name: str) -> None:
    script = SHOWCASE_DIR / script_name
    assert script.is_file()
    assert "def main(" in script.read_text(encoding="utf-8")


def test_run_showcase_serdes_repo_spice_and_cktjson_batch(tmp_path: Path) -> None:
    if importlib.util.find_spec("cktir_eda") is None:
        return
    mod = _load_script("cktir_run_showcase", SHOWCASE_DIR / "run_showcase.py")
    repo = tmp_path / "cktjson_repo"
    repo.mkdir()
    (repo / "demo.ckt.json").write_text(
        (REPO_ROOT / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    rep = mod.run_showcase(serdes_repo=repo, work_dir=tmp_path / "work")
    assert rep["mode"] == "serdes_repo_batch"
    assert rep["task_count"] == 1
    assert rep["passed_count"] == 1
    assert rep["status"] == "passed"


def test_run_hop_chain_passes_geometry_plan_to_xschem(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from cktir import load_design

    mod = _load_script("cktir_run_showcase", SHOWCASE_DIR / "run_showcase.py")
    seed = load_design(REPO_ROOT / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json")
    sentinel_plan = {seed.root.name: object()}
    seen_kwargs: dict[str, object] = {}

    class _FakeXschemBackend:
        def materialize(self, design, out_dir: Path, **kwargs):
            seen_kwargs.update(kwargs)
            out_dir.mkdir(parents=True, exist_ok=True)
            sch = out_dir / f"{design.root.name}.sch"
            sch.write_text("v {xschem version=3.4.5 file_version=1.2}\n", encoding="utf-8")
            return [sch]

    class _FakeXschemFrontend:
        extensions = (".sch",)

        def can_import(self, path: Path) -> bool:
            return path.suffix == ".sch"

        def import_project(self, path: Path, out_dir: Path):
            out_dir.mkdir(parents=True, exist_ok=True)
            out_json = out_dir / f"{seed.root.name}.ckt.json"
            out_json.write_text(
                (REPO_ROOT / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            return [out_json]

    monkeypatch.setattr(mod, "_compile_geometry_plan", lambda _design: sentinel_plan)
    monkeypatch.setattr(mod, "get_backend", lambda _tool: _FakeXschemBackend())
    monkeypatch.setattr(mod, "get_frontend", lambda _tool: _FakeXschemFrontend())

    _nxt, hops = mod._run_hop_chain(seed, ["xschem"], tmp_path)
    assert seen_kwargs.get("geometry_plan") is sentinel_plan
    assert [h["tool"] for h in hops] == ["xschem", "spice"] and all(h["svs_equivalent"] for h in hops)
