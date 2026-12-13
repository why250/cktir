"""Minimal CktIR schematic compiler plugin contract and zero-trust connectivity auditor."""
from __future__ import annotations

from ._audit import _parse_svg_path_segments, audit_svg_connectivity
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

__all__ = [
    "CompiledSchematic",
    "ConnectivityAuditReport",
    "LayoutMetrics",
    "SCHEMATIC_COMPILER_ENTRY_POINT_GROUP",
    "SchematicCompilerPlugin",
    "SchematicCompilerUnavailableError",
    "_parse_svg_path_segments",
    "audit_svg_connectivity",
    "compile_schematic",
    "discover_schematic_compilers",
    "get_schematic_compiler",
    "list_schematic_compilers",
    "register_schematic_compiler",
    "render_module_svg",
]
