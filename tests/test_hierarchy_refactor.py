"""Unit tests for lossless flat-to-hierarchical refactoring engine (Wave 1B / PR-1B)."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

import cktir.hierarchy_refactor as hr
from cktir.hierarchy_refactor import extract_hierarchy, suggest_hierarchy_plan
from cktir.hierarchy_types import HierarchyGroup, HierarchyPlan
from cktir.model import Design, Device, Module, Port
from cktir.svs import SvsResult, check_svs


def _mos(ref: str, kind: str, d: str, g: str, s: str, b: str | None = None, *, w: str = "1u", length: str = "0.18u", variant: str | None = None) -> Device:
    pins = {"D": d, "G": g, "S": s}
    if b is not None:
        pins["B"] = b
    return Device(
        ref=ref,
        kind=kind,
        variant=variant or f"sky130_fd_pr__{'pfet' if kind == 'pmos' else 'nfet'}_01v8",
        pins=pins,
        params={"W": w, "L": length},
    )


def _design(name: str, devices: list[Device], ports: tuple[str, ...]) -> Design:
    mod = Module(
        name=name,
        ports={p: Port(p, "inout", "power" if p in ("VDD", "VSS") else "signal") for p in ports},
        devices={d.ref: d for d in devices},
    )
    return Design(root=mod, modules={name: mod})


def test_extract_single_group_and_implicit_bulk_svs_pass() -> None:
    # Omit B pin to verify implicit bulk port derivation preserves SVS equivalence
    des = _design(
        "top",
        [
            _mos("MP1", "pmos", "MID", "IN", "VDD"),
            _mos("MN1", "nmos", "MID", "IN", "VSS"),
            _mos("MP2", "pmos", "OUT", "MID", "VDD"),
            _mos("MN2", "nmos", "OUT", "MID", "VSS"),
        ],
        ("IN", "OUT", "VDD", "VSS"),
    )
    snap = copy.deepcopy(des)
    plan = HierarchyPlan(
        root_module="top",
        groups=(HierarchyGroup("stage1", "inv_cell", ("MP1", "MN1"), "X1", ("IN", "MID", "NON_EXISTENT")),),
    )
    res = extract_hierarchy(des, plan, verify_svs=True)
    assert des == snap, "Input Design must never be mutated in place"
    assert res.svs_verified is True
    assert res.extracted_modules == ("inv_cell",)
    assert "X1" in res.design.root.instances
    assert set(res.design.root.devices) == {"MP2", "MN2"}
    assert list(res.design.modules["inv_cell"].ports)[:2] == ["IN", "MID"]
    assert any("NON_EXISTENT" in d for d in res.diagnostics)
    assert check_svs(des, res.design, allow_port_rename=False).equivalent


def test_extract_isomorphic_deduplication_with_renamed_ports() -> None:
    des = _design(
        "dual_inv",
        [
            _mos("MP_U", "pmos", "QU", "REF", "VDD", "VDD"),
            _mos("MN_U", "nmos", "QU", "REF", "VSS", "VSS"),
            _mos("MP_D", "pmos", "QD", "FB", "VDD", "VDD"),
            _mos("MN_D", "nmos", "QD", "FB", "VSS", "VSS"),
        ],
        ("REF", "FB", "QU", "QD", "VDD", "VSS"),
    )
    plan = HierarchyPlan(
        root_module="dual_inv",
        groups=(
            HierarchyGroup("up_cell", None, ("MP_U", "MN_U"), "Xup"),
            HierarchyGroup("dn_cell", None, ("MP_D", "MN_D"), "Xdn"),
        ),
        deduplicate_isomorphic=True,
    )
    res = extract_hierarchy(des, plan, verify_svs=True)
    assert res.svs_verified is True
    assert len(res.extracted_modules) == 1
    shared = res.extracted_modules[0]
    assert res.deduplicated_types == {shared: ("Xup", "Xdn")}
    assert res.design.root.devices == {}
    assert set(res.design.root.instances) == {"Xup", "Xdn"}
    assert check_svs(des, res.design, allow_port_rename=False).equivalent


def test_extract_does_not_deduplicate_different_variant_or_sizing() -> None:
    des = _design(
        "mismatch_cells",
        [
            _mos("MP1", "pmos", "Y1", "A1", "VDD", "VDD", w="1u"),
            _mos("MN1", "nmos", "Y1", "A1", "VSS", "VSS", w="0.5u"),
            _mos("MP2", "pmos", "Y2", "A2", "VDD", "VDD", w="2u"),
            _mos("MN2", "nmos", "Y2", "A2", "VSS", "VSS", w="0.5u"),
        ],
        ("A1", "A2", "Y1", "Y2", "VDD", "VSS"),
    )
    plan = HierarchyPlan(
        root_module="mismatch_cells",
        groups=(
            HierarchyGroup("c1", None, ("MP1", "MN1"), "X1"),
            HierarchyGroup("c2", None, ("MP2", "MN2"), "X2"),
        ),
        deduplicate_isomorphic=True,
    )
    res = extract_hierarchy(des, plan, verify_svs=True)
    assert len(res.extracted_modules) == 2
    assert res.deduplicated_types == {}

    forced = HierarchyPlan(
        root_module="mismatch_cells",
        groups=(
            HierarchyGroup("c1", "same_cell", ("MP1", "MN1"), "X1"),
            HierarchyGroup("c2", "same_cell", ("MP2", "MN2"), "X2"),
        ),
    )
    with pytest.raises(ValueError, match="not isomorphic|port alignment"):
        extract_hierarchy(des, forced)


def test_extract_svs_failure_raises_value_error(monkeypatch: pytest.MonkeyPatch) -> None:
    des = _design("top", [_mos("MP1", "pmos", "Y", "A", "VDD", "VDD"), _mos("MN1", "nmos", "Y", "A", "VSS", "VSS")], ("A", "Y", "VDD", "VSS"))
    plan = HierarchyPlan(root_module="top", groups=(HierarchyGroup("g1", "inv", ("MP1", "MN1")),))

    def _fake_svs(*_a: object, **_kw: object) -> SvsResult:
        return SvsResult(False, "MISMATCH", 2, 2, 4, 4, ["port mismatch"], {})

    monkeypatch.setattr(hr, "check_svs", _fake_svs)
    with pytest.raises(ValueError, match="failed SVS"):
        extract_hierarchy(des, plan, verify_svs=True)


def test_suggest_hierarchy_plan_and_pfd_5g_style_multi_block_refactor() -> None:
    devs: list[Device] = []
    groups: list[HierarchyGroup] = []
    ports: list[str] = ["REF", "FB", "UP", "DN", "VDD", "VSS"]

    # 2 identical half-cells (6 FETs each -> 12 FETs)
    for tag, clk, q in (("u", "REF", "QU"), ("d", "FB", "QD")):
        gdevs = [
            _mos(f"M{tag}1", "pmos", f"{tag}_n1", clk, "VDD", "VDD"),
            _mos(f"M{tag}2", "nmos", f"{tag}_n1", clk, "VSS", "VSS"),
            _mos(f"M{tag}3", "pmos", f"{tag}_n2", f"{tag}_n1", "VDD", "VDD"),
            _mos(f"M{tag}4", "nmos", f"{tag}_n2", f"{tag}_n1", "VSS", "VSS"),
            _mos(f"M{tag}5", "pmos", q, f"{tag}_n2", "VDD", "VDD"),
            _mos(f"M{tag}6", "nmos", q, f"{tag}_n2", "VSS", "VSS"),
        ]
        devs.extend(gdevs)
        groups.append(HierarchyGroup(f"half_{tag}", "pfd_halfcell", tuple(d.ref for d in gdevs), f"Xhalf_{tag}"))

    # 2 identical skew drivers (4 FETs each -> 8 FETs)
    for tag, inp, outp in (("u", "QU", "UP"), ("d", "QD", "DN")):
        gdevs = [
            _mos(f"D{tag}1", "pmos", f"drv_{tag}", inp, "VDD", "VDD", w="2u"),
            _mos(f"D{tag}2", "nmos", f"drv_{tag}", inp, "VSS", "VSS", w="1u"),
            _mos(f"D{tag}3", "pmos", outp, f"drv_{tag}", "VDD", "VDD", w="4u"),
            _mos(f"D{tag}4", "nmos", outp, f"drv_{tag}", "VSS", "VSS", w="2u"),
        ]
        devs.extend(gdevs)
        groups.append(HierarchyGroup(f"drv_{tag}", "pfd_skew_drv", tuple(d.ref for d in gdevs), f"Xdrv_{tag}"))

    # 3 identical delay stages (2 FETs each -> 6 FETs)
    for i in range(3):
        inp, outp = f"dly_{i}", f"dly_{i + 1}"
        if i == 0:
            ports.append(inp)
        if i == 2:
            ports.append(outp)
        gdevs = [
            _mos(f"S{i}P", "pmos", outp, inp, "VDD", "VDD", w="0.8u"),
            _mos(f"S{i}N", "nmos", outp, inp, "VSS", "VSS", w="0.4u"),
        ]
        devs.extend(gdevs)
        groups.append(HierarchyGroup(f"dly_{i}", "dly_stage", tuple(d.ref for d in gdevs), f"Xdly_{i}"))

    # 4 identical reset mux slices (2 FETs each -> 8 FETs)
    for i in range(4):
        sel, outp = f"sel_{i}", f"mux_{i}"
        ports.extend([sel, outp])
        gdevs = [
            _mos(f"X{i}P", "pmos", outp, sel, "VDD", "VDD", w="1.2u"),
            _mos(f"X{i}N", "nmos", outp, sel, "VSS", "VSS", w="0.6u"),
        ]
        devs.extend(gdevs)
        groups.append(HierarchyGroup(f"mux_{i}", "reset_mux_slice", tuple(d.ref for d in gdevs), f"Xmux_{i}"))

    des = _design("pfd_5g_synth", devs, tuple(dict.fromkeys(ports)))
    plan = HierarchyPlan(root_module="pfd_5g_synth", groups=tuple(groups), deduplicate_isomorphic=True)
    res = extract_hierarchy(des, plan, verify_svs=True)
    assert res.svs_verified is True
    assert len(res.design.root.devices) == 0
    assert len(res.design.root.instances) == 11
    assert set(res.extracted_modules) == {"pfd_halfcell", "pfd_skew_drv", "dly_stage", "reset_mux_slice"}
    assert {k: len(v) for k, v in res.deduplicated_types.items()} == {
        "pfd_halfcell": 2,
        "pfd_skew_drv": 2,
        "dly_stage": 3,
        "reset_mux_slice": 4,
    }
    assert max(len(res.design.modules[m].devices) for m in res.extracted_modules) <= 20

    # Auto-suggestion must also produce a valid SVS-equivalent plan without collapsing across rails
    suggested = suggest_hierarchy_plan(des, target_max_devices=12, min_group_size=2)
    assert len(suggested.groups) >= 4
    auto_res = extract_hierarchy(des, suggested, verify_svs=True)
    assert auto_res.svs_verified is True


def test_hierarchy_refactor_loc_quota() -> None:
    src = Path(__file__).resolve().parents[1] / "src" / "cktir" / "hierarchy_refactor.py"
    nb = sum(1 for ln in src.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
    assert nb <= 240, f"hierarchy_refactor.py non-blank LOC ({nb}) exceeds PR-1B quota of 240"
