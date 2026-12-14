"""v2.6 Part 2 tests: non-invasive Post-Layout PEX back-annotation & live ngspice Pre- vs. Post-Layout delta loop."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from cktir import (
    PexInterfaceError,
    WorkbenchKernel,
    __version__,
    bind_pex_netlist,
    emit_netlist,
    load_design,
    run_pex_delta,
    run_simulation,
)
from cktir.cli import main as cli_main
from cktir.mcp_server import handle_jsonrpc_request
from cktir.sim import _extract_subckt_blocks

ROOT = Path(__file__).resolve().parents[1]
TB_TWO_STAGE = ROOT / "examples" / "tb_two_stage_opamp_ac.ckt.json"


def _build_extracted_pex_for_two_stage(tmp_path: Path, *, c_out_pex: str = "5p", c_mid_pex: str = "1.5p") -> Path:
    """Create a realistic Magic/KLayout-style extracted RC parasitic .subckt for TWO_STAGE_OPAMP."""
    design = load_design(TB_TWO_STAGE)
    assert design.ok
    compiled = emit_netlist(design, backend="spice")
    blocks = _extract_subckt_blocks(compiled)
    assert "two_stage_opamp" in blocks
    _orig_name, lines = blocks["two_stage_opamp"]

    # Inject post-layout extracted parasitic capacitors onto output and internal stage nodes before .ends
    pex_lines = list(lines[:-1])
    pex_lines.append("* Extracted post-layout RC parasitics (Magic/KLayout PEX)")
    pex_lines.append(f"C_PEX_VOUT VOUT VSS {c_out_pex}")
    pex_lines.append(f"C_PEX_STAGE1 STG1_OUT VSS {c_mid_pex}")
    pex_lines.append(lines[-1])

    pex_file = tmp_path / "two_stage_opamp.pex.spice"
    pex_file.write_text("\n".join(pex_lines) + "\n", encoding="utf-8")
    return pex_file


def test_version_and_bind_pex_netlist_unit(tmp_path: Path) -> None:
    assert tuple(int(x) for x in __version__.split(".")[:2]) >= (2, 6)
    pex_file = _build_extracted_pex_for_two_stage(tmp_path)
    design = load_design(TB_TWO_STAGE)
    compiled = emit_netlist(design, backend="spice")

    bound, sub_name = bind_pex_netlist(compiled, pex_file)
    assert sub_name.upper() == "TWO_STAGE_OPAMP"
    assert "* [cktir-pex] bound" in bound
    assert "C_PEX_VOUT VOUT VSS 5p" in bound

    with pytest.raises(FileNotFoundError):
        bind_pex_netlist(compiled, tmp_path / "missing.pex.spice")

    with pytest.raises(ValueError, match="not found in PEX"):
        bind_pex_netlist(compiled, pex_file, target_subckt="NO_SUCH_SUBCKT")


@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")
def test_live_ngspice_two_stage_ota_pex_delta_and_spec_regression(tmp_path: Path) -> None:
    design = load_design(TB_TWO_STAGE)
    assert design.ok
    pex_file = _build_extracted_pex_for_two_stage(tmp_path, c_out_pex="8p", c_mid_pex="2p")

    # 1. Passing spec run
    rep = run_pex_delta(
        design,
        pex_file,
        out_node="vout",
        in_node="inp",
        kind="ac",
        specs=[{"name": "dc_gain_db", "condition": ">= 10", "unit": "dB"}],
        pdk="sky130",
        work_dir=tmp_path / "pex_pass",
    )
    assert rep.ok is True
    assert rep.bound_subckt.upper() == "TWO_STAGE_OPAMP"
    assert rep.spec_regressed is False
    assert rep.pre_metrics["ugbw_hz"] is not None
    assert rep.pex_metrics["ugbw_hz"] is not None
    # Added post-layout parasitic capacitance must reduce bandwidth / UGBW while keeping DC gain unchanged
    assert rep.deltas["delta_ugbw_pct"] is not None and rep.deltas["delta_ugbw_pct"] < -1.0
    assert rep.deltas["delta_gain_db"] is not None and abs(rep.deltas["delta_gain_db"]) < 0.5
    assert rep.snapshot["contract_track"] == "process_exact_pex"
    assert rep.snapshot["signoff_eligible"] is True
    assert rep.snapshot["watermark"] == ""

    # 2. Regression detection when threshold sits between pre-layout UGBW and post-layout PEX UGBW
    mid_ugbw = 0.5 * (rep.pre_metrics["ugbw_hz"] + rep.pex_metrics["ugbw_hz"])
    rep_reg = run_pex_delta(
        design,
        pex_file,
        out_node="vout",
        in_node="inp",
        kind="ac",
        specs=[{"name": "ugbw_hz", "condition": f">= {mid_ugbw:.6g}", "unit": "Hz"}],
        work_dir=tmp_path / "pex_regress",
    )
    assert rep_reg.ok is False
    assert rep_reg.spec_regressed is True
    assert rep_reg.pre_spec_report is not None and rep_reg.pre_spec_report["all_passed"] is True
    assert rep_reg.pex_spec_report is not None and rep_reg.pex_spec_report["all_passed"] is False


def test_cli_sim_pex_dry_run_and_mcp_parity(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pex_file = _build_extracted_pex_for_two_stage(tmp_path)
    # 1. cktir sim --pex in dry-run mode binds PEX without requiring simulator execution
    rc = cli_main(
        [
            "sim",
            str(TB_TWO_STAGE),
            "--mode",
            "dry-run",
            "--pex",
            str(pex_file),
            "--work-dir",
            str(tmp_path / "cli_pex_dry"),
            "--json",
        ]
    )
    assert rc == 0
    sim_out = json.loads(capsys.readouterr().out)
    assert sim_out["ok"] is True
    net_text = Path(sim_out["netlist_path"]).read_text(encoding="utf-8")
    assert "C_PEX_VOUT VOUT VSS 5p" in net_text

    # 2. Live CLI pex-delta + MCP cktir_sim_pex if ngspice is installed
    if shutil.which("ngspice") is not None:
        rc_d = cli_main(
            [
                "pex-delta",
                str(TB_TWO_STAGE),
                "--pex",
                str(pex_file),
                "--out",
                "vout",
                "--in",
                "inp",
                "--work-dir",
                str(tmp_path / "cli_pex_delta"),
                "--json",
            ]
        )
        assert rc_d == 0
        delta_out = json.loads(capsys.readouterr().out)
        assert delta_out["ok"] is True
        assert delta_out["snapshot"]["contract_track"] == "process_exact_pex"

        kernel = WorkbenchKernel(state_dir=tmp_path / "ws")
        resp = handle_jsonrpc_request(
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {
                    "name": "cktir_sim_pex",
                    "arguments": {
                        "file": str(TB_TWO_STAGE),
                        "pex_path": str(pex_file),
                        "out_node": "vout",
                        "in_node": "inp",
                        "work_dir": str(tmp_path / "mcp_pex"),
                    },
                },
            },
            kernel=kernel,
        )
        assert resp is not None
        mcp_res = json.loads(resp["result"]["content"][0]["text"])
        assert mcp_res["ok"] is True
        assert mcp_res["deltas"]["delta_ugbw_pct"] < 0.0
    else:
        # Also exercise run_simulation dry-run API directly
        design = load_design(TB_TWO_STAGE)
        r = run_simulation(design, mode="dry-run", pex_path=pex_file, work_dir=tmp_path / "api_dry")
        assert r.ok




def test_run_pex_delta_resolves_sim_specs_and_populates_both_reports(tmp_path: Path) -> None:
    """Ensure run_pex_delta resolves sim.specs (including t_settle_s alias) for both pre and pex reports."""
    import sys

    from cktir.sim import NgspiceRunner

    tb_path = ROOT / "benchmarks" / "external_pdk" / "testbenches" / "gf180_inv1_signoff_tb.ckt.json"
    pex_path = ROOT / "benchmarks" / "external_pdk" / "netlists" / "gf180_inv1_pex.spice"
    design = load_design(tb_path)
    assert design.ok

    helper_script = tmp_path / "fake_sim.py"
    helper_script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "raw_path = Path(sys.argv[1])\n"
        "delay_s = float(sys.argv[2])\n"
        "times = [i * 0.2e-9 for i in range(101)]\n"
        "lines = [\n"
        "    'Title: synthetic_gf180',\n"
        "    'Date: Fri Dec 11 00:00:00 2026',\n"
        "    'Plotname: Transient Analysis',\n"
        "    'Flags: real',\n"
        "    'No. Variables: 2',\n"
        "    f'No. Points: {len(times)}',\n"
        "    'Variables:',\n"
        "    '\\t0\\ttime\\ttime',\n"
        "    '\\t1\\tv(vout)\\tvoltage',\n"
        "    'Values:',\n"
        "]\n"
        "for i, t in enumerate(times):\n"
        "    if t < 2.0e-9:\n"
        "        v = 3.3\n"
        "    elif t < 2.0e-9 + delay_s:\n"
        "        v = 3.3 * (1.0 - (t - 2.0e-9) / delay_s)\n"
        "    elif t < 10.05e-9:\n"
        "        v = 0.0\n"
        "    elif t < 10.05e-9 + delay_s:\n"
        "        v = 3.3 * ((t - 10.05e-9) / delay_s)\n"
        "    else:\n"
        "        v = 3.3\n"
        "    lines.append(f' {i}\\t{t:.12e}')\n"
        "    lines.append(f'\\t{v:.12e}')\n"
        "raw_path.write_text('\\n'.join(lines) + '\\n', encoding='utf-8')\n",
        encoding="utf-8",
    )

    class _StubTranRunner(NgspiceRunner):
        name = "stub_tran"
        binary_names = (sys.executable,)

        def build_command(
            self, binary: str, netlist_path: Path, raw_path: Path, log_path: Path, *, mpi_ranks: int = 1
        ) -> list[str]:
            delay = "0.8e-9" if "pex" in netlist_path.parent.name else "0.4e-9"
            return [sys.executable, str(helper_script), str(raw_path), delay]

    rep = run_pex_delta(
        design, pex_path, out_node="vout", kind="tran", pex_subckt="inv1",
        simulator=_StubTranRunner(), pdk="gf180mcu", work_dir=tmp_path / "gf_stub",
    )
    assert rep.ok is True
    assert rep.pre_spec_report is not None and rep.pre_spec_report["all_passed"] is True
    assert rep.pex_spec_report is not None and rep.pex_spec_report["all_passed"] is True
    assert rep.deltas["delta_settling_pct"] is not None and rep.deltas["delta_settling_pct"] > 0.0

    # Impossible explicit spec must fail both reports and set ok=False
    rep_fail = run_pex_delta(
        design, pex_path, out_node="vout", kind="tran", pex_subckt="inv1",
        specs=[{"name": "t_settle_s", "condition": "<= 1p", "unit": "s"}],
        simulator=_StubTranRunner(), pdk="gf180mcu", work_dir=tmp_path / "gf_stub_fail",
    )
    assert rep_fail.ok is False
    assert rep_fail.pre_spec_report is not None and rep_fail.pre_spec_report["all_passed"] is False
    assert rep_fail.pex_spec_report is not None and rep_fail.pex_spec_report["all_passed"] is False


def test_e1_bind_pex_rejects_mismatches_malformed_and_supports_bijection_port_map(tmp_path: Path) -> None:
    """E1: reject arity/order/name mismatches, malformed/duplicate blocks, and verify mapped positional connectivity."""
    base_sch = (
        ".subckt DIFF_AMP\n"
        "+ INP INN OUTP OUTN VDD GND params: w=1u l=0.18u\n"
        "R1 INP OUTN 1k\n"
        "R2 INN OUTP 10k\n"
        ".ends DIFF_AMP\n"
        "X1 sig_p sig_n vo_p vo_n vdd 0 DIFF_AMP\n"
        ".end\n"
    )
    pex = tmp_path / "diff_amp.pex.spice"

    # 1. Exact ordered match with continuation + parameters succeeds
    pex.write_text(
        ".subckt DIFF_AMP_PEX inp inn\n"
        "+ outp outn vdd gnd w=1u l=0.18u\n"
        "R1 inp outn 1k\n"
        "R2 inn outp 10k\n"
        "C_p outp gnd 5f\n"
        ".ends DIFF_AMP_PEX\n",
        encoding="utf-8",
    )
    deck, orig = bind_pex_netlist(base_sch, pex, target_subckt="DIFF_AMP")
    assert orig == "DIFF_AMP_PEX"
    assert ".subckt DIFF_AMP inp inn outp outn vdd gnd w=1u l=0.18u" in deck
    assert ".ends DIFF_AMP" in deck and ".ends DIFF_AMP_PEX" not in deck

    # 2. Arity mismatch rejected
    pex.write_text(".subckt DIFF_AMP INP INN OUTP OUTN VDD\nR1 INP OUTN 1k\n.ends DIFF_AMP\n", encoding="utf-8")
    with pytest.raises(PexInterfaceError) as exc_arity:
        bind_pex_netlist(base_sch, pex, target_subckt="DIFF_AMP")
    assert exc_arity.value.reason == "arity_mismatch"
    assert exc_arity.value.expected_ports == ("INP", "INN", "OUTP", "OUTN", "VDD", "GND")
    assert exc_arity.value.actual_ports == ("INP", "INN", "OUTP", "OUTN", "VDD")

    # 3. Port order mismatch (diff-pair reversal) rejected without port_map
    pex.write_text(
        ".subckt DIFF_AMP INN INP OUTP OUTN VDD GND\nR1 INP OUTN 1k\nR2 INN OUTP 10k\n.ends DIFF_AMP\n",
        encoding="utf-8",
    )
    with pytest.raises(PexInterfaceError) as exc_order:
        bind_pex_netlist(base_sch, pex, target_subckt="DIFF_AMP")
    assert exc_order.value.reason == "port_order_mismatch"

    # 4. Port name alias (GND -> VSS) rejected without port_map
    pex.write_text(
        ".subckt DIFF_AMP INP INN OUTP OUTN VDD VSS\nR1 INP OUTN 1k\nR2 INN OUTP 10k\n.ends DIFF_AMP\n",
        encoding="utf-8",
    )
    with pytest.raises(PexInterfaceError) as exc_name:
        bind_pex_netlist(base_sch, pex, target_subckt="DIFF_AMP")
    assert exc_name.value.reason == "port_name_mismatch"

    # 5. Mapped permutation + rename preserves asymmetric positional connectivity and body references
    pex.write_text(
        ".subckt DIFF_AMP_PEX inn_x inp_x outn_x outp_x vdd_x vss_x\n"
        "R_asym_p inp_x outn_x 1k\n"
        "R_asym_n inn_x outp_x 10k\n"
        ".ends DIFF_AMP_PEX\n",
        encoding="utf-8",
    )
    pmap = {"INP": "inp_x", "INN": "inn_x", "OUTP": "outp_x", "OUTN": "outn_x", "VDD": "vdd_x", "GND": "vss_x"}
    mapped_deck, _ = bind_pex_netlist(base_sch, pex, target_subckt="DIFF_AMP", port_map=pmap)
    sub_hdr = next(ln for ln in mapped_deck.splitlines() if ln.startswith(".subckt "))
    assert sub_hdr == ".subckt DIFF_AMP inp_x inn_x outp_x outn_x vdd_x vss_x"
    assert "R_asym_p inp_x outn_x 1k" in mapped_deck
    assert "R_asym_n inn_x outp_x 10k" in mapped_deck
    assert ".ends DIFF_AMP" in mapped_deck

    # 6. Incomplete / non-bijective port_map rejected
    with pytest.raises(PexInterfaceError) as exc_map:
        bind_pex_netlist(base_sch, pex, target_subckt="DIFF_AMP", port_map={"INP": "inp_x", "INN": "inp_x"})
    assert exc_map.value.reason == "invalid_port_map"

    # 7. Duplicate .subckt, unclosed .subckt, empty body, duplicate terminal all rejected
    pex.write_text(
        ".subckt DIFF_AMP INP INN OUTP OUTN VDD GND\nR1 INP OUTN 1k\n.ends\n"
        ".subckt DIFF_AMP INP INN OUTP OUTN VDD GND\nR1 INP OUTN 2k\n.ends\n",
        encoding="utf-8",
    )
    with pytest.raises(PexInterfaceError) as exc_dup:
        bind_pex_netlist(base_sch, pex, target_subckt="DIFF_AMP")
    assert exc_dup.value.reason == "duplicate_subckt"

    pex.write_text(".subckt DIFF_AMP INP INN OUTP OUTN VDD GND\nR1 INP OUTN 1k\n", encoding="utf-8")
    with pytest.raises(PexInterfaceError) as exc_unclosed:
        bind_pex_netlist(base_sch, pex, target_subckt="DIFF_AMP")
    assert exc_unclosed.value.reason == "malformed_subckt"

    pex.write_text(".subckt DIFF_AMP INP INN OUTP OUTN VDD GND\n* comment only\n.ends\n", encoding="utf-8")
    with pytest.raises(PexInterfaceError) as exc_empty:
        bind_pex_netlist(base_sch, pex, target_subckt="DIFF_AMP")
    assert exc_empty.value.reason == "empty_subckt"

    pex.write_text(".subckt DIFF_AMP INP INP OUTP OUTN VDD GND\nR1 INP OUTN 1k\n.ends\n", encoding="utf-8")
    with pytest.raises(PexInterfaceError) as exc_dup_port:
        bind_pex_netlist(base_sch, pex, target_subckt="DIFF_AMP")
    assert exc_dup_port.value.reason == "duplicate_ports"


def test_e1_run_simulation_and_run_pex_delta_reject_bad_pex_before_sim(tmp_path: Path) -> None:
    """Both run_simulation and run_pex_delta must reject mismatched PEX headers before invoking the simulator."""
    design = load_design(TB_TWO_STAGE)
    assert design.ok
    bad_pex = tmp_path / "bad_order.pex.spice"
    bad_pex.write_text(
        ".subckt TWO_STAGE_OPAMP INN INP VOUT VDD VSS\n"
        "R1 INP VOUT 1k\n"
        ".ends TWO_STAGE_OPAMP\n",
        encoding="utf-8",
    )
    with pytest.raises(PexInterfaceError):
        run_simulation(design, mode="dry-run", pex_path=bad_pex, work_dir=tmp_path / "sim_bad")
    with pytest.raises(PexInterfaceError):
        run_pex_delta(design, bad_pex, out_node="vout", in_node="inp", work_dir=tmp_path / "delta_bad")


def test_r1_pex_source_subckt_selects_distinct_body_across_sim_delta_cli_and_mcp(
    tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """R1: pex_source_subckt carries extracted block name through sim, pex-delta, CLI, and MCP."""
    import sys

    from cktir.sim import NgspiceRunner

    design = load_design(TB_TWO_STAGE)
    assert design.ok
    compiled = emit_netlist(design, backend="spice")
    orig_name, orig_lines = _extract_subckt_blocks(compiled)["two_stage_opamp"]

    # Two candidate blocks in the same PEX file with identical pins but distinct parasitic bodies
    cand_a = list(orig_lines)
    cand_a[0] = cand_a[0].replace(orig_name, "OTA_LAYOUT_A", 1)
    cand_a.insert(-1, "C_PEX_BODY_A VOUT VSS 3.3p")
    cand_a[-1] = ".ends OTA_LAYOUT_A"

    cand_b = list(orig_lines)
    cand_b[0] = cand_b[0].replace(orig_name, "OTA_LAYOUT_B", 1)
    cand_b.insert(-1, "C_PEX_BODY_B VOUT VSS 9.9p")
    cand_b[-1] = ".ends OTA_LAYOUT_B"

    pex_file = tmp_path / "dual_candidates.pex.spice"
    pex_file.write_text("\n".join([*cand_a, "", *cand_b]) + "\n", encoding="utf-8")

    # 1. Explicit target + source selects candidate B body; candidate A must not appear
    low_deck, bound_name = bind_pex_netlist(
        compiled, pex_file, target_subckt="TWO_STAGE_OPAMP", pex_subckt="OTA_LAYOUT_B",
    )
    assert bound_name == "OTA_LAYOUT_B"
    sim_res = run_simulation(
        design, mode="dry-run", work_dir=tmp_path / "sim_b",
        pex_path=pex_file, pex_subckt="TWO_STAGE_OPAMP", pex_source_subckt="OTA_LAYOUT_B",
    )
    sim_deck = sim_res.netlist_path.read_text(encoding="utf-8")
    assert "C_PEX_BODY_B VOUT VSS 9.9p" in sim_deck and "C_PEX_BODY_A" not in sim_deck
    assert _extract_subckt_blocks(sim_deck)["two_stage_opamp"] == _extract_subckt_blocks(low_deck)["two_stage_opamp"]

    # 2. Missing target or missing file with non-empty source must fail before sim
    with pytest.raises(PexInterfaceError) as exc_no_target:
        run_simulation(design, mode="dry-run", work_dir=tmp_path / "no_tgt", pex_path=pex_file, pex_source_subckt="OTA_LAYOUT_B")
    assert exc_no_target.value.reason == "missing_subckt"
    with pytest.raises(PexInterfaceError) as exc_no_file:
        run_simulation(design, mode="dry-run", work_dir=tmp_path / "no_file", pex_subckt="TWO_STAGE_OPAMP", pex_source_subckt="OTA_LAYOUT_B")
    assert exc_no_file.value.reason == "missing_subckt"

    # 3. Runner spy: wrong explicit source fails before either pre or post sim; valid source keeps pre untouched
    invoked: list[tuple[str, str]] = []
    helper = tmp_path / "noop_raw.py"
    helper.write_text(
        "import sys; from pathlib import Path\n"
        "Path(sys.argv[1]).write_text('Title: t\\nPlotname: AC Analysis\\nFlags: complex\\nNo. Variables: 3\\n"
        "No. Points: 2\\nVariables:\\n\\t0\\tfrequency\\tfrequency\\n\\t1\\tv(vout)\\tvoltage\\n\\t2\\tv(inp)\\tvoltage\\nValues:\\n"
        " 0\\t1e3,0\\n\\t10,0\\n\\t1,0\\n 1\\t1e6,0\\n\\t1,0\\n\\t1,0\\n')\n",
        encoding="utf-8",
    )

    class _SpyRunner(NgspiceRunner):
        name = "spy_ac"
        binary_names = (sys.executable,)

        def build_command(self, binary: str, netlist_path: Path, raw_path: Path, log_path: Path, *, mpi_ranks: int = 1) -> list[str]:
            invoked.append((netlist_path.parent.name, netlist_path.read_text(encoding="utf-8")))
            return [sys.executable, str(helper), str(raw_path)]

    with pytest.raises(PexInterfaceError):
        run_pex_delta(
            design, pex_file, out_node="vout", in_node="inp", kind="ac",
            pex_subckt="TWO_STAGE_OPAMP", pex_source_subckt="NO_SUCH_BLOCK",
            simulator=_SpyRunner(), work_dir=tmp_path / "delta_bad_src",
        )
    assert invoked == []

    rep = run_pex_delta(
        design, pex_file, out_node="vout", in_node="inp", kind="ac",
        pex_subckt="TWO_STAGE_OPAMP", pex_source_subckt="OTA_LAYOUT_B",
        simulator=_SpyRunner(), work_dir=tmp_path / "delta_ok_src",
    )
    assert rep.bound_subckt == "OTA_LAYOUT_B"
    assert len(invoked) == 2
    assert "C_PEX_BODY_B" not in invoked[0][1]
    assert "C_PEX_BODY_B VOUT VSS 9.9p" in invoked[1][1] and "C_PEX_BODY_A" not in invoked[1][1]

    # 4. CLI --pex-source-subckt + MCP cktir_sim
    rc = cli_main([
        "sim", str(TB_TWO_STAGE), "--mode", "dry-run", "--pex", str(pex_file),
        "--pex-subckt", "TWO_STAGE_OPAMP", "--pex-source-subckt", "OTA_LAYOUT_A",
        "--work-dir", str(tmp_path / "cli_a"), "--json",
    ])
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    cli_deck = Path(cli_out["netlist_path"]).read_text(encoding="utf-8")
    assert "C_PEX_BODY_A VOUT VSS 3.3p" in cli_deck and "C_PEX_BODY_B" not in cli_deck

    kernel = WorkbenchKernel(state_dir=tmp_path / "mcp_ws")
    mcp_resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0", "id": 41, "method": "tools/call",
            "params": {
                "name": "cktir_sim",
                "arguments": {
                    "file": str(TB_TWO_STAGE), "mode": "dry-run", "pex_path": str(pex_file),
                    "pex_subckt": "TWO_STAGE_OPAMP", "pex_source_subckt": "OTA_LAYOUT_B",
                    "work_dir": str(tmp_path / "mcp_b"),
                },
            },
        },
        kernel=kernel,
    )
    assert mcp_resp is not None
    mcp_out = json.loads(mcp_resp["result"]["content"][0]["text"])
    mcp_deck = Path(mcp_out["netlist_path"]).read_text(encoding="utf-8")
    assert "C_PEX_BODY_B VOUT VSS 9.9p" in mcp_deck and "C_PEX_BODY_A" not in mcp_deck
