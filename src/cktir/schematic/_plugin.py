"""Pluggable SchematicCompilerPlugin protocol, entry-point registry, and thin audited dispatch."""
from __future__ import annotations

import inspect
from collections.abc import Mapping
from dataclasses import replace
from importlib.metadata import entry_points
from typing import Any, Protocol, runtime_checkable

from ..model import Module
from ._audit import audit_svg_connectivity
from ._metrics import CompiledSchematic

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
        if _COMPILERS:
            return _COMPILERS[sorted(_COMPILERS)[0]]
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


def compile_schematic(
    module: Module,
    *,
    dc_op: Mapping[str, float] | None = None,
    instance_prefix: str = "",
    solver: str | None = None,
    max_stub_span_x: float | None = None,
    compiler: str | SchematicCompilerPlugin | None = "default",
) -> CompiledSchematic:
    """Compile a CktIR Module via a registered schematic compiler plugin and run zero-trust connectivity audit."""
    plugin = get_schematic_compiler(compiler or "default") if isinstance(compiler, str) or compiler is None else compiler
    solver_name = solver if isinstance(solver, str) and solver else "default"
    kwargs: dict[str, Any] = {"dc_op": dc_op, "solver": solver_name}
    sig = inspect.signature(plugin.compile)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_varkw or "instance_prefix" in sig.parameters:
        kwargs["instance_prefix"] = instance_prefix
    if has_varkw or "max_stub_span_x" in sig.parameters:
        kwargs["max_stub_span_x"] = max_stub_span_x

    compiled = plugin.compile(module, **kwargs)
    audit = audit_svg_connectivity(compiled, module)
    merged_audited = tuple(
        dict.fromkeys(
            (*compiled.metrics.audited_metrics, "connectivity_opens", "connectivity_shorts", "floating_ports")
        )
    )
    compiled.metrics = replace(
        compiled.metrics,
        connectivity_opens=len(audit.opens),
        connectivity_shorts=len(audit.shorts),
        floating_ports=len(audit.floating_ports),
        audited_metrics=merged_audited,
    )
    if not compiled.solver_used:
        compiled.solver_used = solver_name or "default"
    return compiled


def render_module_svg(
    module: Module,
    *,
    dc_op: Mapping[str, float] | None = None,
    instance_prefix: str = "",
    solver: str | None = None,
    max_stub_span_x: float | None = None,
    compiler: str | SchematicCompilerPlugin | None = "default",
) -> str:
    """Compile a CktIR Module and return the rendered SVG string."""
    return compile_schematic(
        module,
        dc_op=dc_op,
        instance_prefix=instance_prefix,
        solver=solver,
        max_stub_span_x=max_stub_span_x,
        compiler=compiler,
    ).svg
