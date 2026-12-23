"""Schematic layout quality metrics and compiled schematic data structures."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from ..motifs import Motif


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
    tier1_distant_stubs: int | None = None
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
    """Complete compiled schematic result including SVG, motifs, boxes, and quality metrics."""

    svg: str
    motifs: list[Motif] = field(default_factory=list)
    metrics: LayoutMetrics = field(default_factory=lambda: LayoutMetrics(0, 0, 0, 0, 0.0, 0, 100.0))
    boxes: list[Any] = field(default_factory=list)
    pin_coords: dict[tuple[str, str], tuple[float, float]] = field(default_factory=dict)
    solver_used: str = ""
    fallback_reason: str = ""
