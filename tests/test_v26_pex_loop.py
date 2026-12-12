"""v2.6 Part 2 tests: non-invasive Post-Layout PEX back-annotation & live ngspice Pre- vs. Post-Layout delta loop."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from cktir import (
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
