"""Cross-repo integration tests for cktir <-> cktir-flow (flow-rnl & flow-canvas) bridges.

Automatically skipped in standalone cktir environments where cktir-flow is not installed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("cktir_flow")

from cktir import check_svs, import_spice_file, load_design  # noqa: E402
from cktir.backend import discover_backends  # noqa: E402
from cktir.cli import main as cli_main  # noqa: E402

_BENCH_OTA = Path(__file__).resolve().parent.parent / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json"
_BENCH_CDAC = Path(__file__).resolve().parent.parent / "benchmarks" / "sar_adc" / "cdac_array_8b.ckt.json"


def _require_backend(name: str) -> None:
    backends = discover_backends()
    if name not in backends:
        if os.environ.get("CKTIR_REQUIRE_FLOW_BRIDGES") == "1":
            pytest.fail(f"Required backend '{name}' is not registered (available: {backends})")
        pytest.skip(f"Backend '{name}' not registered in installed cktir-flow")


def test_flow_rnl_materialize_roundtrips_svs(tmp_path: Path) -> None:
    _require_backend("flow-rnl")
    assert _BENCH_OTA.exists()
    out_dir = tmp_path / "rnl_out"
    rc = cli_main(["materialize", str(_BENCH_OTA), "-b", "flow-rnl", "-o", str(out_dir)])
    assert rc == 0

    rnl_files = sorted(out_dir.glob("*.sp"))
    assert rnl_files, f"No .sp netlist file emitted in {list(out_dir.iterdir())}"

    reimport_dir = tmp_path / "reimport"
    written = import_spice_file(rnl_files[0], reimport_dir)
    assert written, "import_spice_file produced no .ckt.json files"

    orig_design = load_design(_BENCH_OTA)
    assert orig_design.ok and orig_design.root is not None
    expected = reimport_dir / f"{orig_design.root.name.lower()}.ckt.json"
    assert expected.is_file(), f"Expected root file {expected} in {written}"
    reimported = load_design(expected)
    assert reimported.ok and reimported.root is not None
    svs = check_svs(orig_design, reimported)
    assert svs.equivalent, f"SVS mismatch after flow-rnl roundtrip: {svs}"


def test_flow_canvas_materialize_valid_json_and_deterministic(tmp_path: Path) -> None:
    _require_backend("flow-canvas")
    assert _BENCH_CDAC.exists()
    out1 = tmp_path / "canvas_1"
    out2 = tmp_path / "canvas_2"

    assert cli_main(["materialize", str(_BENCH_CDAC), "-b", "flow-canvas", "-o", str(out1)]) == 0
    assert cli_main(["materialize", str(_BENCH_CDAC), "-b", "flow-canvas", "-o", str(out2)]) == 0

    json_files_1 = sorted(out1.glob("*.canvas.json"))
    json_files_2 = sorted(out2.glob("*.canvas.json"))
    assert json_files_1 and len(json_files_1) == len(json_files_2)

    raw1 = json_files_1[0].read_bytes()
    raw2 = json_files_2[0].read_bytes()
    assert raw1 == raw2, "flow-canvas output must be byte-identical across repeated runs"

    payload = json.loads(raw1.decode("utf-8"))
    orig_mod = load_design(_BENCH_CDAC).root
    assert orig_mod is not None
    assert payload.get("root") == orig_mod.name
    cell = payload["cells"][orig_mod.name]
    components = cell.get("components") or []
    expected_refs = set(orig_mod.devices) | set(orig_mod.instances)
    comp_by_ref = {c["ref"]: c for c in components if isinstance(c, dict) and "ref" in c}
    assert expected_refs.issubset(comp_by_ref.keys()), (
        f"Missing components in flow-canvas cell: {expected_refs - set(comp_by_ref)}"
    )
    for ref, dev in orig_mod.devices.items():
        pins = comp_by_ref[ref].get("pins") or {}
        for pname, net in dev.pins.items():
            if pname in pins:
                cnet = pins[pname]["net"] if isinstance(pins[pname], dict) else pins[pname]
                assert cnet == net, f"{ref}.{pname}: canvas pin '{cnet}' != IR '{net}'"
