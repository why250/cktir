"""Tests for v4.1 SKY130 5G SerDes SPICE primitives (K/S/B), lib_paths, and pure-Python metrics."""
from __future__ import annotations

import json
import math
from pathlib import Path

from cktir.backend import emit_netlist
from cktir.external_fetch import run_external_rf_tasks
from cktir.import_spice import import_spice_file, import_spice_with_ledger
from cktir.measure import (
    extract_rising_edges,
    measure_nrz_eye,
    measure_pll_lock,
    measure_tone_nonuniform,
    prbs7,
)
from cktir.parser import load_design
from cktir.svs import check_svs


def _roundtrip(tmp_path: Path, spice: str, top: str) -> tuple[bool, bool, bool]:
    _mods, ledger = import_spice_with_ledger(spice, top_name=top.upper(), pdk_profile="sky130")
    sp_in = tmp_path / "in.spice"
    sp_in.write_text(spice, encoding="utf-8")
    d_in = tmp_path / "in_dir"
    import_spice_file(sp_in, d_in, pdk_profile="sky130")
    design = load_design(d_in / f"{top.lower()}.ckt.json")
    emitted = emit_netlist(design, backend="spice")
    sp_out = tmp_path / "out.spice"
    sp_out.write_text(emitted, encoding="utf-8")
    d_out = tmp_path / "out_dir"
    import_spice_file(sp_out, d_out, pdk_profile="sky130")
    design2 = load_design(d_out / f"{top.lower()}.ckt.json")
    svs = check_svs(design, design2)
    return bool(ledger.coverage_report()["complete"]), bool(design.ok), bool(svs.equivalent)


def test_mutual_inductor_k_roundtrip_and_svs(tmp_path: Path) -> None:
    spice = """
.subckt tcoil_demo in br out kmut=0.5655
La in br 0.28n
Lb br out 0.28n
K_ab La Lb {kmut}
Cb in out 15f
.ends tcoil_demo
"""
    complete, ok, svs_eq = _roundtrip(tmp_path, spice, "tcoil_demo")
    assert complete and ok and svs_eq


def test_vswitch_and_bsrc_roundtrip_and_svs(tmp_path: Path) -> None:
    spice = """
.subckt esd_trim_demo pad vdd vss ctrl trim=5
Ssw pad vss ctrl vss sw_hbm
Bg4 g4 vss V=(floor(trim/16)-2*floor(trim/32))*v(vdd)
Bi0 pad vss I=v(g4)*1e-3
Rload g4 vss 10k
.ends esd_trim_demo
"""
    complete, ok, svs_eq = _roundtrip(tmp_path, spice, "esd_trim_demo")
    assert complete and ok and svs_eq


def test_external_rf_lib_paths_and_manifest_integrity(tmp_path: Path) -> None:
    manifest = json.loads(Path("benchmarks/external_rf/sources.json").read_text(encoding="utf-8"))
    by_id = {s["id"]: s for s in manifest["sources"]}
    assert "sg13g2_2p4ghz_lc_vco_fpll" in by_id
    assert "sky130_serdes_5g" in by_id
    assert len(by_id["sky130_serdes_5g"]["tasks"]) == 12
    assert sum(1 for t in by_id["sky130_serdes_5g"]["tasks"] if t.get("pex_path")) == 10

    # Mock multi-file lib_paths external source
    ext_repo = tmp_path / "mock_repo"
    (ext_repo / "lib").mkdir(parents=True)
    (ext_repo / "blk").mkdir(parents=True)
    (ext_repo / "lib" / "prims.spice").write_text(
        ".subckt my_nfet d g s b w=1 l=0.18\nM1 d g s b sky130_fd_pr__nfet_01v8 w={w} l={l}\n.ends\n",
        encoding="utf-8",
    )
    (ext_repo / "blk" / "stage.spice").write_text(
        ".subckt my_stage in out vdd vss\nXn out in vss vss my_nfet w=2 l=0.18\nR1 vdd out 1k\n.ends\n",
        encoding="utf-8",
    )
    (ext_repo / "blk" / "stage_pex.spice").write_text(
        ".subckt my_stage_pdk in out vdd vss\nM1 out in vss vss sky130_fd_pr__nfet_01v8 w=2 l=0.18\n"
        "R1 vdd out 1k\nCpar out vss 10f\n.ends\n",
        encoding="utf-8",
    )
    bench_root = tmp_path / "bench"
    (bench_root / "external_rf").mkdir(parents=True)
    (bench_root / "external_rf" / "sources.json").write_text(
        json.dumps(
            {
                "$schema": "cktir/external_sources/v1",
                "sources": [
                    {
                        "id": "mock_serdes",
                        "repo": "https://github.com/why250/serdes_sky130",
                        "commit": "6b55602d6bdc8d7dd6eb177af5ca24cd5ce87e57",
                        "pdk": "sky130",
                        "lib_paths": ["lib/prims.spice"],
                        "tasks": [
                            {
                                "id": "mock_stage",
                                "spice_path": "blk/stage.spice",
                                "top_module": "my_stage",
                                "pex_path": "blk/stage_pex.spice",
                                "pex_subckt": "my_stage_pdk",
                                "skip_schematic": True,
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rows = run_external_rf_tasks(
        bench_root, solver="grid", external_dir=ext_repo, skip_render=True, source_ids=["mock_serdes"],
    )
    assert len(rows) == 1
    assert rows[0]["passed"] is True
    assert rows[0]["svs_clean"] is True
    assert rows[0]["pex_bound"] is True


def test_measure_nrz_eye_clean_and_inverted() -> None:
    ui = 200e-12
    bits = prbs7(64)
    latency = 65e-12
    dt = ui / 16.0
    n_pts = int((len(bits) + 2) * ui / dt)
    t = [i * dt for i in range(n_pts)]
    y: list[float] = []
    ramp = 0.1 * ui
    for ti in t:
        u = (ti - latency) / ui
        idx = int(math.floor(u))
        frac = u - idx
        cur_v = 0.5 if bits[max(0, min(len(bits) - 1, idx))] else -0.5
        prev_v = 0.5 if bits[max(0, min(len(bits) - 1, idx - 1))] else -0.5
        if frac < ramp / ui:
            y.append(prev_v + (cur_v - prev_v) * (frac / (ramp / ui)))
        else:
            y.append(cur_v)

    clean = measure_nrz_eye(t, y, bits, ui=ui, t0=0.0, first_bit=8, n_bits=40, phases=32)
    assert clean.passed_mask is True
    assert clean.eye_height >= 0.45
    assert clean.eye_width_ui >= 0.70

    inverted = measure_nrz_eye(t, [-v for v in y], bits, ui=ui, t0=0.0, first_bit=8, n_bits=40, phases=32, max_latency=0.0)
    assert inverted.eye_height < 0.0
    assert inverted.passed_mask is False


def test_measure_pll_lock_and_rising_edges() -> None:
    period = 4e-9  # 250 MHz reference
    ref = [i * period for i in range(1, 140)]
    fb_locked = [r + 5e-12 * math.sin(i * 0.2) for i, r in enumerate(ref)]
    res_ok = measure_pll_lock(ref, fb_locked, period=period, window_cycles=32, stride_cycles=8, hold_s=320e-9)
    assert res_ok.locked is True
    assert res_ok.status == "locked"
    assert res_ok.hold_s >= 320e-9
    assert res_ok.max_freq_err_ppm < 10.0

    # Slipping feedback clock (+0.5% frequency error -> 5000 ppm > 100 ppm)
    fb_slip = [i * period * 1.005 for i in range(1, 140)]
    res_bad = measure_pll_lock(ref, fb_slip, period=period, window_cycles=32, stride_cycles=8, hold_s=320e-9)
    assert res_bad.locked is False
    assert res_bad.status == "not_locked"

    # Rising-edge extractor check
    tw = [i * 0.1e-9 for i in range(100)]
    yw = [0.9 + 0.9 * math.sin(2.0 * math.pi * 250e6 * ti) for ti in tw]
    edges = extract_rising_edges(tw, yw, threshold=0.9)
    assert len(edges) >= 2
    assert abs((edges[1] - edges[0]) - 4e-9) < 0.05e-9


def test_measure_tone_nonuniform_grid() -> None:
    f0 = 5e9
    t: list[float] = []
    cur = 0.0
    for i in range(400):
        t.append(cur)
        cur += 4e-12 if (i % 7) else 15e-12  # adaptive non-uniform steps
    y = [0.6 + 0.35 * math.cos(2.0 * math.pi * f0 * (ti - 0.2e-9) - 0.4) for ti in t]
    res = measure_tone_nonuniform(t, y, freq_hz=f0, start=0.2e-9, stop=1.8e-9)
    assert abs(res.amplitude - 0.35) < 0.005
    assert abs(res.dc_offset - 0.6) < 0.005
    assert res.residual_rms < 1e-3
