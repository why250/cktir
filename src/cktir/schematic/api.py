"""Stable public compiler boundary (API v1) for external schematic plugins such as cktir-flow."""
from __future__ import annotations

import warnings
from typing import Any

from ._audit import _parse_svg_path_segments as parse_svg_path_segments
from ._audit import audit_svg_connectivity
from ._metrics import (
    CompiledSchematic,
    ConnectivityAuditReport,
    LayoutMetrics,
    PlacementResult,
    PlacementSolver,
)
from ._metrics import _compute_compactness_metrics as compute_compactness_metrics
from ._metrics import _count_overlaps as count_overlaps
from ._metrics import _ground_flag_bbox as ground_flag_bbox
from ._metrics import _port_badge_bbox as port_badge_bbox
from ._metrics import _power_flag_bbox as power_flag_bbox
from ._plugin import (
    SCHEMATIC_COMPILER_ENTRY_POINT_GROUP,
    SchematicCompilerPlugin,
    SchematicCompilerUnavailableError,
    discover_schematic_compilers,
    get_schematic_compiler,
    list_schematic_compilers,
    register_schematic_compiler,
)
from ._routing import _ASTAR_MAX_EXPANSIONS as ASTAR_MAX_EXPANSIONS
from ._routing import _count_wire_crossings as count_wire_crossings
from ._routing import _segment_hits_box as segment_hits_box
from ._routing import _stagger_y as stagger_y
from ._solvers import PLACEMENT_SOLVER_ENTRY_POINT_GROUP, discover_placement_solvers

API_VERSION = 1

_DEPRECATED_V1_EXPORTS: dict[str, tuple[str, str]] = {
    "GridSlotPlacementSolver": ("cktir.schematic._placement", "GridSlotPlacementSolver"),
    "HighsMilpPlacementSolver": ("cktir.schematic._solvers", "HighsMilpPlacementSolver"),
    "SimulatedAnnealingPlacementSolver": ("cktir.schematic._solvers", "SimulatedAnnealingPlacementSolver"),
    "render_device_symbol": ("cktir.schematic._placement", "_render_device_symbol"),
    "route_net_orthogonal": ("cktir.schematic._routing", "_route_net_orthogonal"),
}


def __getattr__(name: str) -> Any:
    if name in _DEPRECATED_V1_EXPORTS:
        import importlib

        mod_name, attr_name = _DEPRECATED_V1_EXPORTS[name]
        warnings.warn(
            f"cktir.schematic.api.{name} is deprecated in v3.8 and will be removed in v4.0 (API_VERSION = 2).",
            DeprecationWarning,
            stacklevel=2,
        )
        return getattr(importlib.import_module(mod_name), attr_name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "API_VERSION", "ASTAR_MAX_EXPANSIONS", "PLACEMENT_SOLVER_ENTRY_POINT_GROUP",
    "SCHEMATIC_COMPILER_ENTRY_POINT_GROUP", "CompiledSchematic", "ConnectivityAuditReport",
    "GridSlotPlacementSolver", "HighsMilpPlacementSolver", "LayoutMetrics", "PlacementResult",  # noqa: F822
    "PlacementSolver", "SchematicCompilerPlugin", "SchematicCompilerUnavailableError",
    "SimulatedAnnealingPlacementSolver", "audit_svg_connectivity", "compute_compactness_metrics",  # noqa: F822
    "count_overlaps", "count_wire_crossings", "discover_placement_solvers",
    "discover_schematic_compilers", "get_schematic_compiler", "ground_flag_bbox",
    "list_schematic_compilers", "parse_svg_path_segments", "port_badge_bbox", "power_flag_bbox",
    "register_schematic_compiler", "render_device_symbol", "route_net_orthogonal",  # noqa: F822
    "segment_hits_box", "stagger_y",
]
