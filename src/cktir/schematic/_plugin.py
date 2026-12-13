"""Pluggable SchematicCompilerPlugin protocol and entry-point registry."""
from __future__ import annotations

from collections.abc import Mapping
from importlib.metadata import entry_points
from typing import Any, Protocol, runtime_checkable

from ..model import Module
from ._metrics import CompiledSchematic, PlacementSolver

SCHEMATIC_COMPILER_ENTRY_POINT_GROUP = "cktir.schematic_compilers"


class SchematicCompilerUnavailableError(RuntimeError):
    """Raised when schematic rendering is requested but no compiler plugin is registered."""


@runtime_checkable
class SchematicCompilerPlugin(Protocol):
    """Protocol implemented by any CktIR schematic compiler / renderer plugin."""

    name: str

    def compile(
        self, module: Module, *, dc_op: Mapping[str, float] | None = None, solver: str = "default",
    ) -> CompiledSchematic:
        """Compile a CktIR Module into a routed schematic with quality metrics."""


class BuiltinSchematicCompiler:
    """Zero-dependency built-in CktIR analog schematic SVG compiler."""

    name = "builtin"

    def compile(
        self, module: Module, *, dc_op: Mapping[str, float] | None = None, solver: PlacementSolver | str = "default",
        instance_prefix: str = "", max_stub_span_x: float | None = None,
    ) -> CompiledSchematic:
        from ._compiler import compile_schematic

        return compile_schematic(
            module, dc_op=dc_op, instance_prefix=instance_prefix, solver=solver, max_stub_span_x=max_stub_span_x,
        )


_COMPILERS: dict[str, SchematicCompilerPlugin] = {}
_DISCOVERED = False


def register_schematic_compiler(plugin: SchematicCompilerPlugin) -> None:
    """Register a schematic compiler plugin under its lowercase name."""
    _COMPILERS[plugin.name.strip().lower()] = plugin


def discover_schematic_compilers(*, force: bool = False) -> list[str]:
    """Discover and register external schematic compilers declared via Python entry_points."""
    global _DISCOVERED
    if _DISCOVERED and not force:
        return sorted(_COMPILERS)
    _DISCOVERED = True
    for ep in entry_points(group=SCHEMATIC_COMPILER_ENTRY_POINT_GROUP):
        key = ep.name.strip().lower()
        if key in _COMPILERS and not force:
            continue
        loaded: Any = ep.load()
        plugin = loaded() if callable(loaded) and not hasattr(loaded, "compile") else loaded
        if isinstance(loaded, type):
            plugin = loaded()
        register_schematic_compiler(plugin)
    return sorted(_COMPILERS)


def get_schematic_compiler(name: str = "default") -> SchematicCompilerPlugin:
    """Retrieve a registered schematic compiler plugin by name (auto-discovering entry_points if needed)."""
    discover_schematic_compilers()
    key = name.strip().lower()
    if key in ("", "default"):
        if "flow" in _COMPILERS:
            return _COMPILERS["flow"]
        external = sorted(k for k in _COMPILERS if k != "builtin")
        if external:
            return _COMPILERS[external[0]]
        if "builtin" in _COMPILERS:
            return _COMPILERS["builtin"]
        raise SchematicCompilerUnavailableError(
            'No schematic compiler plugin is installed. Install one with: pip install "cktir[schematic]"'
        )
    if key not in _COMPILERS:
        if not _COMPILERS:
            raise SchematicCompilerUnavailableError(
                f'Schematic compiler "{name}" is unavailable because no compiler plugins are installed. '
                'Install one with: pip install "cktir[schematic]"'
            )
        raise KeyError(f"Unknown schematic compiler '{name}'. Available: {sorted(_COMPILERS)}")
    return _COMPILERS[key]


def list_schematic_compilers() -> list[str]:
    """Return sorted names of registered schematic compilers."""
    discover_schematic_compilers()
    return sorted(_COMPILERS)


register_schematic_compiler(BuiltinSchematicCompiler())
