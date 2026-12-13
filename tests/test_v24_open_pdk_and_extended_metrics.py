"""v2.4 tests: Real Open-PDK bin-limit folding, PDK_ROOT resolution, LUT v2 (cap + Vbs), and extended analog metrics."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from cktir.cli import main as cli_main
from cktir.gmid import GmidLut, characterize_pdk_gmid_lut, load_gmid_lut, save_gmid_lut
from cktir.mcp_server import handle_jsonrpc_request
from cktir.measure import (
    compute_mc_offset_stats,
    evaluate_specs,
    measure_noise,
    measure_psrr_cmrr,
    measure_transient_step,
)
from cktir.model import Device
from cktir.parser import load_design
from cktir.sdk import (
    get_builtin_manifest,
    gf180mcu_manifest,
    resolve_pdk_model_pack,
    sky130_manifest,
)
from cktir.sim import ParamSpread, run_monte_carlo
from cktir.workbench import WorkbenchKernel


def _has_ngspice() -> bool:
    return shutil.which("ngspice") is not None


def test_pdk_bin_limit_nf_m_folding() -> None:
    """Wide MOSFETs exceeding max_bin_w are folded into legal (w_finger, nf, m) preserving total width."""
    sky = sky130_manifest()
    dev = Device(
        ref="M_BIG",
        kind="nmos",
        variant="svt",
        pins={"D": "out", "G": "in", "S": "vss", "B": "vss"},
        params={"w": "240u", "l": "180n"},
    )
    lowered = sky.lower_device(dev)
    assert lowered["bin_folded"] is True
    assert lowered["m"] == 3
    assert lowered["nf"] == 8
    assert lowered["w_finger"] == pytest.approx(10e-6, rel=1e-6)
    assert lowered["m"] * lowered["nf"] * lowered["w_finger"] == pytest.approx(240e-6, rel=1e-6)

    gf = gf180mcu_manifest()
    dev_gf = Device(
        ref="M_GF",
        kind="pmos",
        variant="svt",
        pins={"D": "out", "G": "in", "S": "vdd", "B": "vdd"},
        params={"w": "120u", "l": "280n"},
    )
    low_gf = gf.lower_device(dev_gf)
    assert low_gf["bin_folded"] is True
    assert low_gf["m"] == 3
    assert low_gf["nf"] == 4
    assert low_gf["m"] * low_gf["nf"] * low_gf["w_finger"] == pytest.approx(120e-6, rel=1e-6)


def test_resolve_pdk_model_pack_and_builtin_lookup(tmp_path: Path) -> None:
    """resolve_pdk_model_pack locates real model files under PDK_ROOT and returns None when absent."""
    sky = get_builtin_manifest("sky130")
    assert sky is not None and sky.name == "sky130"
    assert get_builtin_manifest("gf180mcu") is not None
    assert get_builtin_manifest("ihp-sg13g2") is not None
    assert get_builtin_manifest("unknown_pdk") is None

    # Missing directory -> None
    assert resolve_pdk_model_pack(sky, pdk_root=tmp_path / "does_not_exist") is None

    # Standard PDK_ROOT layout: <root>/sky130A/libs.tech/ngspice/sky130.lib.spice
    lib_file = tmp_path / "sky130A" / "libs.tech" / "ngspice" / "sky130.lib.spice"
    lib_file.parent.mkdir(parents=True)
    lib_file.write_text("* mock sky130 lib\n", encoding="utf-8")

    found = resolve_pdk_model_pack(sky, pdk_root=tmp_path, corner="tt")
    assert found == lib_file
    # Also resolves when pdk_root points directly to sky130A/
    assert resolve_pdk_model_pack(sky, pdk_root=tmp_path / "sky130A", corner="ss") == lib_file


def test_gmid_lut_v1_backward_compat() -> None:
    """GmidLut.from_dict loads legacy v0.1 JSON seamlessly with v2 defaults."""
    legacy = {
        "$schema": "cktir/gmid_lut/v0.1",
        "pdk": "sky130",
        "corner": "tt",
        "temp_c": 27.0,
        "vds_v": 0.9,
        "l_grid": [1.8e-7],
        "nmos_tables": {"1.8e-07": [[10.0, 20.0]]},
        "pmos_tables": {"1.8e-07": [[10.0, 8.0]]},
    }
    lut = GmidLut.from_dict(legacy)
    assert lut.schema_version == 1
    assert lut.vbs_v == 0.0
    assert lut.cap_tables == {}


@pytest.mark.sim
@pytest.mark.skipif(not _has_ngspice(), reason="ngspice not installed")
def test_live_gmid_lut_v2_with_vbs_caps_and_pdk_root(tmp_path: Path) -> None:
    """Live ngspice characterization produces schema v2 LUT with Vbs, cap_tables, and pdk_root tracking."""
    # Create a local BSIM4 model file to exercise pdk_root resolution
    local_model = tmp_path / "custom_sky130.spice"
    local_model.write_text(
        ".model nmos_char nmos level=14 version=4.8.1 vth0=0.42 u0=350 tox=4.1e-9\n"
        ".model pmos_char pmos level=14 version=4.8.1 vth0=-0.44 u0=135 tox=4.2e-9\n",
        encoding="utf-8",
    )
    lut, saved = characterize_pdk_gmid_lut(
        pdk="sky130",
        corner="tt",
        temp_c=27.0,
        vbs_v=-0.3,
        l_grid=(180e-9,),
        pdk_root=local_model,
        cache_dir=tmp_path / "luts",
    )
    assert saved is not None and saved.is_file()
    assert lut.schema_version == 2
    assert lut.vbs_v == pytest.approx(-0.3)
    assert lut.pdk_source == "pdk_root"
    assert "1.8e-07" in lut.cap_tables["nmos"]
    assert lut.cap_tables["nmos"]["1.8e-07"]["cgg_per_w"] > 0.0

    # Roundtrip save/load with non-zero Vbs
    save_gmid_lut(lut, cache_dir=tmp_path / "luts2")
    loaded = load_gmid_lut("sky130", corner="tt", temp_c=27.0, vbs_v=-0.3, cache_dir=tmp_path / "luts2")
    assert loaded is not None
    assert loaded.schema_version == 2
    assert loaded.vbs_v == pytest.approx(-0.3)
    assert loaded.pdk_source == "pdk_root"


@pytest.mark.sim
@pytest.mark.skipif(not _has_ngspice(), reason="ngspice not installed")
def test_live_measure_transient_step_noise_and_psrr(tmp_path: Path) -> None:
    """Live ngspice verification of transient step, noise, and PSRR/CMRR extractors + CLI & MCP parity."""
    # 1. Transient RC step (R=1k, C=1n -> tau=1us)
    tran_sp = tmp_path / "rc_step.sp"
    tran_raw = tmp_path / "rc_step.raw"
    tran_sp.write_text(
        "* RC Step\n"
        "Vin in 0 PULSE(0 1 0 1n 1n 20u 40u)\n"
        "R1 in out 1k\n"
        "C1 out 0 1n\n"
        ".tran 20n 10u uic\n"
        ".end\n",
        encoding="utf-8",
    )
    subprocess.run(["ngspice", "-b", "-r", str(tran_raw), str(tran_sp)], check=True, capture_output=True)
    tm = measure_transient_step(tran_raw, out_node="out", settle_tol=0.01)
    assert tm.slew_rate_pos_v_us is not None and 0.30 <= tm.slew_rate_pos_v_us <= 0.45
    assert tm.settling_time_ns is not None and 4200.0 <= tm.settling_time_ns <= 5000.0
    assert tm.overshoot_pct is not None and tm.overshoot_pct <= 1.0
    spec_t = evaluate_specs(
        [{"name": "slew_rate_v_us", "condition": ">= 0.3", "unit": "V/us"}],
        tm.to_spec_measurements(),
    )
    assert spec_t["all_passed"] is True

    # 2. Noise (.noise v(out) Vin on R=10k, C=100p)
    noise_sp = tmp_path / "rc_noise.sp"
    noise_raw = tmp_path / "rc_noise.raw"
    noise_sp.write_text(
        "* RC Noise\n"
        "Vin in 0 DC 0 AC 1\n"
        "R1 in out 10k\n"
        "C1 out 0 100p\n"
        ".noise v(out) Vin dec 10 1k 1Meg\n"
        ".end\n",
        encoding="utf-8",
    )
    subprocess.run(["ngspice", "-b", "-r", str(noise_raw), str(noise_sp)], check=True, capture_output=True)
    nm = measure_noise(noise_raw, spot_freq_hz=10e3)
    assert nm.integrated_onoise_uv_rms is not None and 5.5 <= nm.integrated_onoise_uv_rms <= 6.8
    assert nm.spot_inoise_nv_rthz is not None and 11.5 <= nm.spot_inoise_nv_rthz <= 14.5

    # 3. PSRR (voltage divider ripple attenuation = -20 dB, differential gain = 40 dB -> PSRR = 60 dB)
    psrr_sp = tmp_path / "psrr.sp"
    psrr_raw = tmp_path / "psrr.raw"
    psrr_sp.write_text(
        "* PSRR Divider\n"
        "Vdd vdd 0 DC 1.8 AC 1\n"
        "R1 vdd out 9k\n"
        "R2 out 0 1k\n"
        ".ac dec 10 10 1Meg\n"
        ".end\n",
        encoding="utf-8",
    )
    subprocess.run(["ngspice", "-b", "-r", str(psrr_raw), str(psrr_sp)], check=True, capture_output=True)
    pm = measure_psrr_cmrr(psrr_raw, out_node="out", gain_db=40.0, f_band_hz=1e6, kind="psrr")
    assert pm.dc_rejection_db == pytest.approx(60.0, abs=0.2)
    assert pm.band_rejection_db == pytest.approx(60.0, abs=0.2)

    # 4. CLI & MCP parity checks
    out_json = tmp_path / "noise_metrics.json"
    rc = cli_main(["measure", str(noise_raw), "--kind", "noise", "-o", str(out_json)])
    assert rc == 0 and out_json.is_file()
    cli_payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert cli_payload["kind"] == "noise"

    kern = WorkbenchKernel(state_dir=tmp_path / ".cktir_state")
    mcp_resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 101,
            "method": "tools/call",
            "params": {
                "name": "cktir_measure",
                "arguments": {"raw_file": str(psrr_raw), "kind": "psrr", "out_node": "out", "gain_db": 40.0},
            },
        },
        kernel=kern,
    )
    assert mcp_resp is not None and "result" in mcp_resp
    mcp_data = json.loads(mcp_resp["result"]["content"][0]["text"])
    assert mcp_data["metrics"]["dc_rejection_db"] == pytest.approx(60.0, abs=0.2)


@pytest.mark.sim
@pytest.mark.skipif(not _has_ngspice(), reason="ngspice not installed")
def test_live_monte_carlo_offset_stats(tmp_path: Path) -> None:
    """Monte Carlo run with offset_nodes computes deterministic vos_sigma_mv and vos_3sigma_mv."""
    # Unit test of compute_mc_offset_stats
    unit_stats = compute_mc_offset_stats([-2.0, 0.0, 2.0, -1.0, 1.0])
    assert unit_stats["mean_mv"] == pytest.approx(0.0, abs=1e-6)
    assert unit_stats["vos_3sigma_mv"] > 3.0

    # Live ngspice MC offset test on mismatched differential resistive bridge
    bridge = {
        "$schema": "cktir/v0.2",
        "module": "DIFF_BRIDGE_MC",
        "kind": "testbench",
        "ports": {},
        "params": {"r_left": "10k", "r_right": "10k"},
        "devices": {
            "V_DD": "vsrc.dc (vdd 0) 1.8",
            "R1": "res (vdd outp) r={r_left}",
            "R2": "res (outp 0) r=10k",
            "R3": "res (vdd outn) r={r_right}",
            "R4": "res (outn 0) r=10k",
        },
        "sim": {"analyses": [{"type": "op"}]},
    }
    ckt_path = tmp_path / "diff_bridge.ckt.json"
    ckt_path.write_text(json.dumps(bridge, indent=2), encoding="utf-8")
    design = load_design(ckt_path)
    assert design.ok

    res = run_monte_carlo(
        design,
        [
            ParamSpread("r_left", nominal=10e3, rel_sigma=0.02),
            ParamSpread("r_right", nominal=10e3, rel_sigma=0.02),
        ],
        n_runs=6,
        seed=123,
        offset_nodes=("outp", "outn"),
        work_dir=tmp_path / "mc_work",
    )
    assert res.ok
    assert res.offset_stats is not None
    assert res.offset_stats["n"] == 6.0
    assert res.offset_stats["vos_sigma_mv"] > 0.0
    assert res.offset_stats["vos_3sigma_mv"] >= 3.0 * res.offset_stats["vos_sigma_mv"] - 1e-6


@pytest.mark.sim
@pytest.mark.skipif(not _has_ngspice(), reason="ngspice not installed")
def test_live_gmid_lut_v2_ac_caps_vary_physically_across_l(tmp_path: Path) -> None:
    """PR-4 (v2.4.4): Live ngspice .ac extraction populates physically scaling Cgg/Cgs/Cgd/Cdd across L."""
    lut_ac, _ = characterize_pdk_gmid_lut(
        pdk="sky130",
        corner="tt",
        temp_c=27.0,
        l_grid=(180e-9, 500e-9),
        extract_ac_caps=True,
        cache_dir=tmp_path / "ac_luts",
    )
    assert lut_ac.schema_version == 2
    for pol in ("nmos", "pmos"):
        c180 = lut_ac.cap_tables[pol]["1.8e-07"]
        c500 = lut_ac.cap_tables[pol]["5e-07"]
        assert c180["cgg_per_w"] > 0.0 and c180["cgs_per_w"] > 0.0
        assert c180["cgd_per_w"] > 0.0 and c180["cdd_per_w"] > 0.0
        assert c500["cgg_per_w"] > c180["cgg_per_w"], (pol, c180, c500)
        assert c500["cgs_per_w"] > c180["cgs_per_w"], (pol, c180, c500)

    lut_est, _ = characterize_pdk_gmid_lut(
        pdk="sky130",
        corner="tt",
        temp_c=27.0,
        l_grid=(180e-9,),
        extract_ac_caps=False,
        cache_dir=tmp_path / "est_luts",
    )
    assert lut_est.schema_version == 2
    assert lut_est.cap_tables["nmos"]["1.8e-07"]["cgg_per_w"] > 0.0
    assert lut_ac.cap_tables["nmos"]["1.8e-07"]["cgg_per_w"] != pytest.approx(
        lut_est.cap_tables["nmos"]["1.8e-07"]["cgg_per_w"], rel=1e-2
    )


@pytest.mark.pdk
@pytest.mark.skipif(not _has_ngspice(), reason="ngspice not installed")
def test_open_pdk_multi_corner_folding_and_live_sim(tmp_path: Path) -> None:
    """PR-4 (v2.4.4): Self-contained multi-corner (.lib tt/ss/ff + .include) BSIM4 PDK fixture with max_bin_w folding and live op/ac/tran."""
    from cktir.measure import parse_raw_file

    ng_dir = tmp_path / "sky130A" / "libs.tech" / "ngspice"
    ng_dir.mkdir(parents=True)

    (ng_dir / "bsim4_base.spice").write_text(
        "\n".join(
            [
                ".model sky130_nmos_svt nmos level=14 version=4.8.1 vth0={vth_n} u0={u0_n} tox=4.1e-9",
                ".model sky130_pmos_svt pmos level=14 version=4.8.1 vth0={vth_p} u0={u0_p} tox=4.2e-9",
                "",
            ]
        ),
        encoding="utf-8",
    )
    lib_file = ng_dir / "sky130.lib.spice"
    lib_file.write_text(
        "\n".join(
            [
                ".lib tt",
                ".param vth_n=0.42 u0_n=350 vth_p=-0.44 u0_p=135",
                '.include "bsim4_base.spice"',
                ".endl tt",
                "",
                ".lib ss",
                ".param vth_n=0.52 u0_n=280 vth_p=-0.54 u0_p=105",
                '.include "bsim4_base.spice"',
                ".endl ss",
                "",
                ".lib ff",
                ".param vth_n=0.32 u0_n=420 vth_p=-0.34 u0_p=165",
                '.include "bsim4_base.spice"',
                ".endl ff",
                "",
            ]
        ),
        encoding="utf-8",
    )

    sky = sky130_manifest()
    dev = Device(
        ref="M_CS",
        kind="nmos",
        variant="svt",
        pins={"D": "out", "G": "in", "S": "0", "B": "0"},
        params={"w": "120u", "l": "180n"},
    )
    lowered = sky.lower_device(dev)
    assert lowered["bin_folded"] is True
    w_f = lowered["w_finger"]
    nf = lowered["nf"]
    m_mult = lowered["m"]
    assert m_mult * nf * w_f == pytest.approx(120e-6, rel=1e-6)

    corner_id: dict[str, float] = {}
    for corner in ("tt", "ss", "ff"):
        resolved = resolve_pdk_model_pack(sky, pdk_root=tmp_path, corner=corner)
        assert resolved == lib_file

        deck = "\n".join(
            [
                f"* Open-PDK corner smoke ({corner})",
                f'.lib "{resolved}" {corner}',
                "VDD vdd 0 DC 1.8",
                "VIN in 0 DC 0.75 AC 1 PULSE(0.7 0.8 10n 1n 1n 50n 100n)",
                "RL vdd out 200",
                "CL out 0 2p",
                f"M_CS out in 0 0 sky130_nmos_svt w={w_f * nf:g} l=180n m={m_mult}",
                ".op",
                ".ac dec 10 1k 100meg",
                ".tran 1n 80n",
                ".end",
                "",
            ]
        )
        sp_path = tmp_path / f"smoke_{corner}.sp"
        raw_path = tmp_path / f"smoke_{corner}.raw"
        sp_path.write_text(deck, encoding="utf-8")
        proc = subprocess.run(
            ["ngspice", "-b", "-r", str(raw_path), str(sp_path)],
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
            timeout=30.0,
            check=False,
        )
        assert proc.returncode == 0 and raw_path.is_file(), proc.stderr
        rf = parse_raw_file(raw_path)
        assert len(rf.plots) == 3
        op_plot = next(p for p in rf.plots if "operating" in p.plotname.lower())
        vdd_i = abs(float(op_plot.data["i(vdd)"][0].real))
        assert vdd_i > 0.0
        corner_id[corner] = vdd_i

    assert corner_id["ff"] > corner_id["tt"] > corner_id["ss"], corner_id


@pytest.mark.unit
def test_pdk_root_gmid_deck_adaptation_sky130_and_gf180mcu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Real PDK_ROOT model packs inject .lib/.spiceinit/micron dims (sky130) and design.ngspice/typical (gf180mcu)."""
    import shutil

    captured: list[tuple[str, str]] = []

    def _fake_which(name: str) -> str | None:
        return "/usr/bin/ngspice" if name == "ngspice" else None

    def _fake_run(cmd: list[str], *, cwd: str, **kwargs: object) -> subprocess.CompletedProcess[str]:
        sp_path = Path(cmd[-1])
        raw_path = Path(cmd[cmd.index("-r") + 1])
        spiceinit = Path(cwd) / ".spiceinit"
        captured.append((sp_path.read_text(encoding="utf-8"), spiceinit.read_text(encoding="utf-8") if spiceinit.is_file() else ""))
        # Minimal binary/ascii raw so _extract_curve_from_dc_raw returns gracefully
        if sp_path.name.startswith("char_"):
            raw_path.write_text(
                "Title: fake\nDate: Mon\nPlotname: DC transfer characteristic\nFlags: real\n"
                "No. Variables: 3\nNo. Points: 3\nVariables:\n\t0\tv(v-sweep)\tvoltage\n\t1\tv(g)\tvoltage\n\t2\ti(vd)\tcurrent\n"
                "Values:\n 0\t0.2\n\t0.2\n\t-1e-6\n 1\t0.4\n\t0.4\n\t-1e-5\n 2\t0.6\n\t0.6\n\t-1e-4\n",
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr(shutil, "which", _fake_which)
    monkeypatch.setattr(subprocess, "run", _fake_run)

    sky_root = tmp_path / "pdk_sky"
    sky_lib = sky_root / "sky130A" / "libs.tech" / "ngspice" / "sky130.lib.spice"
    sky_lib.parent.mkdir(parents=True)
    sky_lib.write_text("* sky130\n", encoding="utf-8")
    characterize_pdk_gmid_lut(pdk="sky130", corner="tt", l_grid=(180e-9,), pdk_root=sky_root, extract_ac_caps=False)
    sky_deck, sky_init = captured[0]
    assert f'.lib "{sky_lib}" tt' in sky_deck
    assert "X1 d g 0 b sky130_fd_pr__nfet_01v8 w=10 l=0.18" in sky_deck
    assert "set skywaterpdk" in sky_init

    captured.clear()
    gf_root = tmp_path / "pdk_gf"
    gf_dir = gf_root / "gf180mcuD" / "libs.tech" / "ngspice"
    gf_dir.mkdir(parents=True)
    (gf_dir / "design.ngspice").write_text("* gf design\n", encoding="utf-8")
    (gf_dir / "sm141064.ngspice").write_text("* gf sm141064\n", encoding="utf-8")
    characterize_pdk_gmid_lut(pdk="gf180mcu", corner="tt", l_grid=(280e-9,), pdk_root=gf_root, extract_ac_caps=False)
    gf_deck, _ = captured[0]
    assert f'.include "{gf_dir / "design.ngspice"}"' in gf_deck
    assert f'.lib "{gf_dir / "sm141064.ngspice"}" typical' in gf_deck
    assert "X1 d g 0 b nfet_03v3 w=1e-05 l=2.8e-07" in gf_deck
