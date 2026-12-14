"""v2.0 regression tests: stdlib Radix-2 FFT & ADC metrics, 1000-device flat SPICE decomposition, Pillar 2 SAR ADC, and MCP sizing loop."""
from __future__ import annotations

import json
import math
import shutil
import time
from pathlib import Path

import pytest

from cktir.backend import get_backend
from cktir.erc import lint_design
from cktir.import_spice import decompose_flat_spice_module, import_spice_text
from cktir.mcp_server import handle_jsonrpc_request
from cktir.measure import (
    compute_adc_fft_metrics,
    evaluate_specs,
    radix2_fft,
    sample_at_clock_edges,
)
from cktir.parser import load_design
from cktir.schematic import compile_schematic
from cktir.svs import check_svs
from cktir.workbench import WorkbenchKernel

REPO_ROOT = Path(__file__).resolve().parents[1]
SAR_ADC_DIR = REPO_ROOT / "benchmarks" / "sar_adc"
ANALOG_IP_DIR = REPO_ROOT / "benchmarks" / "analog_ip"


@pytest.mark.unit
def test_stdlib_radix2_fft_and_quantized_adc_enob() -> None:
    # Verify Radix-2 FFT on a coherent tone
    n = 256
    k_bin = 13
    tone = [math.sin(2.0 * math.pi * k_bin * i / n) for i in range(n)]
    spec = radix2_fft(tone)
    assert len(spec) == n
    peak_bin = max(range(1, n // 2), key=lambda k: abs(spec[k]))
    assert peak_bin == k_bin

    with pytest.raises(ValueError):
        radix2_fft([0.0, 1.0, 2.0])

    # Ideal 8-bit and 10-bit quantized sine waves (coherent prime bin)
    n_fft = 1024
    fin_bin = 37
    fs = 10e6
    for bits, expected_enob in ((8, 8.0), (10, 10.0)):
        levels = 2**bits
        lsb = 2.0 / levels
        samples = [
            round((0.99 * math.sin(2.0 * math.pi * fin_bin * i / n_fft)) / lsb) * lsb
            for i in range(n_fft)
        ]
        m = compute_adc_fft_metrics(samples, fs_hz=fs, window="rect", full_scale_vpp=2.0)
        assert m.n_fft == n_fft
        assert m.fin_bin == fin_bin
        assert m.enob is not None and abs(m.enob - expected_enob) < 0.35
        assert m.sndr_db is not None and m.sndr_db > (6.02 * expected_enob)
        assert m.sfdr_db is not None and m.sfdr_db > (6.02 * expected_enob + 10.0)

    # Hann window + @spec gate verification on 8-bit quantized tone
    levels = 256
    lsb = 2.0 / levels
    samples_8b = [
        round((0.98 * math.sin(2.0 * math.pi * 37.3 * i / n_fft)) / lsb) * lsb
        for i in range(n_fft)
    ]
    m_hann = compute_adc_fft_metrics(samples_8b, fs_hz=fs, window="blackman_harris", full_scale_vpp=2.0)
    assert m_hann.enob is not None and m_hann.enob >= 7.3
    specs = [
        {"name": "enob", "condition": ">= 7.0", "unit": "bits"},
        {"name": "sndr_db", "condition": ">= 44.0", "unit": "dB"},
        {"name": "sfdr_db", "condition": ">= 52.0", "unit": "dB"},
    ]
    verdict = evaluate_specs(specs, m_hann.to_spec_measurements(), run_complete=True)
    assert verdict["all_passed"] is True


@pytest.mark.unit
def test_event_triggered_clock_sampling() -> None:
    # Non-uniform transient timesteps with 64 rising clock edges
    fs = 1e6
    ts_period = 1.0 / fs
    fin = 7.0 * fs / 64.0
    times: list[float] = []
    sig: list[float] = []
    clk: list[float] = []
    # 5 uneven points per clock period
    offsets = (0.0, 0.17, 0.48, 0.63, 0.89)
    for cyc in range(66):
        for off in offsets:
            t = (cyc + off) * ts_period
            times.append(t)
            sig.append(0.9 + 0.5 * math.sin(2.0 * math.pi * fin * t))
            clk.append(1.8 if 0.25 <= off <= 0.75 else 0.0)

    sampled = sample_at_clock_edges(times, sig, clk, threshold=0.9, edge="rising")
    assert len(sampled) >= 64
    m = compute_adc_fft_metrics(sampled[:64], fs_hz=fs, window="rect")
    assert m.fin_bin == 7
    assert m.sndr_db is not None and m.sndr_db > 35.0


@pytest.mark.unit
def test_thousand_device_flat_spice_decomposition_preserves_svs(tmp_path: Path) -> None:
    # Build a 1,000-device flat SPICE netlist (200 cascaded 5-device stages)
    lines = ["* 1000-device flat analog chain", ".subckt FLAT1000 IN OUT VDD VSS"]
    for i in range(200):
        n_in = "IN" if i == 0 else f"N{i}"
        n_out = "OUT" if i == 199 else f"N{i + 1}"
        n_mid = f"M{i}"
        lines.append(f"R{i}A {n_in} {n_mid} 1k")
        lines.append(f"R{i}B {n_mid} {n_out} 1k")
        lines.append(f"C{i}A {n_mid} VSS 10f")
        lines.append(f"C{i}B {n_out} VSS 10f")
        lines.append(f"R{i}P {n_mid} VDD 100k")
    lines.append(".ends FLAT1000")
    mods = import_spice_text("\n".join(lines), top_name="FLAT1000")
    flat_doc = mods["FLAT1000"]
    assert len(flat_doc["devices"]) == 1000

    t0 = time.perf_counter()
    decomposed, report = decompose_flat_spice_module(flat_doc, max_devices_per_block=40)
    elapsed = time.perf_counter() - t0

    assert report.total_devices == 1000
    assert report.max_block_size <= 40
    assert report.num_blocks >= 25
    assert elapsed < 2.0

    # Write both flat and decomposed designs to disk and prove exact SVS equivalence
    flat_path = tmp_path / "flat1000.ckt.json"
    flat_path.write_text(json.dumps(flat_doc, indent=2), encoding="utf-8")

    hier_dir = tmp_path / "hier"
    hier_dir.mkdir()
    for mname, mdoc in decomposed.items():
        (hier_dir / f"{mname.lower()}.ckt.json").write_text(json.dumps(mdoc, indent=2), encoding="utf-8")

    d_flat = load_design(flat_path)
    d_hier = load_design(hier_dir / "flat1000.ckt.json")
    assert d_flat.ok, d_flat.diagnostics
    assert d_hier.ok, d_hier.diagnostics
    svs = check_svs(d_flat, d_hier, allow_port_rename=True)
    assert svs.equivalent is True, svs.to_dict()


@pytest.mark.unit
@pytest.mark.parametrize(
    "fname",
    [
        "bootstrap_sw.ckt.json",
        "cdac_array_8b.ckt.json",
        "strongarm_comp.ckt.json",
        "sar_dac_driver.ckt.json",
        "sar_bit_slice.ckt.json",
        "sar_seq_stage.ckt.json",
        "sar_clk_gen.ckt.json",
        "sar_bias_gen.ckt.json",
        "sar_logic_8b.ckt.json",
        "sar_adc_top.ckt.json",
        "sar_adc_tb.ckt.json",
    ],
)
def test_pillar2_sar_adc_all_modules_parse_erc_and_hard_gates(fname: str) -> None:
    d = load_design(SAR_ADC_DIR / fname)
    assert d.ok, d.diagnostics
    erc_errs = [x for x in lint_design(d) if x.severity == "error"]
    assert erc_errs == [], erc_errs
    from cktir import list_schematic_compilers

    if list_schematic_compilers():
        cs = compile_schematic(d.root)
        assert cs.metrics.hard_gates_passed is True, cs.metrics
    sp = get_backend("spice").emit_netlist(d)
    assert len(sp.strip()) > 0


@pytest.mark.unit
def test_pillar2_sar_adc_bus_expansion_and_eda_roundtrip(tmp_path: Path) -> None:
    cdac = load_design(SAR_ADC_DIR / "cdac_array_8b.ckt.json")
    assert cdac.ok
    assert len(cdac.root.devices) == 18  # C_P0..7 + C_N0..7 + C_DUMMY_P + C_DUMMY_N
    assert "C_P7" in cdac.root.devices and "C_N0" in cdac.root.devices
    assert cdac.root.devices["C_P0"].value == "16f"
    assert cdac.root.devices["C_P7"].value == "2048f"
    assert cdac.root.devices["C_N7"].value == "2048f"

    verify_eda_roundtrip_svs = pytest.importorskip("cktir_eda").verify_eda_roundtrip_svs
    for fname in ("strongarm_comp.ckt.json", "bootstrap_sw.ckt.json", "cdac_array_8b.ckt.json"):
        design = load_design(SAR_ADC_DIR / fname)
        for backend_name in ("kicad", "xschem"):
            res = verify_eda_roundtrip_svs(design, backend_name, tmp_path / f"{fname}_{backend_name}")
            assert res["ok"] is True, res


@pytest.mark.unit
def test_mcp_size_loop_closed_loop_patch(tmp_path: Path) -> None:
    ota_copy = tmp_path / "ota.ckt.json"
    shutil.copy2(ANALOG_IP_DIR / "01_five_t_ota.ckt.json", ota_copy)

    kernel = WorkbenchKernel(state_dir=tmp_path / "wb")
    req = {
        "jsonrpc": "2.0",
        "id": 42,
        "method": "tools/call",
        "params": {
            "name": "cktir_size_loop",
            "arguments": {
                "file": str(ota_copy),
                "ref": "M1",
                "kind": "nmos",
                "gm_over_id": 12.0,
                "id": "50u",
                "l": "180n",
                "pdk": "sky130",
                "sync_match": True,
                "run_sim": False,
            },
        },
    }
    resp = handle_jsonrpc_request(req, kernel=kernel)
    assert resp is not None
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["ok"] is True
    assert payload["validation_ok"] is True
    assert payload["sizing"]["w_formatted"]


@pytest.mark.unit
def test_motif_aware_mixed_signal_spice_decomposition_zero_splits_and_svs(tmp_path: Path) -> None:
    """1,500+ device mixed-signal flat SPICE (OTAs + StrongARM comparators + CDAC arrays)."""
    lines = [
        "* 1500+ device mixed-signal flat SPICE with OTAs, StrongARM comparators, and CDAC arrays",
        ".subckt MIXED1500 INP INN OUTP OUTN CLK CLKB VBIAS VDD VSS",
    ]

    # 60 embedded 5T OTAs (7 devices each = 420 devices): diff_pair + current_mirror + tail_source + RC
    for i in range(60):
        inp = "INP" if i == 0 else f"OTA_OP_{i - 1}"
        inn = "INN" if i == 0 else f"OTA_ON_{i - 1}"
        outp = f"OTA_OP_{i}"
        outn = f"OTA_ON_{i}"
        tail = f"OTA_TAIL_{i}"
        lines.extend(
            [
                f"M_OTA{i}_1 {outn} {inp} {tail} VSS nmos W=10u L=180n",
                f"M_OTA{i}_2 {outp} {inn} {tail} VSS nmos W=10u L=180n",
                f"M_OTA{i}_3 {outn} {outn} VDD VDD pmos W=20u L=180n",
                f"M_OTA{i}_4 {outp} {outn} VDD VDD pmos W=20u L=180n",
                f"M_OTA{i}_T {tail} VBIAS VSS VSS nmos W=12u L=360n",
                f"C_OTA{i}_C {outp} VSS 200f",
                f"R_OTA{i}_L {outp} {outn} 50k",
            ]
        )

    # 50 embedded StrongARM comparators (11 devices each = 550 devices): diff_pair + 2 cross_coupled_pairs + resets
    for i in range(50):
        inp = f"OTA_OP_{i}"
        inn = f"OTA_ON_{i}"
        tail = f"CMP_TAIL_{i}"
        dn = f"CMP_DN_{i}"
        dp = f"CMP_DP_{i}"
        on = f"CMP_ON_{i}"
        op = f"CMP_OP_{i}"
        lines.extend(
            [
                f"M_CMP{i}_T {tail} CLK VSS VSS nmos W=8u L=180n",
                f"M_CMP{i}_1 {dn} {inp} {tail} VSS nmos W=6u L=180n",
                f"M_CMP{i}_2 {dp} {inn} {tail} VSS nmos W=6u L=180n",
                f"M_CMP{i}_3 {on} {op} {dn} VSS nmos W=4u L=180n",
                f"M_CMP{i}_4 {op} {on} {dp} VSS nmos W=4u L=180n",
                f"M_CMP{i}_5 {on} {op} VDD VDD pmos W=6u L=180n",
                f"M_CMP{i}_6 {op} {on} VDD VDD pmos W=6u L=180n",
                f"M_CMP{i}_R1 {dn} CLK VDD VDD pmos W=2u L=180n",
                f"M_CMP{i}_R2 {dp} CLK VDD VDD pmos W=2u L=180n",
                f"M_CMP{i}_R3 {on} CLK VDD VDD pmos W=2u L=180n",
                f"M_CMP{i}_R4 {op} CLK VDD VDD pmos W=2u L=180n",
            ]
        )

    # 40 embedded CDAC slices (14 devices each = 560 devices): 4 transmission gates + 4 binary caps + 2 RC
    for i in range(40):
        top_n = f"CDAC_TOP_{i}"
        src_n = f"CMP_OP_{i}"
        for b in range(4):
            sw_out = f"CDAC_SW_{i}_{b}"
            lines.extend(
                [
                    f"M_TG{i}_{b}N {src_n} CLK {sw_out} VSS nmos W=2u L=180n",
                    f"M_TG{i}_{b}P {src_n} CLKB {sw_out} VDD pmos W=4u L=180n",
                    f"C_DAC{i}_{b} {top_n} {sw_out} {10 * (1 << b)}f",
                ]
            )
        out_p = "OUTP" if i == 39 else f"CDAC_OUT_{i}"
        lines.extend(
            [
                f"R_DAC{i}_S {top_n} {out_p} 1k",
                f"C_DAC{i}_P {out_p} VSS 50f",
            ]
        )
    lines.append("R_OUTN OTA_ON_59 OUTN 1k")
    lines.append(".ends MIXED1500")

    mods = import_spice_text("\n".join(lines), top_name="MIXED1500")
    flat_doc = mods["MIXED1500"]
    assert len(flat_doc["devices"]) == 1531

    t0 = time.perf_counter()
    decomposed, report = decompose_flat_spice_module(flat_doc, max_devices_per_block=40, preserve_motifs=True)
    elapsed = time.perf_counter() - t0

    assert report.total_devices == 1531
    assert report.split_motif_count == 0
    assert report.super_node_count >= 150
    assert report.diagnostics == ()
    assert report.max_block_size <= 40
    assert elapsed < 2.0, f"Decomposition took {elapsed:.3f}s (limit 2.0s)"

    rep_dict = report.to_dict()
    assert rep_dict["split_motif_count"] == 0
    assert rep_dict["super_node_count"] == report.super_node_count
    assert rep_dict["diagnostics"] == []

    # Write flat + hierarchical designs, verify zero MODULE_TOO_LARGE lint warnings and exact SVS equivalence
    flat_path = tmp_path / "mixed1500.ckt.json"
    flat_path.write_text(json.dumps(flat_doc, indent=2), encoding="utf-8")

    hier_dir = tmp_path / "hier_mixed"
    hier_dir.mkdir()
    for mname, mdoc in decomposed.items():
        (hier_dir / f"{mname.lower()}.ckt.json").write_text(json.dumps(mdoc, indent=2), encoding="utf-8")

    d_flat = load_design(flat_path)
    d_hier = load_design(hier_dir / "mixed1500.ckt.json")
    assert d_flat.ok, d_flat.diagnostics
    assert d_hier.ok, d_hier.diagnostics
    too_large = [diag for diag in lint_design(d_hier) if diag.code == "MODULE_TOO_LARGE"]
    assert too_large == [], too_large

    svs = check_svs(d_flat, d_hier, allow_port_rename=True)
    assert svs.equivalent is True, svs.to_dict()


@pytest.mark.unit
def test_oversized_super_node_emits_diagnostic_without_tearing_match_group() -> None:
    """If a single match/motif super-node exceeds max_devices_per_block, keep it intact with a diagnostic."""
    devices = {
        f"M{i}": f"nmos (D{i} VBIAS VSS VSS) W=4u L=180n"
        for i in range(8)
    }
    devices["M0"] = "nmos (VBIAS VBIAS VSS VSS) W=4u L=180n"
    for i in range(4):
        devices[f"R{i}"] = f"res (D{i} VDD) 10k"

    mod_doc = {
        "$schema": "cktir/v0.2",
        "module": "BIG_MIRROR",
        "kind": "module",
        "ports": {"VDD": "power", "VSS": "power"},
        "devices": devices,
        "constraints": {"match": [[f"M{i}" for i in range(8)]]},
    }

    decomposed, report = decompose_flat_spice_module(mod_doc, max_devices_per_block=6, preserve_motifs=True)
    assert report.split_motif_count == 0
    assert report.super_node_count == 1
    assert any("OVERSIZED_SUPER_NODE" in d for d in report.diagnostics)

    # All 8 matched transistors must live in the same leaf block with constraints.match preserved
    mirror_blocks = [
        mdoc
        for mname, mdoc in decomposed.items()
        if mname != "BIG_MIRROR" and "M0" in (mdoc.get("devices") or {})
    ]
    assert len(mirror_blocks) == 1
    blk = mirror_blocks[0]
    assert all(f"M{i}" in blk["devices"] for i in range(8))
    assert blk.get("constraints", {}).get("match") == [[f"M{i}" for i in range(8)]]
