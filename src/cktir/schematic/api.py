"""Stable slim compiler boundary (API v2) for external schematic plugins such as cktir-flow."""
from __future__ import annotations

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

__all__ = [
    "API_VERSION",
    "CompiledSchematic",
    "ConnectivityAuditReport",
    "LayoutMetrics",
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
]
