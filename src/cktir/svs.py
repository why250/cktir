"""1-WL bipartite graph isomorphism SVS (Schematic-vs-Schematic) equivalence verifier."""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .expr import eval_param_expr, resolve_module_params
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
    """Outcome of a 1-WL Schematic-vs-Schematic equivalence check."""

    equivalent: bool
    summary: str
    device_count_a: int
    device_count_b: int
    net_count_a: int
    net_count_b: int
    mismatches: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "equivalent": self.equivalent,
            "summary": self.summary,
            "device_count_a": self.device_count_a,
            "device_count_b": self.device_count_b,
            "net_count_a": self.net_count_a,
            "net_count_b": self.net_count_b,
            "mismatches": self.mismatches,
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


def flatten_design(design: Design) -> tuple[list[FlatDevice], set[str]]:
    """Flatten a hierarchical Design into primitive devices and root port names."""
    flat_devices: list[FlatDevice] = []
    root_ports = set(design.root.ports.keys())

    def _expand(
        mod: Module,
        prefix: str,
        port_map: Mapping[str, str],
        scope: Mapping[str, float],
    ) -> None:
        def _map_net(net: str) -> str:
            if net in port_map:
                return port_map[net]
            if net == "0":
                return "0"
            return f"{prefix}{net}" if prefix else net

        for dev in mod.devices.values():
            mapped_pins = {p: _map_net(n) for p, n in dev.pins.items()}
            # Normalize implicit MOSFET bulk pin to match SpiceBackend semantics
            if dev.kind in ("nmos", "pmos") and "B" not in mapped_pins and "SUB" not in mapped_pins:
                default_bulk = "VSS" if dev.kind == "nmos" else "VDD"
                mapped_pins["B"] = _map_net(default_bulk)
            flat_devices.append(
                FlatDevice(
                    uid=f"{prefix}{dev.ref}",
                    kind=dev.kind,
                    pins=mapped_pins,
                    signature=_device_param_signature(dev, scope),
                )
            )

        for inst in mod.instances.values():
            child = design.modules[inst.module_name]
            child_port_map = {p: _map_net(n) for p, n in inst.pin_bindings.items()}
            child_scope = resolve_module_params(child, overrides=inst.param_bindings, parent_scope=scope)
            _expand(child, f"{prefix}{inst.name}/", child_port_map, child_scope)

    root_scope = resolve_module_params(design.root)
    root_port_map = {p: p for p in design.root.ports}
    _expand(design.root, "", root_port_map, root_scope)
    return flat_devices, root_ports


def _hash_token(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _wl_refine(
    devices: list[FlatDevice],
    root_ports: set[str],
) -> tuple[dict[str, str], dict[str, str]]:
    """Run multi-hop 1-WL color refinement on the device-net bipartite graph.

    Returns (device_colors, net_colors).
    """
    dev_adj: dict[str, list[tuple[str, str]]] = {}
    net_adj: dict[str, list[tuple[str, str]]] = defaultdict(list)

    for dev in devices:
        adj: list[tuple[str, str]] = []
        for pin, net in dev.pins.items():
            edge_lbl = "TERM" if dev.kind in _SYMMETRIC_2TERM_KINDS and pin in ("P", "N") else pin
            adj.append((edge_lbl, net))
            net_adj[net].append((edge_lbl, dev.uid))
        dev_adj[dev.uid] = adj

    # Ensure isolated root ports still exist in net_adj
    for p in root_ports:
        net_adj.setdefault(p, [])

    dev_colors: dict[str, str] = {
        dev.uid: _hash_token(f"D|{dev.kind}|{dev.signature}") for dev in devices
    }
    net_colors: dict[str, str] = {
        net: _hash_token(f"PORT|{net}" if net in root_ports or net == "0" else "NET")
        for net in net_adj
    }

    max_rounds = max(6, min(32, len(devices) + len(net_adj)))
    prev_partition_count = -1

    for _ in range(max_rounds):
        new_dev_colors: dict[str, str] = {}
        for uid, cur_c in dev_colors.items():
            nbrs = sorted(f"{lbl}:{net_colors[net]}" for lbl, net in dev_adj[uid])
            new_dev_colors[uid] = _hash_token(f"{cur_c}|{'|'.join(nbrs)}")

        new_net_colors: dict[str, str] = {}
        for net, cur_c in net_colors.items():
            nbrs = sorted(f"{lbl}:{new_dev_colors[uid]}" for lbl, uid in net_adj[net])
            new_net_colors[net] = _hash_token(f"{cur_c}|{'|'.join(nbrs)}")

        dev_colors = new_dev_colors
        net_colors = new_net_colors

        part_count = len(set(dev_colors.values())) + len(set(net_colors.values()))
        if part_count == prev_partition_count:
            break
        prev_partition_count = part_count

    return dev_colors, net_colors


def check_svs(design_a: Design, design_b: Design) -> SvsResult:
    """Verify electrical topology & parameter equivalence between two CktIR Designs via 1-WL."""
    if not design_a.ok or not design_b.ok:
        raise ValueError("Both designs must pass validation before running SVS.")

    devs_a, ports_a = flatten_design(design_a)
    devs_b, ports_b = flatten_design(design_b)
    mismatches: list[str] = []

    if ports_a != ports_b:
        only_a = sorted(ports_a - ports_b)
        only_b = sorted(ports_b - ports_a)
        mismatches.append(f"Root port mismatch: only_in_A={only_a}, only_in_B={only_b}.")

    if len(devs_a) != len(devs_b):
        mismatches.append(f"Flattened device count mismatch: A={len(devs_a)} vs B={len(devs_b)}.")

    dev_c_a, net_c_a = _wl_refine(devs_a, ports_a)
    dev_c_b, net_c_b = _wl_refine(devs_b, ports_b)

    if len(net_c_a) != len(net_c_b):
        mismatches.append(f"Flattened net count mismatch: A={len(net_c_a)} vs B={len(net_c_b)}.")

    # Verify root-port bijection colors match 1:1
    for port in sorted(ports_a & ports_b):
        if net_c_a.get(port) != net_c_b.get(port):
            mismatches.append(f"Root port '{port}' has non-isomorphic neighborhood connectivity or sizing.")

    # Verify device and net color multisets match identically
    if Counter(dev_c_a.values()) != Counter(dev_c_b.values()):
        mismatches.append("Device 1-WL color multiset differs (topology or device parameter mismatch).")
    if Counter(net_c_a.values()) != Counter(net_c_b.values()):
        mismatches.append("Net 1-WL color multiset differs (connectivity mismatch).")

    equiv = len(mismatches) == 0
    summary = (
        f"EQUIVALENT ({len(devs_a)} devices, {len(net_c_a)} nets, {len(ports_a)} root ports)"
        if equiv
        else f"NOT EQUIVALENT ({len(mismatches)} mismatch(es))"
    )
    return SvsResult(
        equivalent=equiv,
        summary=summary,
        device_count_a=len(devs_a),
        device_count_b=len(devs_b),
        net_count_a=len(net_c_a),
        net_count_b=len(net_c_b),
        mismatches=mismatches,
    )
