"""Motif-preserving hierarchical partitioning for flat SPICE CktIR modules."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .fmt import format_ckt_dict
from .motifs import detect_motifs
from .parser import parse_design_dict


@dataclass(frozen=True)
class PartitionReport:
    """Summary of flat-SPICE-to-hierarchical module decomposition."""

    top_module: str
    total_devices: int
    num_blocks: int
    max_block_size: int
    cut_nets: int
    block_sizes: dict[str, int]
    super_node_count: int = 0
    split_motif_count: int = 0
    diagnostics: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "top_module": self.top_module,
            "total_devices": self.total_devices,
            "num_blocks": self.num_blocks,
            "max_block_size": self.max_block_size,
            "cut_nets": self.cut_nets,
            "block_sizes": dict(self.block_sizes),
            "super_node_count": self.super_node_count,
            "split_motif_count": self.split_motif_count,
            "diagnostics": list(self.diagnostics),
        }


_ATOMIC_MOTIF_PRIORITY: tuple[str, ...] = (
    "cross_coupled_pair",
    "diff_pair",
    "transmission_gate",
    "current_mirror",
    "cascode",
)


def _extract_device_nets(decl: str) -> list[str]:
    """Extract net tokens from a CktIR device declaration string '<kind> (<nets>) ...'."""
    m = re.search(r"\(([^)]*)\)", str(decl))
    if not m:
        return []
    nets: list[str] = []
    for tok in re.split(r"[\s,]+", m.group(1).strip()):
        t = tok.strip()
        if not t:
            continue
        if "=" in t:
            t = t.split("=", 1)[1].strip()
        if t:
            nets.append(t)
    return nets


def _extract_match_groups(mod_doc: Mapping[str, Any], valid_refs: set[str]) -> list[tuple[str, ...]]:
    """Extract explicit device matching groups from constraints.match."""
    constraints = mod_doc.get("constraints")
    if not isinstance(constraints, Mapping):
        return []
    raw_match = constraints.get("match")
    if not isinstance(raw_match, list):
        return []
    groups: list[tuple[str, ...]] = []
    for item in raw_match:
        refs_raw: list[Any] | None = None
        if isinstance(item, (list, tuple)):
            refs_raw = list(item)
        elif isinstance(item, Mapping) and isinstance(item.get("devices"), (list, tuple)):
            refs_raw = list(item["devices"])
        if not refs_raw:
            continue
        cleaned = tuple(dict.fromkeys(str(r).strip() for r in refs_raw if str(r).strip() in valid_refs))
        if len(cleaned) >= 2:
            groups.append(cleaned)
    return groups


def _collect_motif_groups(
    mod_doc: Mapping[str, Any],
    valid_refs: set[str],
) -> tuple[list[tuple[str, ...]], list[tuple[str, ...]], list[tuple[str, tuple[str, ...]]]]:
    """Return (match_groups, atomic_motif_groups, tail_links) for a flat CktIR module dict."""
    match_groups = _extract_match_groups(mod_doc, valid_refs)
    atomic_by_kind: dict[str, list[tuple[str, ...]]] = {k: [] for k in _ATOMIC_MOTIF_PRIORITY}
    diff_by_tail: dict[str, tuple[str, ...]] = {}
    tail_links: list[tuple[str, tuple[str, ...]]] = []

    try:
        design = parse_design_dict(mod_doc, resolve_imports=False)
        detected = detect_motifs(design.root)
    except Exception:
        detected = []

    for motif in detected:
        refs = tuple(r for r in motif.devices if r in valid_refs)
        if motif.kind in atomic_by_kind and len(refs) >= 2:
            atomic_by_kind[motif.kind].append(refs)
            if motif.kind == "diff_pair":
                tail_net = motif.nets.get("tail", "")
                if tail_net:
                    diff_by_tail[tail_net] = refs

    for motif in detected:
        if motif.kind == "tail_source" and motif.devices:
            tail_ref = motif.devices[0]
            tail_net = motif.nets.get("tail", "")
            dp_refs = diff_by_tail.get(tail_net)
            if tail_ref in valid_refs and dp_refs:
                tail_links.append((tail_ref, dp_refs))

    atomic_groups: list[tuple[str, ...]] = []
    for kind in _ATOMIC_MOTIF_PRIORITY:
        atomic_groups.extend(atomic_by_kind[kind])

    return match_groups, atomic_groups, tail_links


class _UnionFind:
    """Deterministic Union-Find keyed by device reference."""

    def __init__(self, items: list[str]) -> None:
        self.parent: dict[str, str] = {x: x for x in items}
        self.size: dict[str, int] = {x: 1 for x in items}

    def find(self, x: str) -> str:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a: str, b: str) -> str:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra
        # Deterministic canonical root: lexicographically smaller ref
        if rb < ra:
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.size[ra] += self.size[rb]
        return ra


def _build_super_nodes(
    device_refs: list[str],
    match_groups: list[tuple[str, ...]],
    atomic_motif_groups: list[tuple[str, ...]],
    tail_links: list[tuple[str, tuple[str, ...]]],
    *,
    max_devices_per_block: int,
    preserve_motifs: bool,
) -> tuple[dict[str, tuple[str, ...]], dict[str, str], int]:
    """Contract motifs and match groups into atomic super-nodes via Union-Find.

    Returns (super_nodes_map, dev_to_sn, multi_device_super_node_count).
    """
    if not preserve_motifs:
        sn_map = {ref: (ref,) for ref in device_refs}
        dev_to_sn = {ref: ref for ref in device_refs}
        return sn_map, dev_to_sn, 0

    uf = _UnionFind(device_refs)
    # 1. Highest priority: explicit constraints.match groups (always kept atomic)
    for grp in match_groups:
        head = grp[0]
        for ref in grp[1:]:
            uf.union(head, ref)

    # 2. Structural analog motifs in deterministic priority order
    for grp in atomic_motif_groups:
        head = grp[0]
        for ref in grp[1:]:
            uf.union(head, ref)

    # 3. Link tail current sources to their differential pairs if combined component stays within cap
    for tail_ref, dp_refs in tail_links:
        r_tail = uf.find(tail_ref)
        r_dp = uf.find(dp_refs[0])
        if r_tail != r_dp and (uf.size[r_tail] + uf.size[r_dp]) <= max_devices_per_block:
            uf.union(r_tail, r_dp)

    grouped: dict[str, list[str]] = {}
    for ref in sorted(device_refs):
        root = uf.find(ref)
        grouped.setdefault(root, []).append(ref)

    sn_map: dict[str, tuple[str, ...]] = {}
    dev_to_sn: dict[str, str] = {}
    multi_count = 0
    for root in sorted(grouped.keys()):
        members = tuple(sorted(grouped[root]))
        sn_id = members[0]
        sn_map[sn_id] = members
        if len(members) > 1:
            multi_count += 1
        for ref in members:
            dev_to_sn[ref] = sn_id

    return sn_map, dev_to_sn, multi_count


def decompose_flat_spice_module(
    mod_doc: dict[str, Any],
    *,
    max_devices_per_block: int = 40,
    supply_nets: tuple[str, ...] = ("VDD", "VSS", "GND", "0", "AVDD", "AVSS", "DVDD", "DVSS", "VPWR", "VGND"),
    preserve_motifs: bool = True,
) -> tuple[dict[str, dict[str, Any]], PartitionReport]:
    """Partition a large flat CktIR module into hierarchical sub-blocks with automatic boundary ports."""
    top_name = str(mod_doc.get("module") or "IMPORTED_TOP").strip()
    devices: dict[str, str] = dict(mod_doc.get("devices") or {})
    if max_devices_per_block < 1:
        raise ValueError("max_devices_per_block must be >= 1.")

    valid_refs = set(devices.keys())
    match_groups, atomic_motif_groups, tail_links = _collect_motif_groups(mod_doc, valid_refs)
    tracked_groups = match_groups + atomic_motif_groups

    if len(devices) <= max_devices_per_block:
        _, _, sn_count = _build_super_nodes(
            list(devices.keys()),
            match_groups,
            atomic_motif_groups,
            tail_links,
            max_devices_per_block=max_devices_per_block,
            preserve_motifs=preserve_motifs,
        )
        rep = PartitionReport(
            top_module=top_name,
            total_devices=len(devices),
            num_blocks=1 if devices else 0,
            max_block_size=len(devices),
            cut_nets=0,
            block_sizes={top_name: len(devices)} if devices else {},
            super_node_count=sn_count,
            split_motif_count=0,
            diagnostics=(),
        )
        return {top_name: format_ckt_dict(dict(mod_doc), normalize_numbers=True)}, rep

    supply_upper = {s.upper() for s in supply_nets}
    dev_nets: dict[str, list[str]] = {ref: _extract_device_nets(decl) for ref, decl in devices.items()}
    net_to_devs: dict[str, list[str]] = {}
    for ref, nets in dev_nets.items():
        for net in set(nets):
            net_to_devs.setdefault(net, []).append(ref)

    super_nodes, dev_to_sn, sn_count = _build_super_nodes(
        list(devices.keys()),
        match_groups,
        atomic_motif_groups,
        tail_links,
        max_devices_per_block=max_devices_per_block,
        preserve_motifs=preserve_motifs,
    )

    # Build sparse inverse-degree weighted adjacency over super-nodes (skip supplies & high-fanout buses)
    sn_adj: dict[str, dict[str, float]] = {sn_id: {} for sn_id in super_nodes}
    for net, refs in net_to_devs.items():
        if net.upper() in supply_upper:
            continue
        sn_set = sorted({dev_to_sn[r] for r in refs})
        deg = len(sn_set)
        if deg < 2 or deg > 24:
            continue
        w = 1.0 / (deg - 1)
        for i in range(deg):
            u = sn_set[i]
            au = sn_adj[u]
            for j in range(i + 1, deg):
                v = sn_set[j]
                au[v] = au.get(v, 0.0) + w
                sn_adj[v][u] = sn_adj[v].get(u, 0.0) + w

    # Deterministic affinity-guided greedy clustering over atomic super-nodes
    unassigned = set(super_nodes.keys())
    clusters: list[list[str]] = []
    diagnostics: list[str] = []

    # Handle any single oversized super-node intact rather than tearing a matched pair/motif
    for sn_id in sorted(super_nodes.keys()):
        members = super_nodes[sn_id]
        if len(members) > max_devices_per_block:
            unassigned.remove(sn_id)
            clusters.append(list(members))
            preview = ", ".join(members[:4]) + ("..." if len(members) > 4 else "")
            diagnostics.append(
                f"OVERSIZED_SUPER_NODE: super-node ({len(members)} devices: {preview}) "
                f"exceeds max_devices_per_block={max_devices_per_block}; kept intact to preserve motif/match integrity."
            )

    for seed in sorted(super_nodes.keys()):
        if seed not in unassigned:
            continue
        cluster = list(super_nodes[seed])
        unassigned.remove(seed)
        frontier: dict[str, float] = {}
        for nb, w in sn_adj[seed].items():
            if nb in unassigned:
                frontier[nb] = frontier.get(nb, 0.0) + w
        while len(cluster) < max_devices_per_block and frontier:
            remaining_cap = max_devices_per_block - len(cluster)
            fitting = [
                nb
                for nb in frontier
                if nb in unassigned and len(super_nodes[nb]) <= remaining_cap
            ]
            if not fitting:
                break
            best_nb = min(fitting, key=lambda r: (-frontier[r], r))
            del frontier[best_nb]
            if best_nb not in unassigned:
                continue
            cluster.extend(super_nodes[best_nb])
            unassigned.remove(best_nb)
            for nb, w in sn_adj[best_nb].items():
                if nb in unassigned:
                    frontier[nb] = frontier.get(nb, 0.0) + w
        clusters.append(cluster)

    top_ports = dict(mod_doc.get("ports") or {})
    top_port_names = set(top_ports.keys())
    dev_to_cluster: dict[str, int] = {
        ref: cid for cid, cl in enumerate(clusters) for ref in cl
    }

    split_motif_count = 0
    for grp in tracked_groups:
        owners = {dev_to_cluster[r] for r in grp if r in dev_to_cluster}
        if len(owners) > 1:
            split_motif_count += 1

    modules: dict[str, dict[str, Any]] = {}
    imports: dict[str, str] = {}
    instances: dict[str, str] = {}
    block_sizes: dict[str, int] = {}
    cut_net_set: set[str] = set()

    for cid, cl in enumerate(clusters):
        blk_name = f"{top_name}_BLK_{cid:02d}"
        cl_set = set(cl)
        blk_devs = {ref: devices[ref] for ref in sorted(cl)}
        blk_nets: set[str] = set()
        for ref in cl:
            blk_nets.update(dev_nets[ref])

        blk_ports: dict[str, str] = {}
        for net in sorted(blk_nets):
            owners = {dev_to_cluster[r] for r in net_to_devs.get(net, ())}
            is_boundary = (
                len(owners) > 1
                or net in top_port_names
                or net.upper() in supply_upper
            )
            if is_boundary:
                blk_ports[net] = str(top_ports.get(net, "inout"))
                if len(owners) > 1:
                    cut_net_set.add(net)

        blk_doc: dict[str, Any] = {
            "$schema": str(mod_doc.get("$schema") or "cktir/v0.2"),
            "module": blk_name,
            "kind": "module",
            "ports": blk_ports,
            "devices": blk_devs,
        }
        blk_matches = [list(grp) for grp in match_groups if all(r in cl_set for r in grp)]
        if blk_matches:
            blk_doc["constraints"] = {"match": blk_matches}
        modules[blk_name] = format_ckt_dict(blk_doc, normalize_numbers=True)
        imports[blk_name] = f"./{blk_name.lower()}.ckt.json"
        bindings = " ".join(f"{pn}={pn}" for pn in sorted(blk_ports))
        instances[f"XBLK_{cid:02d}"] = f"{blk_name} ({bindings})"
        block_sizes[blk_name] = len(cl)

    new_top: dict[str, Any] = {
        "$schema": str(mod_doc.get("$schema") or "cktir/v0.2"),
        "module": top_name,
        "kind": str(mod_doc.get("kind") or "module"),
    }
    if mod_doc.get("desc"):
        new_top["desc"] = mod_doc["desc"]
    if mod_doc.get("params"):
        new_top["params"] = dict(mod_doc["params"])
    if top_ports:
        new_top["ports"] = top_ports
    new_top["imports"] = imports
    new_top["instances"] = instances
    if mod_doc.get("sim"):
        new_top["sim"] = dict(mod_doc["sim"])
    modules[top_name] = format_ckt_dict(new_top, normalize_numbers=True)

    rep = PartitionReport(
        top_module=top_name,
        total_devices=len(devices),
        num_blocks=len(clusters),
        max_block_size=max(len(c) for c in clusters),
        cut_nets=len(cut_net_set),
        block_sizes=block_sizes,
        super_node_count=sn_count,
        split_motif_count=split_motif_count,
        diagnostics=tuple(diagnostics),
    )
    return modules, rep
