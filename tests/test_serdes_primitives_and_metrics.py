"""Tests for v4.1 SKY130 5G SerDes SPICE primitives (K/S/B), lib_paths, and pure-Python metrics."""
from __future__ import annotations

import json
import math
from pathlib import Path

from benchmarks.external_fetch import run_external_rf_tasks
from cktir.backend import emit_netlist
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


def _write_ascii_raw(path: Path, plots: list[tuple[str, list[tuple[str, str]], list[list[float]]]]) -> None:
    lines: list[str] = []
    for title, vars_spec, rows in plots:
        lines.extend([
            f"Title: {title}", "Date: test", f"Plotname: {title}", "Flags: real",
            f"No. Variables: {len(vars_spec)}", f"No. Points: {len(rows)}", "Variables:",
        ])
        for idx, (vname, vtype) in enumerate(vars_spec):
            lines.append(f"\t{idx}\t{vname}\t{vtype}")
        lines.append("Values:")
        for r_idx, row in enumerate(rows):
            lines.append(f" {r_idx}\t{row[0]:.15e}")
            for v in row[1:]:
                lines.append(f"\t{v:.15e}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_e2_measure_serdes_cli_subprocesses_and_error_handling(tmp_path: Path) -> None:
    import shutil
    import subprocess
    import sys

    cli_cmd = [shutil.which("cktir")] if shutil.which("cktir") else [sys.executable, "-m", "cktir.cli"]

    # 1. Tone mode (250 MHz, 0.4 V amplitude) with preceding OP plot
    tone_raw = tmp_path / "tone.raw"
    dt_tone = 125e-12
    tone_rows = [[i * dt_tone, 0.4 * math.cos(2.0 * math.pi * 250e6 * i * dt_tone)] for i in range(513)]
    _write_ascii_raw(
        tone_raw,
        [
            ("Operating Point", [("v(out)", "voltage")], [[0.4]]),
            ("Transient Analysis", [("time", "time"), ("v(out)", "voltage")], tone_rows),
        ],
    )
    cp_tone = subprocess.run(
        [*cli_cmd, "measure-serdes", str(tone_raw), "--mode", "tone", "--signal", "v(out)", "--freq-hz", "250000000"],
        capture_output=True, text=True, check=False,
    )
    assert cp_tone.returncode == 0, cp_tone.stderr
    tone_res = json.loads(cp_tone.stdout)
    assert abs(tone_res["amplitude"] - 0.4) < 1e-6

    # Bare node name also works
    cp_bare = subprocess.run(
        [*cli_cmd, "measure-serdes", str(tone_raw), "--mode", "tone", "--signal", "out", "--freq-hz", "250000000"],
        capture_output=True, text=True, check=False,
    )
    assert cp_bare.returncode == 0, cp_bare.stderr
    assert abs(json.loads(cp_bare.stdout)["amplitude"] - 0.4) < 1e-6

    # 2. Eye mode via CLI matching Python API
    ui = 200e-12
    bits = prbs7(48)
    dt_eye = ui / 16.0
    eye_rows = [[i * dt_eye, 0.5 if bits[min(i // 16, len(bits) - 1)] else -0.5] for i in range(len(bits) * 16 + 1)]
    eye_raw = tmp_path / "eye.raw"
    _write_ascii_raw(eye_raw, [("Transient Analysis", [("time", "time"), ("v(dout)", "voltage")], eye_rows)])
    cp_eye = subprocess.run(
        [*cli_cmd, "measure-serdes", str(eye_raw), "--mode", "eye", "--signal", "v(dout)",
         "--ui", str(ui), "--t0", "0", "--prbs-bits", "48", "--first-bit", "0", "--phases", "32"],
        capture_output=True, text=True, check=False,
    )
    assert cp_eye.returncode == 0, cp_eye.stderr
    eye_cli = json.loads(cp_eye.stdout)
    eye_py = measure_nrz_eye([r[0] for r in eye_rows], [r[1] for r in eye_rows], bits, ui=ui, t0=0.0, first_bit=0, phases=32).to_dict()
    assert eye_cli == eye_py and eye_cli["passed_mask"] is True

    # 3. PLL lock mode (locked & unlocked both exit 0 with explicit JSON status)
    period = 4e-9
    dt_pll = 0.25e-9
    n_pll = int(145 * period / dt_pll)
    pll_rows_ok = [
        [i * dt_pll, 0.9 + 0.9 * math.sin(2.0 * math.pi * (i * dt_pll) / period), 0.9 + 0.9 * math.sin(2.0 * math.pi * (i * dt_pll) / period)]
        for i in range(n_pll)
    ]
    pll_raw = tmp_path / "pll_ok.raw"
    _write_ascii_raw(pll_raw, [("Transient Analysis", [("time", "time"), ("v(ref)", "voltage"), ("v(fb)", "voltage")], pll_rows_ok)])
    cp_pll = subprocess.run(
        [*cli_cmd, "measure-serdes", str(pll_raw), "--mode", "pll-lock",
         "--signal", "v(fb)", "--ref-signal", "v(ref)", "--period", str(period), "--hold", "320e-9"],
        capture_output=True, text=True, check=False,
    )
    assert cp_pll.returncode == 0, cp_pll.stderr
    assert json.loads(cp_pll.stdout)["locked"] is True

    pll_rows_bad = [
        [i * dt_pll, 0.9 + 0.9 * math.sin(2.0 * math.pi * (i * dt_pll) / period), 0.9 + 0.9 * math.sin(2.0 * math.pi * (i * dt_pll) / (period * 1.01))]
        for i in range(n_pll)
    ]
    pll_bad = tmp_path / "pll_bad.raw"
    _write_ascii_raw(pll_bad, [("Transient Analysis", [("time", "time"), ("v(ref)", "voltage"), ("v(fb)", "voltage")], pll_rows_bad)])
    cp_pll_bad = subprocess.run(
        [*cli_cmd, "measure-serdes", str(pll_bad), "--mode", "pll-lock",
         "--signal", "v(fb)", "--ref-signal", "v(ref)", "--period", str(period), "--hold", "320e-9"],
        capture_output=True, text=True, check=False,
    )
    assert cp_pll_bad.returncode == 0, cp_pll_bad.stderr
    assert json.loads(cp_pll_bad.stdout)["locked"] is False

    # 4. Error paths: exit 2, clean stderr, no traceback
    bad_time = tmp_path / "bad_time.raw"
    _write_ascii_raw(bad_time, [("Transient Analysis", [("time", "time"), ("v(out)", "voltage")], [[0.0, 0.1], [2e-9, 0.2], [1e-9, 0.3]])])
    multi_tran = tmp_path / "multi_tran.raw"
    _write_ascii_raw(
        multi_tran,
        [
            ("Transient Analysis", [("time", "time"), ("v(out)", "voltage")], tone_rows[:10]),
            ("Transient Analysis 2", [("time", "time"), ("v(out)", "voltage")], tone_rows[:10]),
        ],
    )
    for bad_args in (
        ["measure-serdes", str(tone_raw), "--mode", "tone", "--signal", "v(missing)", "--freq-hz", "250000000"],
        ["measure-serdes", str(pll_raw), "--mode", "pll-lock", "--signal", "v(fb)"],
        ["measure-serdes", str(bad_time), "--mode", "tone", "--signal", "v(out)", "--freq-hz", "250000000"],
        ["measure-serdes", str(multi_tran), "--mode", "tone", "--signal", "v(out)", "--freq-hz", "250000000"],
        ["measure-serdes", str(tone_raw), "--mode", "tone", "--signal", "v(out)", "--freq-hz", "250000000", "--start", "0", "--stop", "1.0"],
    ):
        cp_err = subprocess.run([*cli_cmd, *bad_args], capture_output=True, text=True, check=False)
        assert cp_err.returncode == 2, f"Expected exit 2 for {bad_args}, got {cp_err.returncode}: {cp_err.stderr}"
        assert "Traceback" not in cp_err.stderr
        assert cp_err.stderr.strip()
def test_e3_measure_nrz_eye_exact_bit_count_and_coverage_checks() -> None:
    import pytest

    ui = 200e-12
    bits = prbs7(40)
    t = [i * ui / 16.0 for i in range(641)]
    y_clean = [(bits[min(i // 16, 39)] - 0.5) for i in range(len(t))]
    y_inv_tail = [(bits[min(i // 16, 39)] - 0.5) * (-1.0 if i // 16 >= 32 else 1.0) for i in range(len(t))]

    clean = measure_nrz_eye(t, y_clean, bits, ui=ui, t0=0.0, n_bits=40)
    assert clean.n_bits == 40 and clean.passed_mask is True

    # Inverting the last 8 bits must fail with BOTH default search and max_latency=0, reporting exactly 40 bits
    for opts in ({}, {"max_latency": 0.0}):
        res = measure_nrz_eye(t, y_inv_tail, bits, ui=ui, t0=0.0, n_bits=40, **opts)
        assert res.n_bits == 40
        assert res.passed_mask is False
        assert res.eye_height < 0.0

    # Four-UI capture requested as 8 bits must raise coverage error (not silently pass)
    t_short = [i * ui / 16.0 for i in range(65)]
    y_short = [0.5 if bits[min(i // 16, 7)] else -0.5 for i in range(len(t_short))]
    with pytest.raises(ValueError, match="cover"):
        measure_nrz_eye(t_short, y_short, bits, ui=ui, t0=0.0, n_bits=8)

    # Reject uncovered initial time, non-binary bits, invalid bit ranges, and non-finite samples
    with pytest.raises(ValueError, match="cover"):
        measure_nrz_eye(t, y_clean, bits, ui=ui, t0=-10.0 * ui, n_bits=40, max_latency=0.0)
    with pytest.raises(ValueError, match="binary"):
        measure_nrz_eye(t, y_clean, [2] + bits[1:], ui=ui, t0=0.0, n_bits=40)
    with pytest.raises(ValueError, match="bit range"):
        measure_nrz_eye(t, y_clean, bits, ui=ui, t0=0.0, first_bit=35, n_bits=10)
    with pytest.raises(ValueError, match="Non-finite"):
        measure_nrz_eye(t, [float("nan")] + y_clean[1:], bits, ui=ui, t0=0.0, n_bits=40)


def test_r2_measure_serdes_cli_pll_window_matches_api_and_rejects_bad_bounds(tmp_path: Path) -> None:
    """R2: CLI pll-lock forwards start/stop to measure_pll_lock, prevents false locks, and rejects invalid bounds."""
    import json
    import shutil
    import subprocess
    import sys

    from cktir.measure_serdes import extract_rising_edges, measure_pll_lock

    cmd_base = [shutil.which("cktir")] if shutil.which("cktir") else [sys.executable, "-m", "cktir.cli"]

    def _write_clocks(path: Path, *, ref_cut: int = 5121, fb_cut: int = 5121) -> tuple[list[float], list[float], list[float]]:
        t = [i * 1.25e-10 for i in range(5121)]
        ref = [1.8 if i < ref_cut and i % 32 >= 16 else 0.0 for i in range(5121)]
        fb = [1.8 if i < fb_cut and i % 32 >= 16 else 0.0 for i in range(5121)]
        lines = [
            "Title: clocks", "Plotname: Transient Analysis", "Flags: real",
            "No. Variables: 3", f"No. Points: {len(t)}", "Variables:",
            "\t0\ttime\ttime", "\t1\tv(out)\tvoltage", "\t2\tv(ref)\tvoltage", "Values:",
        ]
        for i in range(len(t)):
            lines.extend([f" {i}\t{t[i]:.15e}", f"\t{fb[i]:.15e}", f"\t{ref[i]:.15e}"])
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return t, ref, fb

    cases = [
        ("healthy", 5121, 5121, None, None, "locked", True, True),
        ("dual_stop_omitted", 3200, 3200, None, None, "missing_reference_tail", False, True),
        ("ref_only_stop", 3200, 5121, None, "640e-9", "missing_reference_tail", False, True),
        ("fb_only_stop", 5121, 3200, None, "640e-9", "missing_feedback_tail", False, True),
        ("short_0_200", 5121, 5121, "0", "200e-9", "insufficient_hold_record", False, False),
        ("short_440_640", 5121, 5121, "440e-9", "640e-9", "insufficient_hold_record", False, False),
    ]
    raw = tmp_path / "clocks.raw"
    for _name, rcut, fcut, st, sp, exp_status, exp_locked, exp_assessed in cases:
        t, ref, fb = _write_clocks(raw, ref_cut=rcut, fb_cut=fcut)
        args = [
            *cmd_base, "measure-serdes", str(raw), "--mode", "pll-lock",
            "--signal", "out", "--ref-signal", "ref", "--threshold", "0.9",
            "--period", "4e-9", "--hold", "320e-9",
        ]
        if st is not None:
            args.extend(["--start", st])
        if sp is not None:
            args.extend(["--stop", sp])
        cp = subprocess.run(args, capture_output=True, text=True, check=False)
        assert cp.returncode == 0, cp.stderr
        cli_res = json.loads(cp.stdout)
        api_res = measure_pll_lock(
            extract_rising_edges(t, ref, 0.9), extract_rising_edges(t, fb, 0.9),
            period=4e-9, start=(t[0] if st is None else float(st)), stop=(t[-1] if sp is None else float(sp)),
            hold_s=320e-9,
        ).to_dict()
        assert cli_res == api_res
        assert cli_res["status"] == exp_status
        assert cli_res["locked"] is exp_locked
        assert cli_res["assessed"] is exp_assessed

    # Invalid bounds: reversed, non-finite, out-of-record -> exit 2
    _write_clocks(raw)
    for bad_args in (
        ["--start", "300e-9", "--stop", "200e-9"],
        ["--start", "nan", "--stop", "200e-9"],
        ["--start", "-1e-9", "--stop", "200e-9"],
        ["--start", "0", "--stop", "700e-9"],
    ):
        cp = subprocess.run(
            [*cmd_base, "measure-serdes", str(raw), "--mode", "pll-lock", "--signal", "out", "--ref-signal", "ref", *bad_args],
            capture_output=True, text=True, check=False,
        )
        assert cp.returncode == 2
        assert "error:" in cp.stderr.lower()
