"""Stable public compiler boundary (API v1) for external schematic plugins such as cktir-flow."""
from __future__ import annotations

from ._audit import _parse_svg_path_segments as parse_svg_path_segments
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
from ._placement import GridSlotPlacementSolver
from ._placement import _render_device_symbol as render_device_symbol
from ._routing import _ASTAR_MAX_EXPANSIONS as ASTAR_MAX_EXPANSIONS
from ._routing import _count_wire_crossings as count_wire_crossings
from ._routing import _route_net_orthogonal as route_net_orthogonal
from ._routing import _segment_hits_box as segment_hits_box
from ._routing import _stagger_y as stagger_y
from ._solvers import (
    PLACEMENT_SOLVER_ENTRY_POINT_GROUP,
    HighsMilpPlacementSolver,
    SimulatedAnnealingPlacementSolver,
    discover_placement_solvers,
)

API_VERSION = 1

__all__ = [
    "API_VERSION",
    "ASTAR_MAX_EXPANSIONS",
    "PLACEMENT_SOLVER_ENTRY_POINT_GROUP",
    "CompiledSchematic",
    "ConnectivityAuditReport",
    "GridSlotPlacementSolver",
    "HighsMilpPlacementSolver",
    "LayoutMetrics",
    "PlacementResult",
    "PlacementSolver",
    "SimulatedAnnealingPlacementSolver",
    "compute_compactness_metrics",
    "count_overlaps",
    "count_wire_crossings",
    "discover_placement_solvers",
    "ground_flag_bbox",
    "parse_svg_path_segments",
    "port_badge_bbox",
    "power_flag_bbox",
    "render_device_symbol",
    "route_net_orthogonal",
    "segment_hits_box",
    "stagger_y",
]
