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
    expected = set(getattr(module, "devices", {}).keys()) | set(getattr(module, "instances", {}).keys())
    missing = sorted(expected - set(placements.keys()))
    if missing:
        errors.append(f"{mod_name}: missing placements for {missing}")
    for ref in sorted(expected & set(placements.keys())):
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
    "audit_svg_connectivity",
    "compile_schematic",
    "discover_schematic_compilers",
    "get_schematic_compiler",
    "list_schematic_compilers",
    "parse_svg_path_segments",
    "register_schematic_compiler",
    "render_module_svg",
    "validate_geometry_plan",
]
