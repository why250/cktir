"""PR-L1 tests: Open-PDK electrical & RC PEX signoff testbenches and runner."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from cktir.backend import emit_netlist
from cktir.parser import load_design
from cktir.sim import bind_pex_netlist

REPO_ROOT = Path(__file__).resolve().parents[1]
TB_DIR = REPO_ROOT / "benchmarks" / "external_pdk" / "testbenches"
NL_DIR = REPO_ROOT / "benchmarks" / "external_pdk" / "netlists"
RUNNER = REPO_ROOT / "benchmarks" / "external_pdk" / "run_pdk_signoff.py"


def test_all_three_open_pdk_signoff_testbenches_compile_cleanly() -> None:
    for tb_name in (
        "gf180_inv1_signoff_tb.ckt.json",
        "ihp_inv_pex_signoff_tb.ckt.json",
        "sky130_opamp_cascode_signoff_tb.ckt.json",
    ):
        design = load_design(TB_DIR / tb_name)
        assert design.ok, f"{tb_name} failed ERC: {[d.to_dict() for d in design.diagnostics]}"
        sp = emit_netlist(design, backend="spice")
        assert ".subckt" in sp.lower()
        assert "xdut" in sp.lower()


def test_gf180_signoff_tb_noninvasive_magic_rc_pex_binding() -> None:
    design = load_design(TB_DIR / "gf180_inv1_signoff_tb.ckt.json")
    assert design.ok
    sp = emit_netlist(design, backend="spice")
    bound_sp, bound_sub = bind_pex_netlist(sp, NL_DIR / "gf180_inv1_pex.spice", target_subckt="inv1")
    assert bound_sub.lower() == "inv1"
    assert "[cktir-pex] bound inv1 from gf180_inv1_pex.spice" in bound_sp


def test_pdk_signoff_runner_offline_mode(tmp_path: Path) -> None:
    out_dir = tmp_path / "signoff_out"
    res = subprocess.run(
        [sys.executable, str(RUNNER), "--out", str(out_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    report = json.loads((out_dir / "signoff_report.json").read_text(encoding="utf-8"))
    assert report["all_ok"] is True
    assert len(report["cases"]) == 3
    assert {c["pdk"] for c in report["cases"]} == {"gf180mcu", "ihp_sg13g2", "sky130"}
