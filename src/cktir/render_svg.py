"""Backward-compatible shim re-exporting CktIR's modular schematic compiler (`cktir.schematic`)."""
from __future__ import annotations

from .schematic import (
    _ASTAR_BEND_COST as _ASTAR_BEND_COST,
)
from .schematic import (
    _ASTAR_GRID as _ASTAR_GRID,
)
from .schematic import (
    _ASTAR_MAX_EXPANSIONS as _ASTAR_MAX_EXPANSIONS,
)
from .schematic import (
    _ASTAR_STEP_COST as _ASTAR_STEP_COST,
)
from .schematic import (
    _ASTAR_WIRE_CROSS_COST as _ASTAR_WIRE_CROSS_COST,
)
from .schematic import (
    _DISTANT_MANHATTAN as _DISTANT_MANHATTAN,
)
from .schematic import (
    _DISTANT_SPAN_X as _DISTANT_SPAN_X,
)
from .schematic import (
    _PATH_TOKEN_RE as _PATH_TOKEN_RE,
)
from .schematic import (
    SCHEMATIC_COMPILER_ENTRY_POINT_GROUP as SCHEMATIC_COMPILER_ENTRY_POINT_GROUP,
)
from .schematic import (
    BuiltinSchematicCompiler as BuiltinSchematicCompiler,
)
from .schematic import (
    CompiledSchematic as CompiledSchematic,
)
from .schematic import (
    ConnectivityAuditReport as ConnectivityAuditReport,
)
from .schematic import (
    GridSlotPlacementSolver as GridSlotPlacementSolver,
)
from .schematic import (
    HighsMilpPlacementSolver,
)
from .schematic import (
    LayoutMetrics as LayoutMetrics,
)
from .schematic import (
    PlacementResult as PlacementResult,
)
from .schematic import (
    PlacementSolver as PlacementSolver,
)
from .schematic import (
    SchematicCompilerPlugin as SchematicCompilerPlugin,
)
from .schematic import (
    SimulatedAnnealingPlacementSolver as SimulatedAnnealingPlacementSolver,
)
from .schematic import (
    _astar_pair_orthogonal as _astar_pair_orthogonal,
)
from .schematic import (
    _bboxes_overlap as _bboxes_overlap,
)
from .schematic import (
    _channel_axis_dx as _channel_axis_dx,
)
from .schematic import (
    _compute_compactness_metrics as _compute_compactness_metrics,
)
from .schematic import (
    _compute_dc_potential_rows as _compute_dc_potential_rows,
)
from .schematic import (
    _count_overlaps as _count_overlaps,
)
from .schematic import (
    _count_wire_crossings as _count_wire_crossings,
)
from .schematic import (
    _device_subtitle as _device_subtitle,
)
from .schematic import (
    _ground_flag_bbox as _ground_flag_bbox,
)
from .schematic import (
    _parse_svg_path_segments as _parse_svg_path_segments,
)
from .schematic import (
    _pick_clear_trunk_y as _pick_clear_trunk_y,
)
from .schematic import (
    _place_label_clear as _place_label_clear,
)
from .schematic import (
    _port_badge_bbox as _port_badge_bbox,
)
from .schematic import (
    _power_flag_bbox as _power_flag_bbox,
)
from .schematic import (
    _pt_on_ortho_segment as _pt_on_ortho_segment,
)
from .schematic import (
    _render_device_symbol as _render_device_symbol,
)
from .schematic import (
    _render_distant_stubs as _render_distant_stubs,
)
from .schematic import (
    _render_unified_power_rails as _render_unified_power_rails,
)
from .schematic import (
    _route_net_orthogonal as _route_net_orthogonal,
)
from .schematic import (
    _segment_conflicts_prior_wires as _segment_conflicts_prior_wires,
)
from .schematic import (
    _segment_hits_any_obstacle as _segment_hits_any_obstacle,
)
from .schematic import (
    _segment_hits_box as _segment_hits_box,
)
from .schematic import (
    _segment_hits_other_pin as _segment_hits_other_pin,
)
from .schematic import (
    _stagger_y as _stagger_y,
)
from .schematic import (
    audit_svg_connectivity as audit_svg_connectivity,
)
from .schematic import (
    compile_schematic as compile_schematic,
)
from .schematic import (
    discover_schematic_compilers as discover_schematic_compilers,
)
from .schematic import (
    get_schematic_compiler as get_schematic_compiler,
)
from .schematic import (
    list_schematic_compilers as list_schematic_compilers,
)
from .schematic import (
    register_schematic_compiler as register_schematic_compiler,
)
from .schematic import (
    render_module_svg as render_module_svg,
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
