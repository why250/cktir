"""Schematic layout quality metrics, data structures, and placement solver protocol."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Protocol

from ..model import Module
from ..motifs import Motif, SchematicBox
from ..symbols import SymbolRender


@dataclass(frozen=True)
class LayoutMetrics:
    """Quantitative 8-dimensional schematic layout quality metrics."""

    device_count: int
    instance_count: int
    motif_count: int
    device_overlaps: int
    total_wire_length: float
    wire_bends: int
    layout_score: float
    area_utilization: float = 0.0
    aspect_ratio: float = 1.0
    distant_net_stubs: int = 0
    wire_device_crossings: int = 0
    label_collisions: int = 0
    connectivity_opens: int = 0
    connectivity_shorts: int = 0
    floating_ports: int = 0
    viewbox_clipping: int = 0
    inverted_above_vdd: int = 0
    audited_metrics: tuple[str, ...] = ()

    @property
    def hard_gates_passed(self) -> bool:
        """Return True iff all zero-tolerance geometric & connectivity hard gates pass."""
        return (
            self.device_overlaps == 0
            and self.wire_device_crossings == 0
            and self.label_collisions == 0
            and self.connectivity_opens == 0
            and self.connectivity_shorts == 0
            and self.floating_ports == 0
            and self.viewbox_clipping == 0
            and self.inverted_above_vdd == 0
        )

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable dictionary of layout quality metrics."""
        data = asdict(self)
        data["hard_gates_passed"] = self.hard_gates_passed
        return data


@dataclass(frozen=True)
class ConnectivityAuditReport:
    """Result of zero-trust geometric connectivity reconstruction over emitted SVG."""

    opens: tuple[str, ...]
    shorts: tuple[tuple[str, str], ...]
    passed: bool
    floating_ports: tuple[str, ...] = ()


@dataclass
class CompiledSchematic:
    """Complete compiled schematic result including SVG, motifs, Box IR, and quality metrics."""

    svg: str
    motifs: list[Motif] = field(default_factory=list)
    metrics: LayoutMetrics = field(default_factory=lambda: LayoutMetrics(0, 0, 0, 0, 0.0, 0, 100.0))
    boxes: list[SchematicBox] = field(default_factory=list)
    pin_coords: dict[tuple[str, str], tuple[float, float]] = field(default_factory=dict)
    solver_used: str = ""
    fallback_reason: str = ""


@dataclass
class PlacementResult:
    """Output of a P3-P4 PlacementSolver."""

    placed_devs: dict[str, SymbolRender] = field(default_factory=dict)
    placed_insts: dict[str, SymbolRender] = field(default_factory=dict)
    local_right_ports: dict[str, tuple[float, float]] = field(default_factory=dict)
    local_left_ports: dict[str, tuple[float, float]] = field(default_factory=dict)
    box_internal_svg: list[str] = field(default_factory=list)
    box_routed_pairs: set[tuple[str, str, str]] = field(default_factory=set)  # (net, ref_a, ref_b)


class PlacementSolver(Protocol):
    """Pluggable placement solver protocol (stdlib default; optional MILP extras)."""

    def solve(
        self, module: Module, motifs: list[Motif], boxes: list[SchematicBox], power_rails: set[str],
        ground_rails: set[str],
    ) -> PlacementResult: ...


def _bboxes_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _count_overlaps(bboxes: list[tuple[float, float, float, float]]) -> int:
    overlaps = 0
    for i in range(len(bboxes)):
        for j in range(i + 1, len(bboxes)):
            if _bboxes_overlap(bboxes[i], bboxes[j]):
                overlaps += 1
    return overlaps


def _ground_flag_bbox(x: float, y: float) -> tuple[float, float, float, float]:
    """Tight visual bounding box for a ground symbol below its pin anchor (x, y)."""
    return (x - 13.0, y + 6.0, x + 13.0, y + 36.0)


def _power_flag_bbox(x: float, y: float) -> tuple[float, float, float, float]:
    """Tight visual bounding box for a power symbol above its pin anchor (x, y)."""
    return (x - 13.0, y - 28.0, x + 13.0, y - 6.0)


def _port_badge_bbox(x: float, y: float, label: str, *, side: str = "left") -> tuple[float, float, float, float]:
    """Tight visual bounding box for a directional port badge excluding its tip anchor (x, y)."""
    body_w = max(46.0, min(72.0, len(label) * 7.0 + 16.0))
    tip = 9.0
    if side == "left":
        return (x - tip - body_w, y - 9.0, x - 1.0, y + 9.0)
    return (x + 1.0, y - 9.0, x + tip + body_w, y + 9.0)


def _compute_compactness_metrics(bboxes: list[tuple[float, float, float, float]]) -> tuple[float, float]:
    """Return (area_utilization, aspect_ratio) over the placed symbol envelope."""
    if not bboxes:
        return 0.0, 1.0
    min_x = min(b[0] for b in bboxes)
    min_y = min(b[1] for b in bboxes)
    max_x = max(b[2] for b in bboxes)
    max_y = max(b[3] for b in bboxes)
    env_w = max(1.0, max_x - min_x)
    env_h = max(1.0, max_y - min_y)
    symbol_area = sum(max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1]) for b in bboxes)
    utilization = min(1.0, symbol_area / (env_w * env_h))
    aspect = max(env_w / env_h, env_h / env_w)
    return round(utilization, 3), round(aspect, 2)
