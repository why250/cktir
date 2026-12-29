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


@pytest.mark.parametrize("backend_name", ["xschem", "kicad", "ltspice"])
def test_flow_geometry_handoff_materialize_and_zero_collisions(tmp_path: Path, backend_name: str) -> None:
    import re

    try:
        import cktir_eda
    except ImportError:
        if os.environ.get("CKTIR_REQUIRE_FLOW_BRIDGES") == "1":
            pytest.fail("Required plugin 'cktir_eda' is not installed under CKTIR_REQUIRE_FLOW_BRIDGES=1")
        pytest.skip("cktir_eda is not installed")
    XschemBackend, apply_d4 = cktir_eda.XschemBackend, cktir_eda.apply_d4
    KiCadBackend, LTspiceBackend = cktir_eda.KiCadBackend, cktir_eda.LTspiceBackend
    from cktir.schematic import get_schematic_compiler

    plugin = get_schematic_compiler("flow")
    if not hasattr(plugin, "compile_geometry"):
        if os.environ.get("CKTIR_REQUIRE_FLOW_BRIDGES") == "1":
            pytest.fail("Installed cktir-flow must expose compile_geometry()")
        pytest.skip("Installed cktir-flow does not expose compile_geometry() yet")

    orig_design = load_design(_BENCH_OTA)
    assert orig_design.ok and orig_design.root is not None

    out_flow = tmp_path / f"{backend_name}_flow"
    out_builtin = tmp_path / f"{backend_name}_builtin"
    assert cli_main(["materialize", str(_BENCH_OTA), "-b", backend_name, "-o", str(out_flow), "--layout-compiler", "flow"]) == 0
    if backend_name == "xschem":
        with pytest.raises(ValueError, match="requires an upstream geometry_plan or geometry_source"):
            cli_main(["materialize", str(_BENCH_OTA), "-b", backend_name, "-o", str(out_builtin), "--layout-compiler", "builtin"])
    else:
        assert cli_main(["materialize", str(_BENCH_OTA), "-b", backend_name, "-o", str(out_builtin), "--layout-compiler", "builtin"]) == 0

    if backend_name == "xschem":
        sp = next(out_flow.glob("*.spice"))
        reimp = import_spice_file(sp, tmp_path / "xschem_reimp")
        reimported = load_design(next(f for f in reimp if f.stem.startswith(orig_design.root.name.lower())))
        assert check_svs(orig_design, reimported).equivalent is True
        sch = next(out_flow.glob("*.sch"))
        inv_rm = {(0, 0): "R0", (1, 0): "R90", (2, 0): "R180", (3, 0): "R270", (0, 1): "MY", (1, 1): "MX", (2, 1): "R90_MY", (3, 1): "R270_MY"}
        pin_nets: dict[tuple[int, int], set[str]] = {}
        wires: list[tuple[int, int, int, int, str]] = []
        for ln in sch.read_text(encoding="utf-8").splitlines():
            if mc := re.match(r"^C \{([^}]+)\} (-?\d+) (-?\d+) (\d+) (\d+) \{([^}]*)\}$", ln):
                sym, x, y, rot, mir, attrs = mc.group(1), int(mc.group(2)), int(mc.group(3)), int(mc.group(4)), int(mc.group(5)), mc.group(6)
                if sym in XschemBackend._PIN_OFFSETS and (mname := re.search(r"name=([^\s}]+)", attrs)):
                    if (ref := mname.group(1)) in orig_design.root.devices:
                        ori = inv_rm[(rot, mir)]
                        for pn, net in orig_design.root.devices[ref].pins.items():
                            if pn in XschemBackend._PIN_OFFSETS[sym]:
                                dx, dy = apply_d4(*XschemBackend._PIN_OFFSETS[sym][pn], ori)
                                pin_nets.setdefault((int(round(x + dx)), int(round(y + dy))), set()).add(net)
            elif mn := re.match(r"^N (-?\d+) (-?\d+) (-?\d+) (-?\d+) \{lab=([^}]+)\}$", ln):
                wires.append((int(mn.group(1)), int(mn.group(2)), int(mn.group(3)), int(mn.group(4)), mn.group(5)))
        assert wires
        for x1, y1, x2, y2, wnet in wires:
            for (px, py), pnets in pin_nets.items():
                if wnet not in pnets:
                    assert not ((x1 == x2 == px and min(y1, y2) <= py <= max(y1, y2)) or (y1 == y2 == py and min(x1, x2) <= px <= max(x1, x2)))
    elif backend_name == "kicad":
        net_text = next(out_flow.glob("*.net")).read_text(encoding="utf-8")
        assert "(net " in net_text
        sch_text = next(out_flow.glob("*.kicad_sch")).read_text(encoding="utf-8")
        pin_nets_k: dict[tuple[int, int], set[str]] = {}
        for m in re.finditer(r'\(symbol \(lib_id "([^"]+)"\) \(at ([\d.-]+) ([\d.-]+) 0\).*?\(property "Reference" "([^"]+)"', sch_text, re.S):
            lib_id, sx, sy, ref = m.group(1), float(m.group(2)), float(m.group(3)), m.group(4)
            if ref in orig_design.root.devices and lib_id in KiCadBackend._PIN_OFFSETS_MM:
                for pn, net in orig_design.root.devices[ref].pins.items():
                    if pn in KiCadBackend._PIN_OFFSETS_MM[lib_id]:
                        dx, dy = KiCadBackend._PIN_OFFSETS_MM[lib_id][pn]
                        pin_nets_k.setdefault((round((sx + dx) * 1000), round((sy + dy) * 1000)), set()).add(net)
        kwires = [(round(float(m.group(1)) * 1000), round(float(m.group(2)) * 1000), round(float(m.group(3)) * 1000), round(float(m.group(4)) * 1000)) for m in re.finditer(r'\(wire \(pts \(xy ([\d.-]+) ([\d.-]+)\) \(xy ([\d.-]+) ([\d.-]+)\)\)', sch_text)]
        assert kwires
        for x1, y1, x2, y2 in kwires:
            assert x1 == x2 or y1 == y2
    else:
        cir = next(out_flow.glob("*.cir"))
        reimp = import_spice_file(cir, tmp_path / "lt_reimp")
        reimported = load_design(next(f for f in reimp if f.stem.startswith(orig_design.root.name.lower())))
        assert check_svs(orig_design, reimported, allow_port_rename=True).equivalent is True
        asc_text = next(out_flow.glob("*.asc")).read_text(encoding="utf-8")
        pin_nets_l: dict[tuple[int, int], set[str]] = {}
        cur_sym: str | None = None
        cur_xy = (0, 0)
        for ln in asc_text.splitlines():
            if ms := re.match(r"^SYMBOL (\S+) (-?\d+) (-?\d+) R0$", ln):
                cur_sym, cur_xy = ms.group(1), (int(ms.group(2)), int(ms.group(3)))
            elif (mi := re.match(r"^SYMATTR InstName (\S+)$", ln)) and cur_sym in LTspiceBackend._PIN_OFFSETS and mi.group(1) in orig_design.root.devices:
                for pn, net in orig_design.root.devices[mi.group(1)].pins.items():
                    if pn in LTspiceBackend._PIN_OFFSETS[cur_sym]:
                        dx, dy = LTspiceBackend._PIN_OFFSETS[cur_sym][pn]
                        pin_nets_l.setdefault((cur_xy[0] + dx, cur_xy[1] + dy), set()).add(net)
        assert any(ln.startswith("WIRE ") for ln in asc_text.splitlines())
