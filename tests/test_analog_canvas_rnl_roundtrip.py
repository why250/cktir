"""PR-AC1 regression tests: geometry-aware RNLBackend & Analog Canvas SPICE+RNL roundtrip SVS gate."""
from __future__ import annotations

from pathlib import Path

import pytest

from cktir import RNLBackend, check_svs, import_spice_file, load_design

REPO_ROOT = Path(__file__).resolve().parents[1]
BENCHMARKS_DIR = REPO_ROOT / "benchmarks"


@pytest.mark.unit
@pytest.mark.parametrize(
    "rel_path",
    [
        "analog_ip/01_five_t_ota.ckt.json",
        "analog_ip/04_folded_cascode_ota.ckt.json",
        "analog_ip/08_bandgap_ref.ckt.json",
        "sar_adc/strongarm_comp.ckt.json",
        "sar_adc/sar_adc_top.ckt.json",
    ],
)
def test_rnl_export_and_spice_import_svs_roundtrip(rel_path: str, tmp_path: Path) -> None:
    design = load_design(BENCHMARKS_DIR / rel_path)
    assert design.ok, design.diagnostics

    rnl_text = RNLBackend().emit_netlist(design)
    assert '*# @VERSION("0.4")' in rnl_text
    assert f'*# @CELL("{design.root.name}")' in rnl_text
    for iname in design.root.instances:
        assert f'*# @PLACE("{iname}"' in rnl_text

    # Simulate Analog Canvas adding extra RNL wire/label comments on re-export
    annotated = rnl_text + '*# @WIRE(x1=0, y1=0, x2=120, y2=0)\n*# @LABEL("OUT", x=120, y=0)\n'
    sp_path = tmp_path / f"{design.root.name}.rnl.sp"
    sp_path.write_text(annotated, encoding="utf-8")

    out_dir = tmp_path / "reimported"
    written = import_spice_file(sp_path, out_dir)
    root_json = next(p for p in written if p.stem.upper() == f"{design.root.name}.CKT".upper())
    reimported = load_design(root_json)
    assert reimported.ok, reimported.diagnostics

    svs = check_svs(design, reimported)
    assert svs.equivalent is True, svs.to_dict()


@pytest.mark.unit
def test_rnl_backend_external_geometry_injection_and_drift_detection(tmp_path: Path) -> None:
    design = load_design(BENCHMARKS_DIR / "analog_ip/01_five_t_ota.ckt.json")
    assert design.ok
    mod = design.root.name

    custom_placements = {mod: {"M1": (200.0, 340.0, "R0"), "M2": (360.0, 340.0, "MY")}}
    custom_wires = {mod: [(200.0, 340.0, 360.0, 340.0)]}
    rnl_text = RNLBackend().emit_netlist(
        design,
        placements=custom_placements,
        wires=custom_wires,
        generator="cktir-flow",
    )
    assert '*# @GENERATOR("cktir-flow")' in rnl_text
    assert '*# @PLACE("M1", x=200, y=340, orient="R0"' in rnl_text
    assert '*# @PLACE("M2", x=360, y=340, orient="MY"' in rnl_text
    assert "*# @WIRE(x1=200, y1=340, x2=360, y2=340)" in rnl_text

    # Intentional topology drift (drop a device line) must be caught by 1-WL SVS
    tampered_lines = [ln for ln in rnl_text.splitlines() if not ln.lstrip().startswith("M1 ")]
    bad_sp = tmp_path / "tampered.rnl.sp"
    bad_sp.write_text("\n".join(tampered_lines) + "\n", encoding="utf-8")
    written = import_spice_file(bad_sp, tmp_path / "bad_out")
    reimported_bad = load_design(written[0])
    svs_bad = check_svs(design, reimported_bad)
    assert svs_bad.equivalent is False
