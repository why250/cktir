"""Topology-based analog circuit motif recognizer for CktIR schematic compilation."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .model import Device, Module

_SUPPLY_NAMES = frozenset({"VDD", "AVDD", "DVDD", "VCC", "VP", "VPOS"})
_GROUND_NAMES = frozenset({"0", "GND", "AGND", "DGND", "VSS", "AVSS", "DVSS", "VEE", "VN"})


@dataclass(frozen=True)
class Motif:
    """Recognized analog circuit motif (e.g. diff_pair, current_mirror, tail_source, cascode)."""

    kind: str  # "diff_pair" | "current_mirror" | "tail_source" | "cascode"
    devices: tuple[str, ...]
    nets: dict[str, str] = field(default_factory=dict)


def classify_rails(module: Module) -> tuple[set[str], set[str]]:
    """Return (power_rails, ground_rails) net sets for a Module."""
    power: set[str] = set()
    ground: set[str] = set()

    for port in module.ports.values():
        up = port.name.upper()
        if port.category == "power":
            v_str = port.attrs.get("v", "")
            if v_str == "0" or up in _GROUND_NAMES:
                ground.add(port.name)
            else:
                power.add(port.name)
        elif up in _GROUND_NAMES:
            ground.add(port.name)
        elif up in _SUPPLY_NAMES:
            power.add(port.name)

    for dev in module.devices.values():
        for net in dev.pins.values():
            up = net.upper()
            if up in _GROUND_NAMES:
                ground.add(net)
            elif up in _SUPPLY_NAMES:
                power.add(net)

    return power, ground


def detect_motifs(module: Module) -> list[Motif]:
    """Detect analog motifs directly from module device connectivity."""
    power_rails, ground_rails = classify_rails(module)
    all_rails = power_rails | ground_rails
    motifs: list[Motif] = []
    used_diff: set[str] = set()
    used_mirror: set[str] = set()

    mosfets: list[Device] = [d for d in module.devices.values() if d.kind in ("nmos", "pmos")]

    # 1. Differential pairs: same kind, shared non-rail source (tail), distinct gates & drains
    by_kind_source: dict[tuple[str, str], list[Device]] = defaultdict(list)
    for dev in mosfets:
        src = dev.pins["S"]
        if src not in all_rails:
            by_kind_source[(dev.kind, src)].append(dev)

    tail_nets: dict[str, Motif] = {}
    for (_kind, tail_net), devs in by_kind_source.items():
        if len(devs) == 2:
            d1, d2 = devs[0], devs[1]
            if d1.pins["G"] != d2.pins["G"] and d1.pins["D"] != d2.pins["D"]:
                # Order left/right deterministically (prefer input_n/M1 on left, input_p/M2 on right)
                role1 = (d1.params.get("role") or "").lower()
                role2 = (d2.params.get("role") or "").lower()
                if "input_p" in role1 and "input_n" in role2:
                    d1, d2 = d2, d1
                m = Motif(
                    kind="diff_pair",
                    devices=(d1.ref, d2.ref),
                    nets={
                        "tail": tail_net,
                        "gate_l": d1.pins["G"],
                        "gate_r": d2.pins["G"],
                        "drain_l": d1.pins["D"],
                        "drain_r": d2.pins["D"],
                    },
                )
                motifs.append(m)
                used_diff.update((d1.ref, d2.ref))
                tail_nets[tail_net] = m

    # 2. Tail current sources feeding a differential pair's tail net
    for dev in module.devices.values():
        if dev.ref in used_diff:
            continue
        if dev.kind in ("nmos", "pmos") and dev.pins["D"] in tail_nets and dev.pins["S"] in all_rails:
            motifs.append(
                Motif(
                    kind="tail_source",
                    devices=(dev.ref,),
                    nets={"tail": dev.pins["D"], "rail": dev.pins["S"], "bias": dev.pins["G"]},
                )
            )
        elif dev.kind == "isrc" and (dev.pins["P"] in tail_nets or dev.pins["N"] in tail_nets):
            tnet = dev.pins["P"] if dev.pins["P"] in tail_nets else dev.pins["N"]
            rnet = dev.pins["N"] if tnet == dev.pins["P"] else dev.pins["P"]
            motifs.append(Motif(kind="tail_source", devices=(dev.ref,), nets={"tail": tnet, "rail": rnet}))

    # 3. Current mirrors: same kind, shared gate + shared source, at least one diode-connected (D == G)
    by_kind_gs: dict[tuple[str, str, str], list[Device]] = defaultdict(list)
    for dev in mosfets:
        if dev.ref in used_diff:
            continue
        by_kind_gs[(dev.kind, dev.pins["G"], dev.pins["S"])].append(dev)

    for (_kind, gate_net, src_net), devs in by_kind_gs.items():
        if len(devs) >= 2:
            diodes = [d for d in devs if d.pins["D"] == gate_net]
            if diodes:
                # Place diode-connected reference transistor first (left), mirror outputs after
                ordered = diodes + [d for d in devs if d not in diodes]
                motifs.append(
                    Motif(
                        kind="current_mirror",
                        devices=tuple(d.ref for d in ordered),
                        nets={"gate": gate_net, "source": src_net},
                    )
                )
                used_mirror.update(d.ref for d in ordered)

    # 4. Cascode stacks: same kind MOSFETs stacked (top.S == bot.D) where shared net is non-rail
    by_drain: dict[tuple[str, str], Device] = {}
    for dev in mosfets:
        if dev.pins["D"] not in all_rails:
            by_drain[(dev.kind, dev.pins["D"])] = dev
    for dev in mosfets:
        if dev.ref in used_diff or dev.ref in used_mirror:
            continue
        bot = by_drain.get((dev.kind, dev.pins["S"]))
        if bot is not None and bot.ref != dev.ref and bot.ref not in used_diff:
            motifs.append(
                Motif(
                    kind="cascode",
                    devices=(bot.ref, dev.ref),
                    nets={"mid": dev.pins["S"]},
                )
            )

    return motifs
