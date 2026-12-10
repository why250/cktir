"""Modular CktIR analog schematic compiler and external plugin boundary."""
from __future__ import annotations

from ._audit import (
    _PATH_TOKEN_RE as _PATH_TOKEN_RE,
)
from ._audit import (
    _parse_svg_path_segments as _parse_svg_path_segments,
)
from ._audit import (
    _pt_on_ortho_segment as _pt_on_ortho_segment,
)
from ._audit import (
    audit_svg_connectivity,
)
from ._compiler import (
    _render_unified_power_rails as _render_unified_power_rails,
)
from ._compiler import (
    compile_schematic,
    render_module_svg,
)
from ._metrics import (
    CompiledSchematic,
    ConnectivityAuditReport,
    LayoutMetrics,
    PlacementResult,
    PlacementSolver,
)
from ._metrics import (
    _bboxes_overlap as _bboxes_overlap,
)
from ._metrics import (
    _compute_compactness_metrics as _compute_compactness_metrics,
)
from ._metrics import (
    _count_overlaps as _count_overlaps,
)
from ._metrics import (
    _ground_flag_bbox as _ground_flag_bbox,
)
from ._metrics import (
    _port_badge_bbox as _port_badge_bbox,
)
from ._metrics import (
    _power_flag_bbox as _power_flag_bbox,
)
from ._placement import (
    GridSlotPlacementSolver,
    HighsMilpPlacementSolver,
    SimulatedAnnealingPlacementSolver,
)
from ._placement import (
    _compute_dc_potential_rows as _compute_dc_potential_rows,
)
from ._placement import (
    _device_subtitle as _device_subtitle,
)
from ._placement import (
    _render_device_symbol as _render_device_symbol,
)
from ._plugin import (
    SCHEMATIC_COMPILER_ENTRY_POINT_GROUP,
    BuiltinSchematicCompiler,
    SchematicCompilerPlugin,
    discover_schematic_compilers,
    get_schematic_compiler,
    list_schematic_compilers,
    register_schematic_compiler,
)
from ._routing import (
    _ASTAR_BEND_COST as _ASTAR_BEND_COST,
)
from ._routing import (
    _ASTAR_GRID as _ASTAR_GRID,
)
from ._routing import (
    _ASTAR_MAX_EXPANSIONS as _ASTAR_MAX_EXPANSIONS,
)
from ._routing import (
    _ASTAR_STEP_COST as _ASTAR_STEP_COST,
)
from ._routing import (
    _ASTAR_WIRE_CROSS_COST as _ASTAR_WIRE_CROSS_COST,
)
from ._routing import (
    _DISTANT_MANHATTAN as _DISTANT_MANHATTAN,
)
from ._routing import (
    _DISTANT_SPAN_X as _DISTANT_SPAN_X,
)
from ._routing import (
    _astar_pair_orthogonal as _astar_pair_orthogonal,
)
from ._routing import (
    _channel_axis_dx as _channel_axis_dx,
)
from ._routing import (
    _count_wire_crossings as _count_wire_crossings,
)
from ._routing import (
    _pick_clear_trunk_y as _pick_clear_trunk_y,
)
from ._routing import (
    _place_label_clear as _place_label_clear,
)
from ._routing import (
    _render_distant_stubs as _render_distant_stubs,
)
from ._routing import (
    _route_net_orthogonal as _route_net_orthogonal,
)
from ._routing import (
    _segment_conflicts_prior_wires as _segment_conflicts_prior_wires,
)
from ._routing import (
    _segment_hits_any_obstacle as _segment_hits_any_obstacle,
)
from ._routing import (
    _segment_hits_box as _segment_hits_box,
)
from ._routing import (
    _segment_hits_other_pin as _segment_hits_other_pin,
)
from ._routing import (
    _stagger_y as _stagger_y,
)

__all__ = [
    "BuiltinSchematicCompiler",
    "CompiledSchematic",
    "ConnectivityAuditReport",
    "GridSlotPlacementSolver",
    "HighsMilpPlacementSolver",
    "LayoutMetrics",
    "PlacementResult",
    "PlacementSolver",
    "SCHEMATIC_COMPILER_ENTRY_POINT_GROUP",
    "SchematicCompilerPlugin",
    "SimulatedAnnealingPlacementSolver",
    "audit_svg_connectivity",
    "compile_schematic",
    "discover_schematic_compilers",
    "get_schematic_compiler",
    "list_schematic_compilers",
    "register_schematic_compiler",
    "render_module_svg",
]
