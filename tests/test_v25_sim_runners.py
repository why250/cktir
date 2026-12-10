"""v2.5 Part 1 tests: pluggable SimRunner protocol, cktir.simulators registry, NgspiceRunner & XyceRunner."""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from cktir import (
    SIMULATOR_ENTRY_POINT_GROUP,
    NgspiceRunner,
    SimRunner,
    SimulatorNotFoundError,
    WorkbenchKernel,
    XyceRunner,
    detect_simulators,
    get_simulator,
    list_simulators,
    load_design,
    register_simulator,
    run_simulation,
)
from cktir.cli import main as cli_main
from cktir.mcp_server import handle_jsonrpc_request
from cktir.raw_parser import RawFile
from cktir.sim import CornerSpec, run_pvt_batch

ROOT = Path(__file__).resolve().parents[1]
RC_LOWPASS = ROOT / "examples" / "rc_lowpass.ckt.jsonc"


def _make_fake_xyce_script(tmp_path: Path) -> Path:
    """Create an executable mock Xyce binary that validates CLI args and writes a SPICE3 ASCII .raw file."""
    script = tmp_path / "fake_xyce.py"
    script.write_text(
        """#!/usr/bin/env python3
import sys
from pathlib import Path

args = sys.argv[1:]
raw_path = None
log_path = None
netlist_path = None
i = 0
while i < len(args):
    if args[i] == "-r":
        raw_path = Path(args[i + 1])
        i += 2
    elif args[i] == "-l":
        log_path = Path(args[i + 1])
        i += 2
    else:
        netlist_path = Path(args[i])
        i += 1

assert raw_path is not None and log_path is not None and netlist_path is not None
net_text = netlist_path.read_text(encoding="utf-8")
assert ".OPTIONS DEVICE TEMP=" in net_text or ".end" in net_text.lower()
log_path.write_text("Xyce mock simulation completed successfully.\\n", encoding="utf-8")
raw_path.write_text(
    "Title: * Mock Xyce RC Lowpass\\n"
    "Date: Thu Dec 10 00:00:00 2026\\n"
    "Plotname: Operating Point\\n"
    "Flags: real\\n"
    "No. Variables: 3\\n"
    "No. Points: 1\\n"
    "Variables:\\n"
    "\\t0\\tv(in)\\tvoltage\\n"
    "\\t1\\tv(out)\\tvoltage\\n"
    "\\t2\\ti(v_in)\\tcurrent\\n"
    "Values:\\n"
    " 0\\t1.000000000000000e+00\\n"
    "\\t1.000000000000000e+00\\n"
    "\\t-1.000000000000000e-06\\n",
    encoding="utf-8",
)
""",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return script


class _MockXyceRunner(XyceRunner):
    """Test subclass pointing XyceRunner.detect() at an executable Python shim."""

    def __init__(self, fake_script: Path) -> None:
        self._fake_script = fake_script

    def detect(self) -> str | None:
        return str(self._fake_script)

    def build_command(
        self,
        binary: str,
        netlist_path: Path,
        raw_path: Path,
        log_path: Path,
        *,
        mpi_ranks: int = 1,
    ) -> list[str]:
        base = [sys.executable, binary, "-r", str(raw_path), "-l", str(log_path), str(netlist_path)]
        if mpi_ranks > 1:
            return ["mpirun", "-np", str(mpi_ranks), *base]
        return base


def test_builtin_runners_conform_to_protocol_and_registry() -> None:
    ng = get_simulator("ngspice")
    xy = get_simulator("xyce")
    assert isinstance(ng, SimRunner)
    assert isinstance(xy, SimRunner)
    assert isinstance(ng, NgspiceRunner)
    assert isinstance(xy, XyceRunner)
    assert SIMULATOR_ENTRY_POINT_GROUP == "cktir.simulators"

    names = list_simulators()
    assert "ngspice" in names
    assert "xyce" in names

    detected = detect_simulators()
    assert set(detected.keys()) >= {"ngspice", "xyce"}
    assert detected["ngspice"]["netlist_ext"] == ".sp"
    assert detected["xyce"]["netlist_ext"] == ".cir"

    with pytest.raises(KeyError, match="Unknown simulator"):
        get_simulator("nonexistent_sim_runner_xyz")


def test_xyce_netlist_dialect_adaptation_and_commands(tmp_path: Path) -> None:
    xy = XyceRunner()
    raw_netlist = (
        "* Test Netlist\n"
        ".subckt AMP in out params: w=2u l=180n\n"
        "R1 in out 1k\n"
        ".ends AMP\n"
        ".options reltol=1e-4 gmin=1e-12 method=gear\n"
        ".tran 1n 1u\n"
        ".end\n"
    )
    adapted = xy.prepare_netlist(
        raw_netlist,
        mode="short",
        save_nodes=["out"],
        uic=True,
        temp_c=85.0,
        convergence={"reltol": 1e-5, "abstol": 1e-12, "gmin": 1e-11, "method": "trap"},
    )
    assert ".subckt AMP in out PARAMS: w=2u l=180n" in adapted
    assert ".OPTIONS DEVICE TEMP=85" in adapted
    assert ".temp 85" not in adapted.lower()
    assert "* [xyce] ignored .save v(out)" in adapted
    assert ".OPTIONS TIMEINT RELTOL=1E-4 METHOD=GEAR" in adapted
    assert ".OPTIONS DEVICE GMIN=1E-12" in adapted
    assert ".OPTIONS TIMEINT RELTOL=1e-05 ABSTOL=1e-12 METHOD=TRAP" in adapted
    assert ".OPTIONS DEVICE GMIN=1e-11" in adapted
    assert ".tran 1n 20n uic" in adapted

    net_p = tmp_path / "dut.cir"
    raw_p = tmp_path / "dut.raw"
    log_p = tmp_path / "dut.log"
    cmd_serial = xy.build_command("/usr/bin/Xyce", net_p, raw_p, log_p, mpi_ranks=1)
    assert cmd_serial == ["/usr/bin/Xyce", "-r", str(raw_p), "-l", str(log_p), str(net_p)]

    cmd_mpi = xy.build_command("/usr/bin/Xyce", net_p, raw_p, log_p, mpi_ranks=4)
    assert Path(cmd_mpi[0]).name == "mpirun"
    assert cmd_mpi[1:4] == ["-np", "4", "/usr/bin/Xyce"]
    assert cmd_mpi[4:] == ["-r", str(raw_p), "-l", str(log_p), str(net_p)]


def test_ngspice_convergence_flags_and_command(tmp_path: Path) -> None:
    ng = NgspiceRunner()
    flags = ng.convergence_flags(reltol=1e-4, abstol=1e-12, vntol=1e-6, gmin=1e-12, method="gear")
    assert flags == (".options reltol=0.0001 abstol=1e-12 vntol=1e-06 gmin=1e-12 method=gear",)
    cmd = ng.build_command("/usr/bin/ngspice", tmp_path / "a.sp", tmp_path / "a.raw", tmp_path / "a.log")
    assert cmd == ["/usr/bin/ngspice", "-b", "-r", str(tmp_path / "a.raw"), "-o", str(tmp_path / "a.log"), str(tmp_path / "a.sp")]


def test_xyce_dry_run_and_mocked_full_run_end_to_end(tmp_path: Path) -> None:
    design = load_design(RC_LOWPASS)
    assert design.ok

    # Dry-run requires no Xyce binary and writes .cir with Xyce syntax
    dry = run_simulation(
        design,
        mode="dry-run",
        simulator="xyce",
        work_dir=tmp_path / "dry",
        temp_c=125.0,
    )
    assert dry.ok
    assert dry.simulator == "xyce"
    assert dry.netlist_path.suffix == ".cir"
    cir_text = dry.netlist_path.read_text(encoding="utf-8")
    assert ".OPTIONS DEVICE TEMP=125" in cir_text

    # Full run with mocked Xyce binary produces SimResult + .dc_op.json sidecar
    fake_script = _make_fake_xyce_script(tmp_path)
    mock_runner = _MockXyceRunner(fake_script)
    dc_out = tmp_path / "xyce_full" / "rc_lowpass.dc_op.json"
    full = run_simulation(
        design,
        mode="full",
        simulator=mock_runner,
        work_dir=tmp_path / "xyce_full",
        dc_op_out=dc_out,
        temp_c=27.0,
    )
    assert full.ok
    assert full.simulator == "xyce"
    assert full.plots == ["Operating Point"]
    assert full.dc_op_nodes.get("out") == pytest.approx(1.0)
    assert full.dc_op_path == dc_out
    sidecar = json.loads(dc_out.read_text(encoding="utf-8"))
    assert sidecar["simulator"] == "xyce"
    assert sidecar["nodes"]["out"] == pytest.approx(1.0)

    # Parallel PVT batch works with custom SimRunner instance
    batch = run_pvt_batch(
        design,
        [CornerSpec(name="cold", temp_c=-40.0), CornerSpec(name="hot", temp_c=125.0)],
        mode="full",
        simulator=mock_runner,
        work_dir=tmp_path / "xyce_pvt",
    )
    assert batch.ok
    assert batch.passed_corners == 2
    assert batch.results["cold"].simulator == "xyce"
    assert batch.results["hot"].netlist_path.suffix == ".cir"


def test_custom_runner_registration_and_unknown_binary_error(tmp_path: Path) -> None:
    class _DummyCustomRunner(NgspiceRunner):
        name = "spectre_test_stub"
        binary_names = ("spectre_nonexistent_bin",)
        netlist_ext = ".scs"

        def parse_raw(self, raw_path: Path) -> RawFile:
            return super().parse_raw(raw_path)

    register_simulator(_DummyCustomRunner())
    assert "spectre_test_stub" in list_simulators()
    design = load_design(RC_LOWPASS)
    dry = run_simulation(design, mode="dry-run", simulator="spectre_test_stub", work_dir=tmp_path / "scs")
    assert dry.ok
    assert dry.netlist_path.suffix == ".scs"

    with pytest.raises(SimulatorNotFoundError):
        run_simulation(design, mode="full", simulator="spectre_test_stub", work_dir=tmp_path / "scs_full")

    with pytest.raises(SimulatorNotFoundError):
        run_simulation(design, mode="full", simulator="nonexistent_binary_999", work_dir=tmp_path / "bad_bin")
    from cktir.sim import _SIMULATORS
    _SIMULATORS.pop("spectre_test_stub", None)


def test_cli_sim_flag_simulators_subcommand_and_mcp_parity(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = cli_main(["simulators", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert "ngspice" in payload and "xyce" in payload

    rc = cli_main(["info"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Registered simulators:" in out
    assert "xyce" in out

    # --sim alias works on cktir sim
    rc = cli_main(["sim", str(RC_LOWPASS), "--mode", "dry-run", "--sim", "xyce", "--work-dir", str(tmp_path / "cli_dry"), "--json"])
    assert rc == 0
    sim_payload = json.loads(capsys.readouterr().out)
    assert sim_payload["ok"] is True
    assert sim_payload["simulator"] == "xyce"
    assert sim_payload["netlist_path"].endswith(".cir")

    # WorkbenchKernel.list_simulators() + MCP cktir_sim with simulator="xyce"
    kernel = WorkbenchKernel(state_dir=tmp_path / "ws")
    sims = kernel.list_simulators()
    assert "xyce" in sims and "ngspice" in sims

    resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "cktir_sim",
                "arguments": {
                    "file": str(RC_LOWPASS),
                    "mode": "dry-run",
                    "simulator": "xyce",
                    "work_dir": str(tmp_path / "mcp_dry"),
                },
            },
        },
        kernel=kernel,
    )
    assert resp is not None
    mcp_res = json.loads(resp["result"]["content"][0]["text"])
    assert mcp_res["ok"] is True
    assert mcp_res["simulator"] == "xyce"
    assert mcp_res["netlist_path"].endswith(".cir")
    assert os.path.isfile(mcp_res["netlist_path"])
