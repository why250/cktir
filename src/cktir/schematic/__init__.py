"""Modular CktIR analog schematic compiler and external plugin boundary."""
from __future__ import annotations

from . import _audit, _compiler, _metrics, _placement, _plugin, _routing, _solvers

for _sub in (_metrics, _audit, _placement, _solvers, _routing, _compiler, _plugin):
    globals().update({k: getattr(_sub, k) for k in dir(_sub) if not k.startswith("__")})

__all__ = [
    "BuiltinSchematicCompiler", "CompiledSchematic", "ConnectivityAuditReport",
    "GridSlotPlacementSolver", "HighsMilpPlacementSolver", "LayoutMetrics",
    "PLACEMENT_SOLVER_ENTRY_POINT_GROUP", "PlacementResult", "PlacementSolver",
    "SCHEMATIC_COMPILER_ENTRY_POINT_GROUP",
    "SchematicCompilerPlugin", "SchematicCompilerUnavailableError", "SimulatedAnnealingPlacementSolver", "audit_svg_connectivity",
    "compile_schematic", "discover_placement_solvers", "discover_schematic_compilers", "get_schematic_compiler",
    "list_schematic_compilers", "register_schematic_compiler", "render_module_svg",
]
