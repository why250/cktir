"""Plugin-delegating SA and HiGHS MILP placement solver shims with standalone Grid fallback."""
from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
from typing import Any

from ..model import Module
from ..motifs import Motif, SchematicBox
from ._placement import GridSlotPlacementSolver, PlacementResult

PLACEMENT_SOLVER_ENTRY_POINT_GROUP = "cktir.placement_solvers"


def discover_placement_solvers() -> dict[str, Any]:
    """Discover external placement solver factories registered under `cktir.placement_solvers`."""
    eps = importlib.metadata.entry_points()
    group_eps = eps.select(group=PLACEMENT_SOLVER_ENTRY_POINT_GROUP) if hasattr(eps, "select") else eps.get(
        PLACEMENT_SOLVER_ENTRY_POINT_GROUP, ()
    )
    found: dict[str, Any] = {}
    for ep in group_eps:
        key = ep.name.strip().lower()
        try:
            found[key] = ep.load()
        except Exception as exc:
            raise RuntimeError(
                f"Failed to load placement solver plugin '{ep.name}' ({ep.value}): {exc}"
            ) from exc
    return found


def _load_flow_solver(name: str, *, key: str = "") -> tuple[Any | None, str]:
    """Resolve solver factory via `cktir.placement_solvers` entry points, then legacy `cktir_flow.solvers`.

    Returns `(factory_or_none, fallback_reason)`.
    Raises `RuntimeError` if an installed entry point or installed `cktir_flow` package fails to import.
    """
    ep_key = key.strip().lower()
    if ep_key:
        discovered = discover_placement_solvers()
        if ep_key in discovered:
            return discovered[ep_key], ""

    try:
        spec = importlib.util.find_spec("cktir_flow.solvers")
    except ModuleNotFoundError:
        spec = None
    if spec is None:
        return (
            None,
            f"optional_plugin_absent: no '{ep_key or name}' entry point in '{PLACEMENT_SOLVER_ENTRY_POINT_GROUP}' "
            "and 'cktir_flow.solvers' is not installed; fell back to grid",
        )
    try:
        flow_solvers = importlib.import_module("cktir_flow.solvers")
    except Exception as exc:
        raise RuntimeError(f"Installed 'cktir_flow.solvers' failed to import while resolving '{name}': {exc}") from exc

    cls = getattr(flow_solvers, name, None)
    if cls is None:
        return (
            None,
            f"solver_not_exported: 'cktir_flow.solvers' does not provide '{name}'; fell back to grid",
        )
    return cls, ""


class SimulatedAnnealingPlacementSolver:
    """Delegates to `cktir.placement_solvers['sa']` or `cktir_flow.solvers` when installed; Grid fallback standalone."""

    def __init__(self, *, seed: int = 42, iterations: int = 120) -> None:
        self.seed = seed
        self.iterations = max(0, iterations)
        self.last_solver_used: str = ""
        self.last_fallback_reason: str = ""

    def solve(
        self, module: Module, motifs: list[Motif], boxes: list[SchematicBox],
        power_rails: set[str], ground_rails: set[str],
    ) -> PlacementResult:
        cls, reason = _load_flow_solver("SimulatedAnnealingPlacementSolver", key="sa")
        if cls is not None:
            self.last_solver_used = "sa"
            self.last_fallback_reason = ""
            return cls(seed=self.seed, iterations=self.iterations).solve(
                module, motifs, boxes, power_rails, ground_rails
            )
        self.last_solver_used = "grid"
        self.last_fallback_reason = reason
        return GridSlotPlacementSolver().solve(module, motifs, boxes, power_rails, ground_rails)


class HighsMilpPlacementSolver:
    """Delegates to `cktir.placement_solvers['milp']` or `cktir_flow.solvers` when installed; Grid fallback standalone."""

    def __init__(self, *, time_limit_s: float = 2.0) -> None:
        self.time_limit_s = time_limit_s
        self.last_solver_used: str = ""
        self.last_fallback_reason: str = ""

    def solve(
        self, module: Module, motifs: list[Motif], boxes: list[SchematicBox],
        power_rails: set[str], ground_rails: set[str],
    ) -> PlacementResult:
        cls, reason = _load_flow_solver("HighsMilpPlacementSolver", key="milp")
        if cls is not None:
            self.last_solver_used = "milp"
            self.last_fallback_reason = ""
            return cls(time_limit_s=self.time_limit_s).solve(module, motifs, boxes, power_rails, ground_rails)
        self.last_solver_used = "grid"
        self.last_fallback_reason = reason
        return GridSlotPlacementSolver().solve(module, motifs, boxes, power_rails, ground_rails)
