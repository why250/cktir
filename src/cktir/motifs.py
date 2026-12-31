"""Topology-based analog circuit motif recognizer for CktIR."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .model import Device, Module

_SUPPLY_NAMES = frozenset({"VDD", "AVDD", "DVDD", "VCC", "VP", "VPOS"})
_GROUND_NAMES = frozenset({"0", "GND", "AGND", "DGND", "VSS", "AVSS", "DVSS", "VEE", "VN"})


@dataclass(frozen=True)
class Motif:
    """Recognized analog circuit motif (e.g. diff_pair, current_mirror, cross_coupled_pair, cascode)."""

    kind: str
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
    used_xcoupled: set[str] = set()
    used_tgate: set[str] = set()

    mosfets: list[Device] = [d for d in module.devices.values() if d.kind in ("nmos", "pmos")]

    # 1. Cross-coupled regenerative pairs: same kind, D1 == G2 and D2 == G1 (distinct from self-diode)
    # Indexed by (kind, D, G) for O(N) scalability on thousand-device netlists.
    by_kind_dg: dict[tuple[str, str, str], list[Device]] = defaultdict(list)
    for d in mosfets:
        dd, dg = d.pins["D"], d.pins["G"]
        if dd != dg and dd not in all_rails and dg not in all_rails:
            by_kind_dg[(d.kind, dd, dg)].append(d)

    for d1 in mosfets:
        if d1.ref in used_xcoupled:
            continue
        d1_d, d1_g = d1.pins["D"], d1.pins["G"]
        if d1_d == d1_g or d1_d in all_rails or d1_g in all_rails:
            continue
        for d2 in by_kind_dg.get((d1.kind, d1_g, d1_d), ()):
            if d2.ref == d1.ref or d2.ref in used_xcoupled:
                continue
            motifs.append(
                Motif(
                    kind="cross_coupled_pair",
                    devices=(d1.ref, d2.ref),
                    nets={"node_l": d1_d, "node_r": d1_g, "src_l": d1.pins["S"], "src_r": d2.pins["S"]},
                )
            )
            used_xcoupled.update((d1.ref, d2.ref))
            break

    # 2. Differential pairs: same kind, shared non-rail source (tail), distinct gates & drains
    by_kind_source: dict[tuple[str, str], list[Device]] = defaultdict(list)
    for dev in mosfets:
        if dev.ref in used_xcoupled:
            continue
        src = dev.pins["S"]
        if src not in all_rails:
            by_kind_source[(dev.kind, src)].append(dev)

    tail_nets: dict[str, Motif] = {}
    for (_kind, tail_net), devs in by_kind_source.items():
        if len(devs) == 2:
            d1, d2 = devs[0], devs[1]
            if d1.pins["G"] != d2.pins["G"] and d1.pins["D"] != d2.pins["D"]:
                role1 = (d1.params.get("role") or "").lower()
                role2 = (d2.params.get("role") or "").lower()
                if "input_p" in role1 and "input_n" in role2:
                    d1, d2 = d2, d1
                m = Motif(
                    kind="diff_pair",
                    devices=(d1.ref, d2.ref),
                    nets={
                        "tail": tail_net, "gate_l": d1.pins["G"], "gate_r": d2.pins["G"], "drain_l": d1.pins["D"],
                        "drain_r": d2.pins["D"],
                    },
                )
                motifs.append(m)
                used_diff.update((d1.ref, d2.ref))
                tail_nets[tail_net] = m

    # 3. Tail current sources feeding a differential pair's tail net
    for dev in module.devices.values():
        if dev.ref in used_diff or dev.ref in used_xcoupled:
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

    # 4. Current mirrors: same kind, shared gate + shared source, at least one diode-connected (D == G)
    by_kind_gs: dict[tuple[str, str, str], list[Device]] = defaultdict(list)
    for dev in mosfets:
        if dev.ref in used_diff or dev.ref in used_xcoupled:
            continue
        by_kind_gs[(dev.kind, dev.pins["G"], dev.pins["S"])].append(dev)

    for (_kind, gate_net, src_net), devs in by_kind_gs.items():
        if len(devs) >= 2:
            diodes = [d for d in devs if d.pins["D"] == gate_net]
            if diodes:
                ordered = diodes + [d for d in devs if d not in diodes]
                motifs.append(
                    Motif(
                        kind="current_mirror",
                        devices=tuple(d.ref for d in ordered),
                        nets={"gate": gate_net, "source": src_net},
                    )
                )
                used_mirror.update(d.ref for d in ordered)

    # 5. Transmission gates: complementary NMOS + PMOS sharing both D and S (O(N) indexed by {D, S})
    used_before_tgate = used_diff | used_mirror | used_xcoupled
    nmos_list = [d for d in mosfets if d.kind == "nmos" and d.ref not in used_before_tgate]
    pmos_by_ds: dict[frozenset[str], list[Device]] = defaultdict(list)
    for dp in mosfets:
        if dp.kind != "pmos" or dp.ref in used_before_tgate:
            continue
        pair_p = frozenset((dp.pins["D"], dp.pins["S"]))
        if not (pair_p & all_rails):
            pmos_by_ds[pair_p].append(dp)
    for dn in nmos_list:
        pair_n = frozenset((dn.pins["D"], dn.pins["S"]))
        if pair_n & all_rails:
            continue
        for dp in pmos_by_ds.get(pair_n, ()):
            if dp.ref in used_tgate or dn.pins["G"] == dp.pins["G"]:
                continue
            ports = sorted(pair_n)
            motifs.append(
                Motif(
                    kind="transmission_gate",
                    devices=(dn.ref, dp.ref),
                    nets={"a": ports[0], "b": ports[-1], "gn": dn.pins["G"], "gp": dp.pins["G"]},
                )
            )
            used_tgate.update((dn.ref, dp.ref))
            break

    # 6. Cascode stacks: same kind MOSFETs stacked (top.S == bot.D) where shared net is non-rail
    by_drain: dict[tuple[str, str], Device] = {}
    for dev in mosfets:
        if dev.pins["D"] not in all_rails:
            by_drain[(dev.kind, dev.pins["D"])] = dev
    used_cascode: set[str] = set()
    for dev in mosfets:
        if dev.ref in used_diff | used_mirror | used_xcoupled | used_tgate:
            continue
        bot = by_drain.get((dev.kind, dev.pins["S"]))
        if bot is not None and bot.ref != dev.ref and bot.ref not in used_diff | used_xcoupled:
            motifs.append(Motif(kind="cascode", devices=(bot.ref, dev.ref), nets={"mid": dev.pins["S"]},))
            used_cascode.update((bot.ref, dev.ref))

    # 7. Resistor ladders: 2+ series resistors sharing an internal non-rail node
    resistors = [d for d in module.devices.values() if d.kind == "res"]
    res_by_net: dict[str, list[Device]] = defaultdict(list)
    for r in resistors:
        for pnet in (r.pins.get("P", ""), r.pins.get("N", "")):
            if pnet and pnet not in all_rails:
                res_by_net[pnet].append(r)
    used_res: set[str] = set()
    for mid_net, rlist in res_by_net.items():
        if len(rlist) == 2 and not any(r.ref in used_res for r in rlist):
            motifs.append(Motif(kind="resistor_ladder", devices=(rlist[0].ref, rlist[1].ref), nets={"tap": mid_net},))
            used_res.update(r.ref for r in rlist)

    used_analog = used_diff | used_xcoupled | used_mirror | used_tgate
    motifs.extend(_detect_digital_motifs(mosfets, power_rails, ground_rails, all_rails, used_analog, used_cascode))
    return motifs





def _series_other(dev: Device, net: str) -> str | None:
    d, s = dev.pins["D"], dev.pins["S"]
    return s if net == d else (d if net == s else None)


def _rail_to_out(dev: Device, rails: set[str], all_rails: set[str]) -> tuple[str, str] | None:
    d, s = dev.pins["D"], dev.pins["S"]
    if s in rails and d not in all_rails:
        return d, s
    if d in rails and s not in all_rails:
        return s, d
    return None


def _detect_digital_motifs(
    mosfets: list[Device],
    power_rails: set[str],
    ground_rails: set[str],
    all_rails: set[str],
    used_analog: set[str],
    used_cascode: set[str],
) -> list[Motif]:
    """Detect custom-digital CMOS primitives: nand2, nor2, cmos_inverter, stacked_pull_network."""
    out: list[Motif] = []
    used: set[str] = set()
    ch_by_net: dict[tuple[str, str], list[Device]] = defaultdict(list)
    par_p: dict[str, list[Device]] = defaultdict(list)
    par_n: dict[str, list[Device]] = defaultdict(list)
    for dev in mosfets:
        if dev.ref in used_analog:
            continue
        for net in (dev.pins["D"], dev.pins["S"]):
            ch_by_net[(dev.kind, net)].append(dev)
        if dev.kind == "pmos":
            ro = _rail_to_out(dev, power_rails, all_rails)
            if ro is not None:
                par_p[ro[0]].append(dev)
        elif dev.kind == "nmos":
            ro = _rail_to_out(dev, ground_rails, all_rails)
            if ro is not None:
                par_n[ro[0]].append(dev)

    def _series_pair(kind: str, out_net: str, end_rails: set[str], gates: set[str]) -> tuple[Device, Device] | None:
        for d1 in ch_by_net.get((kind, out_net), ()):
            if d1.ref in used or d1.pins["G"] not in gates:
                continue
            mid = _series_other(d1, out_net)
            if not mid or mid in all_rails or len(ch_by_net[(kind, mid)]) != 2:
                continue
            d2 = next((c for c in ch_by_net[(kind, mid)] if c.ref != d1.ref), None)
            if d2 is None or d2.ref in used or {d1.pins["G"], d2.pins["G"]} != gates:
                continue
            end = _series_other(d2, mid)
            if end in end_rails:
                return d1, d2
        return None

    # 8. Static CMOS NAND2 (parallel PMOS to VDD + series NMOS to VSS)
    for out_net, plist in par_p.items():
        avail = [d for d in plist if d.ref not in used]
        if len(avail) != 2 or avail[0].pins["G"] == avail[1].pins["G"]:
            continue
        gates = {avail[0].pins["G"], avail[1].pins["G"]}
        pair = _series_pair("nmos", out_net, ground_rails, gates)
        if pair is not None:
            ga, gb = sorted(gates)
            out.append(Motif("nand2", (avail[0].ref, avail[1].ref, pair[0].ref, pair[1].ref), {"a": ga, "b": gb, "out": out_net}))
            used.update((avail[0].ref, avail[1].ref, pair[0].ref, pair[1].ref))

    # 9. Static CMOS NOR2 (series PMOS to VDD + parallel NMOS to VSS)
    for out_net, nlist in par_n.items():
        avail = [d for d in nlist if d.ref not in used]
        if len(avail) != 2 or avail[0].pins["G"] == avail[1].pins["G"]:
            continue
        gates = {avail[0].pins["G"], avail[1].pins["G"]}
        pair = _series_pair("pmos", out_net, power_rails, gates)
        if pair is not None:
            ga, gb = sorted(gates)
            out.append(Motif("nor2", (pair[0].ref, pair[1].ref, avail[0].ref, avail[1].ref), {"a": ga, "b": gb, "out": out_net}))
            used.update((pair[0].ref, pair[1].ref, avail[0].ref, avail[1].ref))

    # 10. Static CMOS inverter (shared gate & non-rail drain, rail-tied sources, excluding cascode/analog)
    used_inv = used_analog | used | used_cascode
    pmos_by_gd: dict[tuple[str, str], list[Device]] = defaultdict(list)
    for dev in mosfets:
        if dev.kind == "pmos" and dev.ref not in used_inv:
            ro = _rail_to_out(dev, power_rails, all_rails)
            if ro is not None:
                pmos_by_gd[(dev.pins["G"], ro[0])].append(dev)
    for dev in mosfets:
        if dev.kind != "nmos" or dev.ref in used_inv:
            continue
        ro = _rail_to_out(dev, ground_rails, all_rails)
        if ro is None:
            continue
        key = (dev.pins["G"], ro[0])
        pm = next((c for c in pmos_by_gd.get(key, ()) if c.ref not in used_inv), None)
        if pm is not None:
            out.append(Motif("cmos_inverter", (pm.ref, dev.ref), {"in": key[0], "out": key[1]}))
            used.update((pm.ref, dev.ref))
            used_inv.update((pm.ref, dev.ref))

    # 11. Stacked pull-up / pull-down networks (>= 3 series FETs tied to a rail)
    for kind, end_rails in (("pmos", power_rails), ("nmos", ground_rails)):
        for dev in mosfets:
            if dev.kind != kind or dev.ref in used_analog or dev.ref in used:
                continue
            ro = _rail_to_out(dev, end_rails, all_rails)
            if ro is None:
                continue
            nxt, rail_net = ro
            chain, seen_refs, seen_nets = [dev], {dev.ref}, {rail_net, nxt}
            while nxt not in all_rails and len(ch_by_net[(kind, nxt)]) == 2:
                cand = next((c for c in ch_by_net[(kind, nxt)] if c.ref not in seen_refs), None)
                if cand is None or cand.ref in used:
                    break
                after = _series_other(cand, nxt)
                if not after or after in seen_nets:
                    break
                chain.append(cand)
                seen_refs.add(cand.ref)
                seen_nets.add(after)
                nxt = after
            if len(chain) >= 3 and nxt not in all_rails:
                out.append(Motif("stacked_pull_network", tuple(d.ref for d in chain), {"out": nxt, "rail": rail_net}))
                used.update(seen_refs)

    return out


def find_symmetry_safe_feedback_nets(
    module: Module, motifs: list[Motif], power_rails: set[str], ground_rails: set[str],
) -> set[str]:
    """Identify feedback nets via Tarjan SCC while keeping symmetric motifs atomic.

    Symmetric motifs (diff_pair, current_mirror, cross_coupled_pair) are contracted
    into single super-nodes so feedback cuts never split a matched pair.
    """
    all_rails = power_rails | ground_rails
    # Map each device ref to its atomic super-node ID
    dev_to_node: dict[str, str] = {}
    protected_internal_nets: set[str] = set()
    for idx, m in enumerate(motifs):
        if m.kind in ("diff_pair", "current_mirror", "cross_coupled_pair"):
            sn = f"__motif_{idx}_{m.kind}"
            for ref in m.devices:
                dev_to_node[ref] = sn
            if m.kind == "cross_coupled_pair":
                for ref in m.devices:
                    d = module.devices.get(ref)
                    if d:
                        for pn in ("D", "G"):
                            net = d.pins.get(pn, "")
                            if net and net not in all_rails:
                                protected_internal_nets.add(net)
    for ref in module.devices:
        dev_to_node.setdefault(ref, ref)
    for iname in module.instances:
        dev_to_node[f"inst:{iname}"] = f"inst:{iname}"

    # Build directed signal edges: driver(D/C/out) -> receiver(G/B/in) plus passive bridges
    net_drivers: dict[str, set[str]] = defaultdict(set)
    net_receivers: dict[str, set[str]] = defaultdict(set)
    for ref, dev in module.devices.items():
        node = dev_to_node[ref]
        if dev.kind in ("nmos", "pmos"):
            d_net = dev.pins.get("D", "")
            g_net = dev.pins.get("G", "")
            if d_net and d_net not in all_rails:
                net_drivers[d_net].add(node)
            if g_net and g_net not in all_rails:
                net_receivers[g_net].add(node)
        elif dev.kind in ("npn", "pnp"):
            c_net = dev.pins.get("C", "")
            b_net = dev.pins.get("B", "")
            if c_net and c_net not in all_rails:
                net_drivers[c_net].add(node)
            if b_net and b_net not in all_rails:
                net_receivers[b_net].add(node)
        elif dev.kind in ("res", "cap", "ind"):
            p_net, n_net = dev.pins.get("P", ""), dev.pins.get("N", "")
            if p_net and n_net and p_net not in all_rails and n_net not in all_rails:
                net_drivers[p_net].add(node)
                net_receivers[p_net].add(node)
                net_drivers[n_net].add(node)
                net_receivers[n_net].add(node)
    for iname, inst in module.instances.items():
        node = f"inst:{iname}"
        for net in inst.pin_bindings.values():
            if net and net not in all_rails:
                net_drivers[net].add(node)
                net_receivers[net].add(node)

    adj: dict[str, set[str]] = defaultdict(set)
    edge_nets: dict[tuple[str, str], set[str]] = defaultdict(set)
    all_nodes: set[str] = set(dev_to_node.values())
    for net, drivers in net_drivers.items():
        receivers = net_receivers.get(net, set())
        for u in drivers:
            for v in receivers:
                if u != v:
                    adj[u].add(v)
                    edge_nets[(u, v)].add(net)

    # Tarjan's SCC algorithm
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    sccs: list[set[str]] = []

    def _strongconnect(v: str) -> None:
        nonlocal index_counter
        indices[v] = index_counter
        lowlink[v] = index_counter
        index_counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(adj.get(v, ())):
            if w not in indices:
                _strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            comp: set[str] = set()
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.add(w)
                if w == v:
                    break
            if len(comp) >= 2:
                sccs.append(comp)

    for node in sorted(all_nodes):
        if node not in indices:
            _strongconnect(node)

    out_ports = {p.name for p in module.ports.values() if p.direction == "out" and p.name not in all_rails}
    feedback_nets: set[str] = set()
    for comp in sccs:
        for u in comp:
            for v in adj.get(u, ()):
                if v in comp:
                    for net in edge_nets.get((u, v), ()):
                        if net in protected_internal_nets:
                            continue
                        if net in out_ports or (net in net_drivers and net in net_receivers):
                            feedback_nets.add(net)
    return feedback_nets
