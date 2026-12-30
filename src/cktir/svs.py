"""1-WL + Individualization-Refinement bipartite graph isomorphism SVS verifier."""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .expr import eval_param_expr, resolve_module_params
from .index import compute_design_merkle_hashes
from .model import Design, Device, Module

_SYMMETRIC_2TERM_KINDS = frozenset({"res", "cap", "ind"})
_IGNORED_SVS_PARAMS = frozenset({"role"})


@dataclass(frozen=True)
class FlatDevice:
    """Flattened primitive device with resolved numerical/canonical parameters."""

    uid: str
    kind: str
    pins: dict[str, str]  # canonical pin -> flat net name
    signature: tuple[tuple[str, str], ...]


@dataclass
class SvsResult:
    """Outcome of a 1-WL + Individualization-Refinement SVS equivalence check."""

    equivalent: bool
    summary: str
    device_count_a: int
    device_count_b: int
    net_count_a: int
    net_count_b: int
    mismatches: list[str] = field(default_factory=list)
    port_mapping: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "equivalent": self.equivalent, "summary": self.summary, "device_count_a": self.device_count_a,
            "device_count_b": self.device_count_b, "net_count_a": self.net_count_a, "net_count_b": self.net_count_b,
            "mismatches": self.mismatches, "port_mapping": self.port_mapping,
        }


def _canonical_value_token(raw: str, scope: Mapping[str, float]) -> str:
    try:
        val = eval_param_expr(raw, scope)
        return f"{val:.9g}"
    except ValueError:
        return raw.strip()


def _device_param_signature(dev: Device, scope: Mapping[str, float]) -> tuple[tuple[str, str], ...]:
    items: list[tuple[str, str]] = []
    if dev.value is not None:
        items.append(("value", _canonical_value_token(dev.value, scope)))
    for k, v in sorted(dev.params.items()):
        if k in _IGNORED_SVS_PARAMS or k.startswith("ext."):
            continue
        if k == "nf" and _canonical_value_token(v, scope) == "1":
            continue
        if k == "m" and _canonical_value_token(v, scope) == "1":
            continue
        items.append((k, _canonical_value_token(v, scope)))
    return tuple(items)


def _opaque_instance_signature(
    merkle_hash: str,
    child_scope: Mapping[str, float],
    param_bindings: Mapping[str, str],
    parent_scope: Mapping[str, float],
) -> tuple[tuple[str, str], ...]:
    items: list[tuple[str, str]] = [("__merkle__", merkle_hash)]
    for k, v in sorted(child_scope.items()):
        items.append((k, f"{v:.9g}"))
    for k, raw_v in sorted(param_bindings.items()):
        if k not in child_scope:
            items.append((k, _canonical_value_token(raw_v, parent_scope)))
    return tuple(items)


def flatten_design(
    design: Design,
    *,
    opaque_modules: frozenset[str] = frozenset(),
    _module_hashes: Mapping[str, str] | None = None,
) -> tuple[list[FlatDevice], set[str]]:
    """Expand hierarchy while treating modules in `opaque_modules` as typed leaf devices
    keyed by (module_name, merkle_hash) instead of flattening their internal transistors.
    """
    flat_devices: list[FlatDevice] = []
    root_ports = set(design.root.ports.keys())
    if opaque_modules:
        module_hashes = _module_hashes if _module_hashes is not None else compute_design_merkle_hashes(design)
    else:
        module_hashes = {}

    def _expand(mod: Module, prefix: str, port_map: Mapping[str, str], scope: Mapping[str, float]) -> None:
        def _map_net(net: str) -> str:
            if net in port_map:
                return port_map[net]
            if net == "0":
                return "0"
            return f"{prefix}{net}" if prefix else net

        for dev in mod.devices.values():
            mapped_pins = {p: _map_net(n) for p, n in dev.pins.items()}
            if dev.kind in ("nmos", "pmos") and "B" not in mapped_pins and "SUB" not in mapped_pins:
                default_bulk = "VSS" if dev.kind == "nmos" else "VDD"
                mapped_pins["B"] = _map_net(default_bulk)
            flat_devices.append(
                FlatDevice(
                    uid=f"{prefix}{dev.ref}", kind=dev.kind, pins=mapped_pins,
                    signature=_device_param_signature(dev, scope),
                )
            )

        for inst in mod.instances.values():
            child = design.modules[inst.module_name]
            child_port_map = {p: _map_net(n) for p, n in inst.pin_bindings.items()}
            child_scope = resolve_module_params(child, overrides=inst.param_bindings, parent_scope=scope)
            if inst.module_name in opaque_modules:
                flat_devices.append(
                    FlatDevice(
                        uid=f"{prefix}{inst.name}",
                        kind=f"__subckt__:{inst.module_name}",
                        pins=child_port_map,
                        signature=_opaque_instance_signature(
                            module_hashes.get(inst.module_name, ""), child_scope, inst.param_bindings, scope,
                        ),
                    )
                )
            else:
                _expand(child, f"{prefix}{inst.name}/", child_port_map, child_scope)

    root_scope = resolve_module_params(design.root)
    root_port_map = {p: p for p in design.root.ports}
    _expand(design.root, "", root_port_map, root_scope)
    return flat_devices, root_ports


def _count_reachable_instances(design: Design) -> Counter[str]:
    counts: Counter[str] = Counter()

    def _walk(mod: Module) -> None:
        for inst in mod.instances.values():
            counts[inst.module_name] += 1
            child = design.modules.get(inst.module_name)
            if child is not None:
                _walk(child)

    _walk(design.root)
    return counts


def _select_opaque_modules(
    design_a: Design,
    design_b: Design,
) -> tuple[frozenset[str], dict[str, str], dict[str, str]]:
    """Identify child modules with identical Merkle hash, port signature, and instance multiplicity."""
    if len(design_a.modules) <= 1 or len(design_b.modules) <= 1:
        return frozenset(), {}, {}
    hashes_a = compute_design_merkle_hashes(design_a)
    hashes_b = hashes_a if design_a is design_b else compute_design_merkle_hashes(design_b)
    counts_a = _count_reachable_instances(design_a)
    counts_b = counts_a if design_a is design_b else _count_reachable_instances(design_b)
    opaque: set[str] = set()
    for name in set(hashes_a) & set(hashes_b):
        if name == design_a.root.name or name == design_b.root.name:
            continue
        if hashes_a[name] != hashes_b[name]:
            continue
        mod_a = design_a.modules[name]
        mod_b = design_b.modules[name]
        if not (mod_a.devices or mod_a.instances):
            continue
        if tuple(sorted(mod_a.ports.keys())) != tuple(sorted(mod_b.ports.keys())):
            continue
        if counts_a[name] > 0 and counts_a[name] == counts_b[name]:
            opaque.add(name)
    return frozenset(opaque), hashes_a, hashes_b


def _hash_token(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class _BipartiteGraph:
    dev_adj: dict[str, list[tuple[str, str]]]
    net_adj: dict[str, list[tuple[str, str]]]
    init_dev_colors: dict[str, str]
    init_net_colors: dict[str, str]
    root_ports: set[str]


def _build_bipartite(devices: list[FlatDevice], root_ports: set[str], *, allow_port_rename: bool) -> _BipartiteGraph:
    dev_adj: dict[str, list[tuple[str, str]]] = {}
    net_adj: dict[str, list[tuple[str, str]]] = defaultdict(list)

    for dev in devices:
        adj: list[tuple[str, str]] = []
        for pin, net in dev.pins.items():
            edge_lbl = "TERM" if dev.kind in _SYMMETRIC_2TERM_KINDS and pin in ("P", "N") else pin
            adj.append((edge_lbl, net))
            net_adj[net].append((edge_lbl, dev.uid))
        dev_adj[dev.uid] = adj

    for p in root_ports:
        net_adj.setdefault(p, [])

    init_dev = {dev.uid: _hash_token(f"D|{dev.kind}|{dev.signature}") for dev in devices}
    init_net: dict[str, str] = {}
    for net in net_adj:
        if net == "0":
            init_net[net] = _hash_token("GND|0")
        elif net in root_ports:
            init_net[net] = _hash_token("PORT" if allow_port_rename else f"PORT|{net}")
        else:
            init_net[net] = _hash_token("NET")

    return _BipartiteGraph(dev_adj, dict(net_adj), init_dev, init_net, root_ports)


def _refine_colors(
    graph: _BipartiteGraph, dev_colors: dict[str, str], net_colors: dict[str, str],
) -> tuple[dict[str, str], dict[str, str]]:
    """Run 1-WL color refinement until partition stabilizes."""
    d_col = dict(dev_colors)
    n_col = dict(net_colors)
    max_rounds = max(6, min(32, len(d_col) + len(n_col)))
    prev_parts = -1

    for _ in range(max_rounds):
        new_d: dict[str, str] = {}
        for uid, cur_c in d_col.items():
            nbrs = sorted(f"{lbl}:{n_col[net]}" for lbl, net in graph.dev_adj[uid])
            new_d[uid] = _hash_token(f"{cur_c}|{'|'.join(nbrs)}")

        new_n: dict[str, str] = {}
        for net, cur_c in n_col.items():
            nbrs = sorted(f"{lbl}:{new_d[uid]}" for lbl, uid in graph.net_adj[net])
            new_n[net] = _hash_token(f"{cur_c}|{'|'.join(nbrs)}")

        d_col, n_col = new_d, new_n
        parts = len(set(d_col.values())) + len(set(n_col.values()))
        if parts == prev_parts:
            break
        prev_parts = parts

    return d_col, n_col


def _verify_discrete_bijection(
    ga: _BipartiteGraph, gb: _BipartiteGraph, da: dict[str, str], na: dict[str, str], db: dict[str, str],
    nb: dict[str, str],
) -> dict[str, str] | None:
    """Verify exact edge-preserving bijection when color partitions are discrete."""
    inv_db = {c: uid for uid, c in db.items()}
    inv_nb = {c: net for net, c in nb.items()}
    if len(inv_db) != len(db) or len(inv_nb) != len(nb):
        return None

    for uid_a, c_a in da.items():
        uid_b = inv_db.get(c_a)
        if uid_b is None:
            return None
        edges_a = sorted((lbl, na[net]) for lbl, net in ga.dev_adj[uid_a])
        edges_b = sorted((lbl, nb[net]) for lbl, net in gb.dev_adj[uid_b])
        if edges_a != edges_b:
            return None

    port_map: dict[str, str] = {}
    for p_a in sorted(ga.root_ports):
        p_b = inv_nb.get(na[p_a])
        if p_b is None or p_b not in gb.root_ports:
            return None
        port_map[p_a] = p_b
    return port_map


def _ir_search(
    ga: _BipartiteGraph, gb: _BipartiteGraph, da: dict[str, str], na: dict[str, str], db: dict[str, str],
    nb: dict[str, str], depth: int = 0, max_depth: int = 64,
) -> tuple[dict[str, str] | None, bool]:
    """Individualization-Refinement symmetry breaking to prove exact isomorphism.

    Returns ``(port_mapping, depth_exceeded)``.
    """
    if Counter(da.values()) != Counter(db.values()) or Counter(na.values()) != Counter(nb.values()):
        return None, False

    # Check if both device and net partitions are already discrete (all singleton classes)
    if len(set(da.values())) == len(da) and len(set(na.values())) == len(na):
        return _verify_discrete_bijection(ga, gb, da, na, db, nb), False

    # Fast exact check when all nets are discrete: remaining non-singleton device classes
    # are parallel twins whose exact bijection reduces to multiset equality of edge signatures.
    if max_depth >= 16 and len(set(na.values())) == len(na) and len(set(nb.values())) == len(nb):
        sig_a = Counter((da[u], tuple(sorted((lbl, na[net]) for lbl, net in ga.dev_adj[u]))) for u in ga.dev_adj)
        sig_b = Counter((db[u], tuple(sorted((lbl, nb[net]) for lbl, net in gb.dev_adj[u]))) for u in gb.dev_adj)
        if sig_a != sig_b:
            return None, False
        inv_nb = {c: net for net, c in nb.items()}
        port_map: dict[str, str] = {}
        for p_a in sorted(ga.root_ports):
            p_b = inv_nb.get(na[p_a])
            if p_b is None or p_b not in gb.root_ports:
                return None, False
            port_map[p_a] = p_b
        return port_map, False

    if depth >= max_depth:
        return None, True

    # Pick smallest non-trivial color class (prefer nets/ports first, then devices)
    net_classes_a: dict[str, list[str]] = defaultdict(list)
    for net, c in na.items():
        net_classes_a[c].append(net)
    non_triv_nets = sorted((len(v), c, sorted(v)) for c, v in net_classes_a.items() if len(v) > 1)

    pin_tag = _hash_token(f"IR_PIN|{depth}")
    saw_depth_exceeded = False
    if non_triv_nets:
        _, target_color, nodes_a = non_triv_nets[0]
        pick_a = nodes_a[0]
        candidates_b = sorted(net for net, c in nb.items() if c == target_color)
        for pick_b in candidates_b:
            na_next = dict(na)
            nb_next = dict(nb)
            na_next[pick_a] = pin_tag
            nb_next[pick_b] = pin_tag
            da2, na2 = _refine_colors(ga, da, na_next)
            db2, nb2 = _refine_colors(gb, db, nb_next)
            found, exceeded = _ir_search(ga, gb, da2, na2, db2, nb2, depth + 1, max_depth)
            if found is not None:
                return found, False
            saw_depth_exceeded = saw_depth_exceeded or exceeded
        return None, saw_depth_exceeded

    dev_classes_a: dict[str, list[str]] = defaultdict(list)
    for uid, c in da.items():
        dev_classes_a[c].append(uid)
    non_triv_devs = sorted((len(v), c, sorted(v)) for c, v in dev_classes_a.items() if len(v) > 1)
    _, target_color, uids_a = non_triv_devs[0]
    pick_a = uids_a[0]
    candidates_b = sorted(uid for uid, c in db.items() if c == target_color)
    for pick_b in candidates_b:
        da_next = dict(da)
        db_next = dict(db)
        da_next[pick_a] = pin_tag
        db_next[pick_b] = pin_tag
        da2, na2 = _refine_colors(ga, da_next, na)
        db2, nb2 = _refine_colors(gb, db_next, nb)
        found, exceeded = _ir_search(ga, gb, da2, na2, db2, nb2, depth + 1, max_depth)
        if found is not None:
            return found, False
        saw_depth_exceeded = saw_depth_exceeded or exceeded
    return None, saw_depth_exceeded


def check_svs(
    design_a: Design,
    design_b: Design,
    *,
    allow_port_rename: bool = False,
    max_depth: int = 64,
    hierarchical_prune: bool = True,
) -> SvsResult:
    """Verify electrical topology & parameter equivalence via 1-WL + Individualization-Refinement.

    When hierarchical_prune=True, compute bottom-up module Merkle hashes for both designs
    and pass any module whose name and merkle_hash match identically in both designs into
    `opaque_modules`, falling back to full flattening when hashes differ.
    """
    if not design_a.ok or not design_b.ok:
        raise ValueError("Both designs must pass validation before running SVS.")

    if hierarchical_prune:
        opaque, hashes_a, hashes_b = _select_opaque_modules(design_a, design_b)
    else:
        opaque, hashes_a, hashes_b = frozenset(), None, None
    devs_a, ports_a = flatten_design(design_a, opaque_modules=opaque, _module_hashes=hashes_a)
    devs_b, ports_b = flatten_design(design_b, opaque_modules=opaque, _module_hashes=hashes_b)
    mismatches: list[str] = []

    if allow_port_rename:
        if len(ports_a) != len(ports_b):
            mismatches.append(f"Root port count mismatch: A={len(ports_a)} vs B={len(ports_b)}.")
    elif ports_a != ports_b:
        only_a = sorted(ports_a - ports_b)
        only_b = sorted(ports_b - ports_a)
        mismatches.append(f"Root port mismatch: only_in_A={only_a}, only_in_B={only_b}.")

    if len(devs_a) != len(devs_b):
        mismatches.append(f"Flattened device count mismatch: A={len(devs_a)} vs B={len(devs_b)}.")

    ga = _build_bipartite(devs_a, ports_a, allow_port_rename=allow_port_rename)
    gb = _build_bipartite(devs_b, ports_b, allow_port_rename=allow_port_rename)
    da, na = _refine_colors(ga, ga.init_dev_colors, ga.init_net_colors)
    db, nb = _refine_colors(gb, gb.init_dev_colors, gb.init_net_colors)

    if len(na) != len(nb):
        mismatches.append(f"Flattened net count mismatch: A={len(na)} vs B={len(nb)}.")

    if not allow_port_rename:
        for port in sorted(ports_a & ports_b):
            if na.get(port) != nb.get(port):
                mismatches.append(f"Root port '{port}' has non-isomorphic neighborhood connectivity or sizing.")

    if Counter(da.values()) != Counter(db.values()):
        mismatches.append("Device 1-WL color multiset differs (topology or device parameter mismatch).")
    if Counter(na.values()) != Counter(nb.values()):
        mismatches.append("Net 1-WL color multiset differs (connectivity mismatch).")

    port_mapping: dict[str, str] = {}
    if not mismatches:
        found, depth_exceeded = _ir_search(ga, gb, da, na, db, nb, max_depth=max_depth)
        if depth_exceeded:
            mismatches.append(
                "Individualization-Refinement symmetry breaking exceeded max search depth without proving bijection."
            )
        elif found is None:
            mismatches.append("Individualization-Refinement symmetry breaking found no valid edge-preserving bijection.")
        else:
            port_mapping = found

    equiv = len(mismatches) == 0
    summary = (
        f"EQUIVALENT ({len(devs_a)} devices, {len(na)} nets, {len(ports_a)} root ports)"
        if equiv
        else f"NOT EQUIVALENT ({len(mismatches)} mismatch(es))"
    )
    return SvsResult(
        equivalent=equiv, summary=summary, device_count_a=len(devs_a), device_count_b=len(devs_b),
        net_count_a=len(na), net_count_b=len(nb), mismatches=mismatches, port_mapping=port_mapping,
    )
