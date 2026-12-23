"""Stable slim compiler boundary (API v2) for external schematic plugins such as cktir-flow."""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ._audit import _parse_svg_path_segments as parse_svg_path_segments
from ._audit import audit_svg_connectivity
from ._metrics import CompiledSchematic, ConnectivityAuditReport, LayoutMetrics
from ._plugin import (
    SCHEMATIC_COMPILER_ENTRY_POINT_GROUP,
    SchematicCompilerPlugin,
    SchematicCompilerUnavailableError,
    compile_schematic,
    discover_schematic_compilers,
    get_schematic_compiler,
    list_schematic_compilers,
    register_schematic_compiler,
    render_module_svg,
)

API_VERSION = 2


@dataclass(frozen=True)
class PlacedSymbolPlan:
    """Single placed device or hierarchical instance anchor in Flow coordinate space."""

    ref: str
    x: float
    y: float
    orient: str = "R0"


@dataclass(frozen=True)
class ModuleGeometryPlan:
    """Versioned module placement and routed wire-segment handoff contract."""

    module_name: str
    grid_step: float
    placements: dict[str, PlacedSymbolPlan]
    wires: dict[str, tuple[tuple[float, float, float, float], ...]]
    geometry_plan_version: int = 1


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


_SUBSTRATE_PINS = frozenset({"B", "SUB", "DNW", "ISO"})


@dataclass(frozen=True)
class VisualNetTiers:
    """Deterministic 3-tier CMOS visual net stratification for schematic routing and audit."""

    tier1_signal_nets: frozenset[str]
    tier2_micro_ties: tuple[tuple[str, str, str], ...]
    tier3_stub_nets: frozenset[str]


def _extract_protected_semantic_nets(module: Any) -> set[str]:
    sem = getattr(module, "semantics", None) or {}
    protected: set[str] = set()
    for item in sem.get("signal_paths", ()):
        if isinstance(item, str):
            protected.add(item)
        elif isinstance(item, (list, tuple)):
            protected.update(str(x) for x in item if isinstance(x, str))
        elif isinstance(item, Mapping):
            for k in ("nets", "path"):
                vals = item.get(k)
                if isinstance(vals, (list, tuple)):
                    protected.update(str(x) for x in vals if isinstance(x, str))
            for k in ("from", "to", "net"):
                if isinstance(item.get(k), str):
                    protected.add(item[k])
    for item in sem.get("feedback_nets", ()):
        if isinstance(item, str):
            protected.add(item)
        elif isinstance(item, Mapping) and isinstance(item.get("net"), str):
            protected.add(item["net"])
    return protected


def classify_visual_nets(module: Any, *, high_fanout_threshold: int = 8) -> VisualNetTiers:
    """Partition module nets into disjoint Tier-1 signal nets, Tier-2 self micro-ties, and Tier-3 stubs."""
    from ..motifs import classify_rails, detect_motifs
    from ..semantics import build_signal_graph

    power_rails, ground_rails = classify_rails(module)
    g_sig = build_signal_graph(module)
    tier3: set[str] = set(power_rails) | set(ground_rails) | set(g_sig.power_rails) | set(g_sig.ground_rails)
    sem_rails = (getattr(module, "semantics", None) or {}).get("rails") or {}
    for k in ("power", "ground", "mid"):
        vals = sem_rails.get(k, ())
        if isinstance(vals, (list, tuple, set)):
            tier3.update(str(v) for v in vals)

    for pname, port in getattr(module, "ports", {}).items():
        cat = getattr(port, "category", "signal")
        if cat in ("power", "ground", "rail", "clock", "digital"):
            tier3.add(pname)

    devices = getattr(module, "devices", {})
    instances = getattr(module, "instances", {})
    micro_ties: list[tuple[str, str, str]] = []
    net_non_sub_touch: set[str] = set()
    net_any_touch: set[str] = set()

    for ref, dev in sorted(devices.items()):
        pins = dev.pins
        for p1, p2 in (("B", "S"), ("D", "G"), ("SUB", "P"), ("SUB", "N")):
            if p1 in pins and p2 in pins and pins[p1] == pins[p2]:
                micro_ties.append((ref, p1, p2))
        for pname, net in pins.items():
            if not net:
                continue
            net_any_touch.add(net)
            if pname.upper() not in _SUBSTRATE_PINS:
                net_non_sub_touch.add(net)

    for inst in instances.values():
        for net in inst.pin_bindings.values():
            if net:
                net_any_touch.add(net)
                net_non_sub_touch.add(net)

    # Substrate-only nets (attached exclusively to B/SUB/DNW/ISO pins) belong to Tier 3
    tier3.update(net_any_touch - net_non_sub_touch)

    # Compute folded visual incident pin counts (counting each folded array symbol once per bound net)
    folded_dev_members = {m for arr in getattr(module, "device_arrays", ()) for m in arr.members}
    folded_inst_members = {m for arr in getattr(module, "instance_arrays", ()) for m in arr.members}
    folded_fanout: dict[str, int] = {}

    for ref, dev in devices.items():
        if ref in folded_dev_members:
            continue
        for pname, net in dev.pins.items():
            if net and pname.upper() not in _SUBSTRATE_PINS:
                folded_fanout[net] = folded_fanout.get(net, 0) + 1
    for arr in getattr(module, "device_arrays", ()):
        seen_nets: set[str] = set()
        for pname, tok in arr.pin_bindings.items():
            if pname.upper() not in _SUBSTRATE_PINS and tok and "<" not in tok and "[" not in tok:
                seen_nets.add(tok)
        for net in seen_nets:
            folded_fanout[net] = folded_fanout.get(net, 0) + 1

    for iname, inst in instances.items():
        if iname in folded_inst_members:
            continue
        for net in inst.pin_bindings.values():
            if net:
                folded_fanout[net] = folded_fanout.get(net, 0) + 1
    for arr in getattr(module, "instance_arrays", ()):
        seen_nets = {tok for tok in arr.pin_bindings.values() if tok and "<" not in tok and "[" not in tok}
        for net in seen_nets:
            folded_fanout[net] = folded_fanout.get(net, 0) + 1

    # Protect differential nets and explicit semantics.signal_paths / feedback_nets
    protected = _extract_protected_semantic_nets(module)
    for motif in detect_motifs(module):
        if motif.kind == "diff_pair":
            for mref in motif.devices:
                mdev = devices.get(mref)
                if mdev:
                    for pk in ("G", "D"):
                        if pk in mdev.pins:
                            protected.add(mdev.pins[pk])

    for net, cnt in folded_fanout.items():
        if cnt >= high_fanout_threshold and net not in protected:
            tier3.add(net)

    sig_nets = set(g_sig.known_nets) | (net_any_touch - tier3)
    tier1 = frozenset(n for n in sig_nets if n not in tier3)
    return VisualNetTiers(
        tier1_signal_nets=tier1,
        tier2_micro_ties=tuple(sorted(set(micro_ties))),
        tier3_stub_nets=frozenset(tier3),
    )


def validate_geometry_plan(plan: Any, module: Any) -> list[str]:
    """Structurally validate a duck-typed or dataclass ModuleGeometryPlan against a Module."""
    errors: list[str] = []
    mod_name = getattr(module, "name", "<unknown>")
    if plan is None:
        return [f"{mod_name}: geometry plan is None"]
    grid = getattr(plan, "grid_step", None)
    if not _is_finite_num(grid) or float(grid) <= 0.0:
        errors.append(f"{mod_name}: invalid grid_step={grid!r} (expected finite > 0)")
    placements = getattr(plan, "placements", None)
    if not isinstance(placements, Mapping):
        errors.append(f"{mod_name}: placements must be a mapping")
        return errors

    placed_keys = set(placements.keys())
    folded_groups: list[tuple[str, set[str]]] = [
        (arr.raw_ref, set(arr.members)) for arr in getattr(module, "device_arrays", ())
    ] + [
        (arr.raw_name, set(arr.members)) for arr in getattr(module, "instance_arrays", ())
    ]
    grouped_members: set[str] = set()
    active_anchors: set[str] = set()
    for raw_anchor, members in folded_groups:
        grouped_members.update(members)
        has_folded = raw_anchor in placed_keys
        present_members = members & placed_keys
        if has_folded and present_members:
            errors.append(
                f"{mod_name}: mixed folded anchor '{raw_anchor}' and scalar members {sorted(present_members)}"
            )
        elif has_folded:
            active_anchors.add(raw_anchor)
        elif present_members == members:
            active_anchors.update(members)
        else:
            errors.append(
                f"{mod_name}: missing placements for '{raw_anchor}' (or scalar members {sorted(members - present_members)})"
            )

    scalar_expected = (set(getattr(module, "devices", {}).keys()) | set(getattr(module, "instances", {}).keys())) - grouped_members
    missing = sorted(scalar_expected - placed_keys)
    if missing:
        errors.append(f"{mod_name}: missing placements for {missing}")
    active_anchors.update(scalar_expected & placed_keys)

    for ref in sorted(active_anchors):
        p = placements[ref]
        px, py = getattr(p, "x", None), getattr(p, "y", None)
        if not (_is_finite_num(px) and _is_finite_num(py)):
            errors.append(f"{mod_name}: non-finite placement for '{ref}' (x={px!r}, y={py!r})")
    wires = getattr(plan, "wires", None)
    if wires is not None:
        if not isinstance(wires, Mapping):
            errors.append(f"{mod_name}: wires must be a mapping")
        else:
            for net, segs in wires.items():
                for seg in segs:
                    if not (isinstance(seg, (tuple, list)) and len(seg) == 4 and all(_is_finite_num(v) for v in seg)):
                        errors.append(f"{mod_name}: invalid wire segment on net '{net}': {seg!r}")
                        break
    return errors


__all__ = [
    "API_VERSION",
    "CompiledSchematic",
    "ConnectivityAuditReport",
    "LayoutMetrics",
    "ModuleGeometryPlan",
    "PlacedSymbolPlan",
    "SCHEMATIC_COMPILER_ENTRY_POINT_GROUP",
    "SchematicCompilerPlugin",
    "SchematicCompilerUnavailableError",
    "VisualNetTiers",
    "audit_svg_connectivity",
    "classify_visual_nets",
    "compile_schematic",
    "discover_schematic_compilers",
    "get_schematic_compiler",
    "list_schematic_compilers",
    "parse_svg_path_segments",
    "register_schematic_compiler",
    "render_module_svg",
    "validate_geometry_plan",
]
