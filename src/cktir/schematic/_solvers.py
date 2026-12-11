"""Plugin-delegating SA and HiGHS MILP placement solver shims with standalone Grid fallback."""
from __future__ import annotations

from ..model import Module
from ..motifs import Motif, SchematicBox
from ._placement import GridSlotPlacementSolver, PlacementResult


def _load_flow_solver(name: str):
    try:
        from cktir_flow import solvers as flow_solvers  # type: ignore[import-not-found]
        return getattr(flow_solvers, name, None)
    except ImportError:
        return None


class SimulatedAnnealingPlacementSolver:
    """Delegates to `cktir_flow.solvers.SimulatedAnnealingPlacementSolver` when installed; Grid fallback standalone."""

    def __init__(self, *, seed: int = 42, iterations: int = 120) -> None:
        self.seed = seed
        self.iterations = max(0, iterations)

    def solve(
        self, module: Module, motifs: list[Motif], boxes: list[SchematicBox],
        power_rails: set[str], ground_rails: set[str],
    ) -> PlacementResult:
        cls = _load_flow_solver("SimulatedAnnealingPlacementSolver")
        if cls is not None:
            return cls(seed=self.seed, iterations=self.iterations).solve(
                module, motifs, boxes, power_rails, ground_rails
            )
        return GridSlotPlacementSolver().solve(module, motifs, boxes, power_rails, ground_rails)


class HighsMilpPlacementSolver:
    """Delegates to `cktir_flow.solvers.HighsMilpPlacementSolver` when installed; Grid fallback standalone."""

    def __init__(self, *, time_limit_s: float = 2.0) -> None:
        self.time_limit_s = time_limit_s

    def solve(
        self, module: Module, motifs: list[Motif], boxes: list[SchematicBox],
        power_rails: set[str], ground_rails: set[str],
    ) -> PlacementResult:
        cls = _load_flow_solver("HighsMilpPlacementSolver")
        if cls is not None:
            return cls(time_limit_s=self.time_limit_s).solve(module, motifs, boxes, power_rails, ground_rails)
        return GridSlotPlacementSolver().solve(module, motifs, boxes, power_rails, ground_rails)
