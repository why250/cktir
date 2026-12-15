"""E2 tests: L2 reason codes, opt-in evidence serialization, Markdown DC column, and live ngspice integration."""
from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from cktir import FidelityReport, evaluate_interop_pair, format_matrix_markdown, load_design
from cktir.sim import run_simulation

REPO_ROOT = Path(__file__).resolve().parents[1]
BENCH_OTA = REPO_ROOT / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json"
TB_DIFF = REPO_ROOT / "examples" / "tb_diff_ac.ckt.json"

DEFAULT_REPORT_KEYS = {
    "source_frontend",
    "target_backend",
    "design_name",
    "l1_topology_svs",
    "l2_electrical_parity",
    "l3_project_ready",
    "tier",
    "details",
}


def test_to_dict_default_keys_unchanged_and_opt_in_evidence() -> None:
    legacy = FidelityReport("spice", "spice", "OTA", True, None, None, "L1")
    assert legacy.l2_reason == "unknown"
    assert set(legacy.to_dict().keys()) == DEFAULT_REPORT_KEYS
    assert "l2_reason" not in legacy.to_dict()

    with_ev = legacy.to_dict(include_evidence=True)
    assert set(with_ev.keys()) == DEFAULT_REPORT_KEYS | {"l2_reason"}
    assert with_ev["l2_reason"] == "unknown"
    # Direct dataclasses.asdict includes l2_reason
    assert "l2_reason" in dataclasses.asdict(legacy)


def test_all_five_skip_paths_without_launching_ngspice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbid_sim(*args: object, **kwargs: object) -> object:
        raise AssertionError("ngspice should not be launched on skip paths")

    monkeypatch.setattr("cktir.sim.run_simulation", _forbid_sim)
    subckt_design = load_design(BENCH_OTA)
    tb_design = load_design(TB_DIFF)

    # 1. not_requested
    r1 = evaluate_interop_pair(tb_design, "spice", tmp_path / "s1", run_l2=False)
    assert (r1.l2_electrical_parity, r1.l2_reason) == (None, "not_requested")

    # 2. topology_failed
    monkeypatch.setattr(
        "cktir.interop_matrix.check_svs",
        lambda *a, **kw: SimpleNamespace(equivalent=False, summary="forced fail"),
    )
    r2 = evaluate_interop_pair(tb_design, "spice", tmp_path / "s2", run_l2=True)
    assert (r2.l1_topology_svs, r2.l2_electrical_parity, r2.l2_reason, r2.tier) == (
        False, None, "topology_failed", "FAIL",
    )
    monkeypatch.undo()
    monkeypatch.setattr("cktir.sim.run_simulation", _forbid_sim)

    # 3. no_reimport (backend emits no SPICE netlist to reimport, e.g. KiCad netlist only)
    class _FakeKicadBackend:
        def materialize(self, design: object, out_dir: Path) -> list[Path]:
            net_p = out_dir / "x.net"
            sch_p = out_dir / "x.kicad_sch"
            net_p.write_text("", encoding="utf-8")
            sch_p.write_text("", encoding="utf-8")
            return [net_p, sch_p]

    monkeypatch.setattr("cktir.interop_matrix.get_backend", lambda _name: _FakeKicadBackend())
    monkeypatch.setattr("cktir.interop_matrix._check_kicad_net_l1", lambda _d, _p: True)
    r3 = evaluate_interop_pair(tb_design, "kicad", tmp_path / "s3", run_l2=True)
    assert (r3.l1_topology_svs, r3.l2_electrical_parity, r3.l2_reason, r3.tier) == (
        True, None, "no_reimport", "L3",
    )
    monkeypatch.undo()
    monkeypatch.setattr("cktir.sim.run_simulation", _forbid_sim)

    # 4. not_testbench
    r4 = evaluate_interop_pair(subckt_design, "spice", tmp_path / "s4", run_l2=True)
    assert (r4.l1_topology_svs, r4.l2_electrical_parity, r4.l2_reason, r4.tier) == (
        True, None, "not_testbench", "L1",
    )

    # 5. ngspice_unavailable
    monkeypatch.setattr("cktir.interop_matrix.shutil.which", lambda _cmd: None)
    r5 = evaluate_interop_pair(tb_design, "spice", tmp_path / "s5", run_l2=True)
    assert (r5.l1_topology_svs, r5.l2_electrical_parity, r5.l2_reason, r5.tier) == (
        True, None, "ngspice_unavailable", "L1",
    )


def test_failed_simulation_stub_reports_simulation_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    tb_design = load_design(TB_DIFF)
    monkeypatch.setattr("cktir.interop_matrix.shutil.which", lambda _cmd: "/usr/bin/ngspice")
    monkeypatch.setattr(
        "cktir.sim.run_simulation",
        lambda *a, **kw: SimpleNamespace(ok=False, dc_op_nodes={}),
    )
    rep = evaluate_interop_pair(tb_design, "spice", tmp_path / "simfail", run_l2=True)
    assert rep.l1_topology_svs is True
    assert rep.l2_electrical_parity is False
    assert rep.l2_reason == "simulation_failed"
    assert rep.tier == "L1"


def test_markdown_snapshot_l3_with_skipped_dc() -> None:
    rep = FidelityReport(
        source_frontend="spice",
        target_backend="xschem",
        design_name="FIVE_T_OTA",
        l1_topology_svs=True,
        l2_electrical_parity=None,
        l3_project_ready=True,
        tier="L3",
        l2_reason="not_requested",
    )
    md = format_matrix_markdown([rep])
    expected = (
        "| Frontend | Backend | Design | L1 (SVS) | DC | L3 (Project) | Tier |\n"
        "|---|---|---|---|---|---|---|\n"
        "| `spice` | `xschem` | `FIVE_T_OTA` | PASS | N/A (not_requested) | PASS | **L3** |\n"
        "\n"
        "> Note: L3 checks project artifacts and can coexist with skipped DC (`N/A`).\n"
    )
    assert md == expected


def test_live_ngspice_testbench_roundtrip_integration(tmp_path: Path) -> None:
    assert shutil.which("ngspice") is not None, "ngspice must be installed for live integration check"
    tb_design = load_design(TB_DIFF)
    rep = evaluate_interop_pair(tb_design, "spice", tmp_path / "live_rt", run_l2=True)
    assert rep.l1_topology_svs is True
    assert rep.l2_electrical_parity is True
    assert rep.l2_reason == "match"
    assert rep.tier == "L2"

    # Verify both reference and reimported node sets are non-empty and identical
    res_ref = run_simulation(tb_design, mode="short", work_dir=tmp_path / "ref_check")
    reimp_file = tmp_path / "live_rt" / "spice_to_spice" / "reimp" / "tb_diff_ac.ckt.json"
    res_cand = run_simulation(load_design(reimp_file), mode="short", work_dir=tmp_path / "cand_check")
    assert res_ref.ok and res_cand.ok
    assert set(res_ref.dc_op_nodes) == set(res_cand.dc_op_nodes)
    assert {"out", "vbias", "vdd", "vss"}.issubset(res_ref.dc_op_nodes)
