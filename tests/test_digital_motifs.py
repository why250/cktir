"""Unit tests for custom-digital CMOS motif detection (Wave 1A / PR-1A)."""
from __future__ import annotations

from pathlib import Path

from cktir.model import Device, Module, Port
from cktir.motifs import detect_motifs


def _mos(ref: str, kind: str, d: str, g: str, s: str, b: str | None = None) -> Device:
    pins = {"D": d, "G": g, "S": s, "B": b or ("VDD" if kind == "pmos" else "VSS")}
    return Device(ref=ref, kind=kind, variant=f"sky130_fd_pr__{'pfet' if kind == 'pmos' else 'nfet'}_01v8", pins=pins)


def _mod(name: str, devices: list[Device], ports: tuple[str, ...] = ("VDD", "VSS")) -> Module:
    return Module(
        name=name,
        ports={p: Port(p, "inout", "power" if p in ("VDD", "VSS") else "signal") for p in ports},
        devices={d.ref: d for d in devices},
    )


def test_cmos_inverter_basic_and_non_rail_guard() -> None:
    inv = _mod("inv", [_mos("MP1", "pmos", "OUT", "IN", "VDD"), _mos("MN1", "nmos", "OUT", "IN", "VSS")], ("IN", "OUT", "VDD", "VSS"))
    motifs = detect_motifs(inv)
    invs = [m for m in motifs if m.kind == "cmos_inverter"]
    assert len(invs) == 1
    assert invs[0].devices == ("MP1", "MN1")
    assert invs[0].nets == {"in": "IN", "out": "OUT"}

    # Non-rail source must not be classified as cmos_inverter
    floating = _mod("flt", [_mos("MP1", "pmos", "OUT", "IN", "VDD"), _mos("MN1", "nmos", "OUT", "IN", "TAIL")], ("IN", "OUT", "TAIL", "VDD", "VSS"))
    assert [m for m in detect_motifs(floating) if m.kind == "cmos_inverter"] == []


def test_nand2_canonical_and_swapped_ds() -> None:
    for swap in (False, True):
        n1 = _mos("MN1", "nmos", "MID" if swap else "OUT", "A", "OUT" if swap else "MID")
        n2 = _mos("MN2", "nmos", "VSS" if swap else "MID", "B", "MID" if swap else "VSS")
        m = _mod("nand2", [_mos("MP1", "pmos", "OUT", "A", "VDD"), _mos("MP2", "pmos", "OUT", "B", "VDD"), n1, n2], ("A", "B", "OUT", "VDD", "VSS"))
        motifs = detect_motifs(m)
        nands = [x for x in motifs if x.kind == "nand2"]
        assert len(nands) == 1
        assert nands[0].devices == ("MP1", "MP2", "MN1", "MN2")
        assert nands[0].nets == {"a": "A", "b": "B", "out": "OUT"}
        assert [x for x in motifs if x.kind == "cmos_inverter"] == []


def test_nor2_canonical_and_swapped_ds() -> None:
    for swap in (False, True):
        p1 = _mos("MP1", "pmos", "MID" if swap else "OUT", "A", "OUT" if swap else "MID")
        p2 = _mos("MP2", "pmos", "VDD" if swap else "MID", "B", "MID" if swap else "VDD")
        m = _mod("nor2", [p1, p2, _mos("MN1", "nmos", "OUT", "A", "VSS"), _mos("MN2", "nmos", "OUT", "B", "VSS")], ("A", "B", "OUT", "VDD", "VSS"))
        motifs = detect_motifs(m)
        nors = [x for x in motifs if x.kind == "nor2"]
        assert len(nors) == 1
        assert nors[0].devices == ("MP1", "MP2", "MN1", "MN2")
        assert nors[0].nets == {"a": "A", "b": "B", "out": "OUT"}
        assert [x for x in motifs if x.kind == "cmos_inverter"] == []


def test_stacked_pull_network_pmos_and_nmos_chains() -> None:
    m = _mod(
        "stacks",
        [
            _mos("MN1", "nmos", "N1", "G1", "VSS"),
            _mos("MN2", "nmos", "N2", "G2", "N1"),
            _mos("MN3", "nmos", "OUTN", "G3", "N2"),
            _mos("MP1", "pmos", "P1", "H1", "VDD"),
            _mos("MP2", "pmos", "P2", "H2", "P1"),
            _mos("MP3", "pmos", "OUTP", "H3", "P2"),
        ],
        ("G1", "G2", "G3", "H1", "H2", "H3", "OUTN", "OUTP", "VDD", "VSS"),
    )
    stacks = [x for x in detect_motifs(m) if x.kind == "stacked_pull_network"]
    assert len(stacks) == 2
    by_rail = {x.nets["rail"]: x for x in stacks}
    assert by_rail["VSS"].devices == ("MN1", "MN2", "MN3")
    assert by_rail["VSS"].nets == {"out": "OUTN", "rail": "VSS"}
    assert by_rail["VDD"].devices == ("MP1", "MP2", "MP3")
    assert by_rail["VDD"].nets == {"out": "OUTP", "rail": "VDD"}


def test_analog_mirror_and_cascode_not_misclassified_as_inverter() -> None:
    m = _mod(
        "ota_out",
        [
            _mos("MP_REF", "pmos", "BIAS", "BIAS", "VDD"),
            _mos("MP_OUT", "pmos", "OUT", "BIAS", "VDD"),
            _mos("MN_OUT", "nmos", "OUT", "BIAS", "VSS"),
        ],
        ("BIAS", "OUT", "VDD", "VSS"),
    )
    motifs = detect_motifs(m)
    assert any(x.kind == "current_mirror" for x in motifs)
    assert [x for x in motifs if x.kind == "cmos_inverter"] == []


def test_tspc_pfd_substructure_motifs_and_loc_quota() -> None:
    m = _mod(
        "pfd_sub",
        [
            # Inverter 1 & 2
            _mos("MP_I1", "pmos", "QB", "Q", "VDD"),
            _mos("MN_I1", "nmos", "QB", "Q", "VSS"),
            _mos("MP_I2", "pmos", "OUT", "QB", "VDD"),
            _mos("MN_I2", "nmos", "OUT", "QB", "VSS"),
            # NAND2 reset detector
            _mos("MP_NA", "pmos", "RSTB", "QU", "VDD"),
            _mos("MP_NB", "pmos", "RSTB", "QD", "VDD"),
            _mos("MN_NA", "nmos", "RSTB", "QU", "NMID"),
            _mos("MN_NB", "nmos", "NMID", "QD", "VSS"),
            # Transmission gate
            _mos("MN_TG", "nmos", "T_OUT", "SEL", "T_IN"),
            _mos("MP_TG", "pmos", "T_OUT", "SELB", "T_IN"),
            # 3-FET TSPC evaluation pull-down stack
            _mos("MN_S1", "nmos", "SN1", "CLK", "VSS"),
            _mos("MN_S2", "nmos", "SN2", "D", "SN1"),
            _mos("MN_S3", "nmos", "EV", "RSTB", "SN2"),
        ],
        ("Q", "QB", "OUT", "QU", "QD", "RSTB", "T_IN", "T_OUT", "SEL", "SELB", "CLK", "D", "EV", "VDD", "VSS"),
    )
    motifs = detect_motifs(m)
    counts = {k: sum(1 for x in motifs if x.kind == k) for k in ("cmos_inverter", "nand2", "transmission_gate", "stacked_pull_network")}
    assert counts == {"cmos_inverter": 2, "nand2": 1, "transmission_gate": 1, "stacked_pull_network": 1}

    src = Path(__file__).resolve().parents[1] / "src" / "cktir" / "motifs.py"
    nb = sum(1 for ln in src.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
    assert nb <= 410, f"motifs.py non-blank LOC ({nb}) exceeds PR-1A quota (290 + 120 = 410)"
