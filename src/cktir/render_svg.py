"""Topology-aware analog schematic SVG compiler (Box IR + P1-P7 + state-aware orthogonal A*)."""
from __future__ import annotations

import heapq
import math
import random
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from html import escape
from typing import Protocol

from .model import Device, Module
from .motifs import (
    Motif,
    SchematicBox,
    build_box_ir,
    classify_rails,
    detect_motifs,
    find_symmetry_safe_feedback_nets,
)
from .symbols import (
    SymbolRender,
    draw_bjt,
    draw_ground_flag,
    draw_mosfet,
    draw_port_badge,
    draw_power_flag,
    draw_subckt_block,
    draw_two_terminal,
)

_DISTANT_SPAN_X = 360.0
_DISTANT_MANHATTAN = 520.0
_ASTAR_GRID = 20.0
_ASTAR_MAX_EXPANSIONS = 25000
_ASTAR_STEP_COST = 1.0
_ASTAR_BEND_COST = 3.0
_ASTAR_WIRE_CROSS_COST = 5.0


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
        )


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
        self,
        module: Module,
        motifs: list[Motif],
        boxes: list[SchematicBox],
        power_rails: set[str],
        ground_rails: set[str],
    ) -> PlacementResult: ...


def _device_subtitle(dev: Device) -> str:
    if dev.kind in ("nmos", "pmos"):
        w = dev.params.get("w", "?")
        length = dev.params.get("l", "?")
        mult = f" m={dev.params['m']}" if "m" in dev.params else ""
        return f"{w}/{length}{mult}"
    if dev.value:
        return dev.value
    if "dc" in dev.params:
        return f"DC {dev.params['dc']}"
    if "md" in dev.params:
        return dev.params["md"]
    return dev.variant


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


def _segment_hits_box(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    box: tuple[float, float, float, float],
    *,
    inset: float = 10.0,
) -> bool:
    """Return True if an orthogonal segment passes through the interior of an obstacle box."""
    ox1, oy1, ox2, oy2 = box
    ix1, iy1, ix2, iy2 = ox1 + inset, oy1 + inset, ox2 - inset, oy2 - inset
    if ix1 >= ix2 or iy1 >= iy2:
        return False
    sx1, sx2 = min(x1, x2), max(x1, x2)
    sy1, sy2 = min(y1, y2), max(y1, y2)
    if abs(y1 - y2) < 0.5:
        return (iy1 < y1 < iy2) and (sx2 > ix1 and sx1 < ix2)
    if abs(x1 - x2) < 0.5:
        return (ix1 < x1 < ix2) and (sy2 > iy1 and sy1 < iy2)
    return False


def _segment_hits_any_obstacle(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    obstacles: list[tuple[float, float, float, float]],
    aux_obstacles: list[tuple[float, float, float, float]] | None = None,
) -> bool:
    """Check segment against device/instance bodies (10px inset) and flag/port obstacles (1px inset)."""
    if any(_segment_hits_box(x1, y1, x2, y2, box) for box in obstacles):
        return True
    if aux_obstacles:
        return any(_segment_hits_box(x1, y1, x2, y2, box, inset=1.0) for box in aux_obstacles)
    return False


def _count_wire_crossings(
    segments: list[tuple[float, float, float, float]],
    obstacles: list[tuple[float, float, float, float]],
    *,
    aux_obstacles: list[tuple[float, float, float, float]] | None = None,
) -> int:
    crossings = 0
    for x1, y1, x2, y2 in segments:
        if _segment_hits_any_obstacle(x1, y1, x2, y2, obstacles, aux_obstacles):
            crossings += 1
    return crossings


def _segment_hits_other_pin(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    other_pins: list[tuple[float, float]],
    tol: float = 3.5,
) -> bool:
    """Return True if an orthogonal segment passes over or ends on an unrelated pin."""
    if not other_pins:
        return False
    sx1, sx2 = min(x1, x2), max(x1, x2)
    sy1, sy2 = min(y1, y2), max(y1, y2)
    if abs(y1 - y2) < 0.5:
        return any(abs(py - y1) <= tol and (sx1 - tol <= px <= sx2 + tol) for px, py in other_pins)
    if abs(x1 - x2) < 0.5:
        return any(abs(px - x1) <= tol and (sy1 - tol <= py <= sy2 + tol) for px, py in other_pins)
    return False


def _segment_conflicts_prior_wires(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    prior_segs: list[tuple[float, float, float, float]],
    tol: float = 3.0,
) -> bool:
    """Return True if a segment collinearly overlaps or T-taps a segment of a different net."""
    if not prior_segs:
        return False
    is_h = abs(y1 - y2) < 0.5
    is_v = abs(x1 - x2) < 0.5
    sx1, sx2 = min(x1, x2), max(x1, x2)
    sy1, sy2 = min(y1, y2), max(y1, y2)
    for ax1, ay1, ax2, ay2 in prior_segs:
        ah = abs(ay1 - ay2) < 0.5
        av = abs(ax1 - ax2) < 0.5
        asx1, asx2 = min(ax1, ax2), max(ax1, ax2)
        asy1, asy2 = min(ay1, ay2), max(ay1, ay2)
        if is_h and ah:
            if abs(y1 - ay1) <= tol and sx2 >= asx1 - tol and sx1 <= asx2 + tol:
                return True
        elif is_v and av:
            if abs(x1 - ax1) <= tol and sy2 >= asy1 - tol and sy1 <= asy2 + tol:
                return True
        elif is_h and av:
            # Endpoint of H touching V (T-tap) or endpoint of V touching H (T-tap)
            if (abs(x1 - ax1) <= tol or abs(x2 - ax1) <= tol) and (asy1 - tol <= y1 <= asy2 + tol):
                return True
            if (abs(ay1 - y1) <= tol or abs(ay2 - y1) <= tol) and (sx1 - tol <= ax1 <= sx2 + tol):
                return True
        elif is_v and ah:
            if (abs(y1 - ay1) <= tol or abs(y2 - ay1) <= tol) and (asx1 - tol <= x1 <= asx2 + tol):
                return True
            if (abs(ax1 - x1) <= tol or abs(ax2 - x1) <= tol) and (sy1 - tol <= ay1 <= sy2 + tol):
                return True
    return False


def _compute_compactness_metrics(
    bboxes: list[tuple[float, float, float, float]],
) -> tuple[float, float]:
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


def _render_device_symbol(
    dev: Device,
    cx: float,
    cy: float,
    *,
    flip_x: bool = False,
    horizontal: bool = False,
) -> SymbolRender:
    title = f"{dev.ref} ({dev.kind}.{dev.variant})"
    sub = _device_subtitle(dev)
    if dev.kind in ("nmos", "pmos"):
        return draw_mosfet(cx, cy, kind=dev.kind, ref=dev.ref, title=title, subtitle=sub, flip_x=flip_x)
    if dev.kind in ("npn", "pnp"):
        return draw_bjt(cx, cy, kind=dev.kind, ref=dev.ref, title=title, subtitle=sub, flip_x=flip_x)
    return draw_two_terminal(cx, cy, kind=dev.kind, ref=dev.ref, title=title, subtitle=sub, horizontal=horizontal)


def _channel_axis_dx(dev: Device, *, flip_x: bool = False) -> float:
    """Return horizontal offset from symbol center to drain-source / collector-emitter conduction axis."""
    if dev.kind in ("nmos", "pmos", "npn", "pnp"):
        return -16.0 if flip_x else 16.0
    return 0.0


def _pick_clear_trunk_y(
    candidate_y: float,
    min_x: float,
    max_x: float,
    obstacles: list[tuple[float, float, float, float]],
    points: list[tuple[float, float]] | None = None,
    *,
    other_pins: list[tuple[float, float]] | None = None,
    prior_segs: list[tuple[float, float, float, float]] | None = None,
    aux_obstacles: list[tuple[float, float, float, float]] | None = None,
) -> float:
    """Shift a horizontal routing trunk Y away from device bodies, flags/ports, unrelated pins, and prior wires."""
    opins = other_pins or []
    psegs = prior_segs or []
    aobs = aux_obstacles or []

    def _hits(y: float) -> bool:
        if _segment_hits_other_pin(min_x, y, max_x, y, opins):
            return True
        if _segment_conflicts_prior_wires(min_x, y, max_x, y, psegs):
            return True
        if _segment_hits_any_obstacle(min_x, y, max_x, y, obstacles, aobs):
            return True
        if points:
            for px, py in points:
                if abs(py - y) >= 0.5:
                    if _segment_hits_any_obstacle(px, py, px, y, obstacles, aobs):
                        return True
                    if _segment_hits_other_pin(px, py, px, y, opins):
                        return True
                    if _segment_conflicts_prior_wires(px, py, px, y, psegs):
                        return True
        return False

    if not _hits(candidate_y):
        return candidate_y
    candidates: list[float] = [
        candidate_y + d
        for d in (14.0, -14.0, 24.0, -24.0, 36.0, -36.0, 48.0, -48.0, 64.0, -64.0, 84.0, -84.0, 108.0, -108.0, 140.0, -140.0)
    ]
    if obstacles:
        top_y = min(b[1] for b in obstacles)
        bot_y = max(b[3] for b in obstacles)
        for off in (22.0, 34.0, 46.0, 58.0):
            candidates.append(top_y - off)
            candidates.append(bot_y + off)
    for cand in candidates:
        if not _hits(cand):
            return cand
    return candidate_y


def _place_label_clear(
    lx: float,
    ly: float,
    text: str,
    obstacles: list[tuple[float, float, float, float]],
    used_labels: list[tuple[float, float, float, float]],
) -> tuple[float, float, tuple[float, float, float, float]]:
    """Find a non-overlapping position for a net label."""
    w = max(22.0, len(text) * 5.6 + 6.0)
    h = 12.0
    for dy in (-6.0, 14.0, -18.0, 26.0, -30.0, 38.0):
        for dx in (0.0, 28.0, -28.0, 56.0, -56.0):
            cx, cy = lx + dx, ly + dy
            box = (cx - w / 2.0, cy - h + 2.0, cx + w / 2.0, cy + 2.0)
            if not any(_bboxes_overlap(box, ob) for ob in obstacles) and not any(
                _bboxes_overlap(box, lb) for lb in used_labels
            ):
                used_labels.append(box)
                return cx, cy, box
    box = (lx - w / 2.0, ly - h - 4.0, lx + w / 2.0, ly - 4.0)
    used_labels.append(box)
    return lx, ly - 6.0, box


def _render_distant_stubs(
    net: str,
    points: list[tuple[float, float]],
    *,
    stroke: str,
    dc_val: float | None = None,
    obstacles: list[tuple[float, float, float, float]] | None = None,
    used_labels: list[tuple[float, float, float, float]] | None = None,
    other_pins: list[tuple[float, float]] | None = None,
    prior_segs: list[tuple[float, float, float, float]] | None = None,
    aux_obstacles: list[tuple[float, float, float, float]] | None = None,
) -> tuple[list[str], float, int, list[tuple[float, float, float, float]]]:
    """Emit short local labeled stubs clear of obstacles, flags/ports, and prior labels."""
    svg: list[str] = []
    subpaths: list[str] = []
    segs: list[tuple[float, float, float, float]] = []
    wire_len = 0.0
    stub_len = 14.0
    obs = obstacles or []
    aobs = aux_obstacles or []
    all_obs_for_lbl = obs + aobs
    opins = other_pins or []
    psegs = prior_segs or []
    ulabels = used_labels if used_labels is not None else []
    # Join vertically stacked co-located pins (e.g. M5.D-M3.D, M3.S-M1.D) with one clean vertical wire + shared pill
    consumed: set[int] = set()
    for i in range(len(points)):
        if i in consumed:
            continue
        x1, y1 = points[i]
        best_j: int | None = None
        best_dy = 165.0
        for j in range(i + 1, len(points)):
            if j in consumed:
                continue
            x2, y2 = points[j]
            dy = abs(y2 - y1)
            if abs(x1 - x2) < 1.0 and 16.0 <= dy <= best_dy:
                if (
                    not _segment_hits_any_obstacle(x1, y1, x2, y2, obs, aobs)
                    and not _segment_hits_other_pin(x1, y1, x2, y2, opins)
                    and not _segment_conflicts_prior_wires(x1, y1, x2, y2, psegs)
                ):
                    best_j = j
                    best_dy = dy
        if best_j is not None:
            x2, y2 = points[best_j]
            base_mid_y = (y1 + y2) / 2.0
            lo_y, hi_y = min(y1, y2), max(y1, y2)
            cand_ys = [base_mid_y]
            for off in (34.0, -34.0, 22.0, -22.0):
                cy = base_mid_y + off
                if lo_y + 12.0 <= cy <= hi_y - 12.0:
                    cand_ys.append(cy)
            label_w = max(28.0, len(net) * 6.0 + 8.0)
            placed_mid = False
            for mid_y in cand_ys:
                for dx in (-1.0, 1.0):
                    ex = x1 + dx * 10.0
                    if (
                        _segment_hits_any_obstacle(x1, mid_y, ex, mid_y, obs, aobs)
                        or _segment_hits_other_pin(x1, mid_y, ex, mid_y, opins)
                        or _segment_conflicts_prior_wires(x1, mid_y, ex, mid_y, psegs)
                    ):
                        continue
                    bx = (ex + 2.0) if dx > 0 else (ex - 2.0 - label_w)
                    lbox = (bx, mid_y - 8.0, bx + label_w, mid_y + 8.0)
                    if (
                        not any(_bboxes_overlap(lbox, b) for b in all_obs_for_lbl)
                        and not any(_bboxes_overlap(lbox, lb) for lb in ulabels)
                        and not any(_segment_hits_box(sx1, sy1, sx2, sy2, lbox) for sx1, sy1, sx2, sy2 in psegs)
                    ):
                        consumed.add(i)
                        consumed.add(best_j)
                        subpaths.append(f"M {x1:.1f} {y1:.1f} L {x1:.1f} {mid_y:.1f}")
                        subpaths.append(f"M {x1:.1f} {mid_y:.1f} L {x2:.1f} {y2:.1f}")
                        subpaths.append(f"M {x1:.1f} {mid_y:.1f} L {ex:.1f} {mid_y:.1f}")
                        segs.extend([(x1, y1, x1, mid_y), (x1, mid_y, x2, y2), (x1, mid_y, ex, mid_y)])
                        wire_len += abs(y2 - y1) + 10.0
                        ulabels.append(lbox)
                        svg.append(
                            f'    <rect x="{bx:.1f}" y="{mid_y - 7.5:.1f}" width="{label_w:.1f}" height="15" rx="3" '
                            f'fill="#ecfeff" stroke="#0891b2" stroke-width="0.9"/>'
                        )
                        svg.append(
                            f'    <text x="{bx + label_w / 2:.1f}" y="{mid_y + 3.0:.1f}" text-anchor="middle" '
                            f'font-size="8.5" font-weight="600" fill="#0f766e">{escape(net)}</text>'
                        )
                        placed_mid = True
                        break
                if placed_mid:
                    break

    for idx, (px, py) in enumerate(points):
        if idx in consumed:
            continue
        label_w = max(28.0, len(net) * 6.0 + 8.0)
        chosen: tuple[float, float, float, float] | None = None  # (ex, ey, bx, by_center)
        # 1) Try zero-nudge straight stubs (14px, 24px, 34px) across all 4 directions first
        for slen in (stub_len, 24.0, 34.0, 48.0, 64.0, 84.0):
            for dx, dy in ((1.0, 0.0), (-1.0, 0.0), (0.0, -1.0), (0.0, 1.0)):
                ex, ey = px + dx * slen, py + dy * slen
                if (
                    _segment_hits_any_obstacle(px, py, ex, ey, obs, aobs)
                    or _segment_hits_other_pin(px, py, ex, ey, opins)
                    or _segment_conflicts_prior_wires(px, py, ex, ey, psegs)
                ):
                    continue
                if dx > 0:
                    bx, by_c = ex + 2.0, ey
                elif dx < 0:
                    bx, by_c = ex - 2.0 - label_w, ey
                else:
                    bx, by_c = ex - label_w / 2.0, ey + dy * 10.0
                lbox = (bx, by_c - 8.0, bx + label_w, by_c + 8.0)
                if not any(_bboxes_overlap(lbox, b) for b in all_obs_for_lbl) and not any(
                    _bboxes_overlap(lbox, lb) for lb in ulabels
                ):
                    chosen = (ex, ey, bx, by_c)
                    break
            if chosen is not None:
                break
        # 2) If all straight slots are occupied, try horizontal stub + clear vertical leader to nudged pill
        if chosen is None:
            for nudge in (-18.0, 18.0, -36.0, 36.0, -54.0, 54.0):
                for dx in (1.0, -1.0):
                    ex, ey = px + dx * stub_len, py
                    by_c = ey + nudge
                    if (
                        _segment_hits_any_obstacle(px, py, ex, ey, obs, aobs)
                        or _segment_hits_other_pin(px, py, ex, ey, opins)
                        or _segment_conflicts_prior_wires(px, py, ex, ey, psegs)
                        or _segment_hits_any_obstacle(ex, ey, ex, by_c, obs, aobs)
                        or _segment_hits_other_pin(ex, ey, ex, by_c, opins)
                        or _segment_conflicts_prior_wires(ex, ey, ex, by_c, psegs)
                    ):
                        continue
                    bx = (ex + 2.0) if dx > 0 else (ex - 2.0 - label_w)
                    lbox = (bx, by_c - 8.0, bx + label_w, by_c + 8.0)
                    if not any(_bboxes_overlap(lbox, b) for b in all_obs_for_lbl) and not any(
                        _bboxes_overlap(lbox, lb) for lb in ulabels
                    ):
                        chosen = (ex, ey, bx, by_c)
                        break
                if chosen is not None:
                    break
        if chosen is None:
            # Guaranteed clear fallback: find first non-crossing stub direction + free label slot
            ex, ey = px, py - stub_len
            for dx, dy in ((1.0, 0.0), (-1.0, 0.0), (0.0, -1.0), (0.0, 1.0)):
                tx, ty = px + dx * stub_len, py + dy * stub_len
                if (
                    not _segment_hits_any_obstacle(px, py, tx, ty, obs, aobs)
                    and not _segment_hits_other_pin(px, py, tx, ty, opins)
                    and not _segment_conflicts_prior_wires(px, py, tx, ty, psegs)
                ):
                    ex, ey = tx, ty
                    break
            bx = (ex - 2.0 - label_w) if ex < px else (ex + 2.0)
            by_c = ey
            for nudge in (0.0, -18.0, 18.0, -36.0, 36.0, -54.0, 54.0, -72.0, 72.0):
                cand = (bx, ey + nudge - 8.0, bx + label_w, ey + nudge + 8.0)
                if not any(_bboxes_overlap(cand, lb) for lb in ulabels):
                    by_c = ey + nudge
                    break
            chosen = (ex, ey, bx, by_c)

        ex, ey, bx, by_c = chosen
        ulabels.append((bx, by_c - 8.0, bx + label_w, by_c + 8.0))
        subpaths.append(f"M {px:.1f} {py:.1f} L {ex:.1f} {ey:.1f}")
        segs.append((px, py, ex, ey))
        wire_len += abs(ex - px) + abs(ey - py)
        # If the pill was nudged off-axis, extend a crisp leader only if it stays conflict-free
        if abs(by_c - ey) > 10.0 and not (
            _segment_hits_any_obstacle(ex, ey, ex, by_c, obs, aobs)
            or _segment_hits_other_pin(ex, ey, ex, by_c, opins)
            or _segment_conflicts_prior_wires(ex, ey, ex, by_c, psegs)
        ):
            subpaths.append(f"M {ex:.1f} {ey:.1f} L {ex:.1f} {by_c:.1f}")
            segs.append((ex, ey, ex, by_c))
            wire_len += abs(by_c - ey)
        svg.append(
            f'    <rect x="{bx:.1f}" y="{by_c - 8:.1f}" width="{label_w:.1f}" height="16" rx="3" '
            f'fill="#ecfeff" stroke="#0891b2" stroke-width="0.9"/>'
        )
        svg.append(
            f'    <text x="{bx + label_w / 2:.1f}" y="{by_c + 3:.1f}" text-anchor="middle" '
            f'font-size="9" font-weight="bold" fill="#0f766e">{escape(net)}</text>'
        )
        if idx == 0 and dc_val is not None:
            svg.append(
                f'    <text x="{bx + label_w + 6:.1f}" y="{by_c + 3:.1f}" '
                f'font-size="9" font-weight="bold" fill="#15803d">{dc_val:.2f}V</text>'
            )
    if subpaths:
        svg.insert(
            0,
            f'    <path d="{" ".join(subpaths)}" fill="none" stroke="{stroke}" '
            f'stroke-width="1.8" stroke-linecap="butt" stroke-linejoin="miter"/>',
        )
    return svg, wire_len, 0, segs


def _astar_pair_orthogonal(
    start: tuple[float, float],
    goal: tuple[float, float],
    obstacles: list[tuple[float, float, float, float]],
    occupancy: dict[tuple[int, int], int],
    bounds: tuple[float, float, float, float],
    *,
    other_pins: list[tuple[float, float]] | None = None,
    prior_segs: list[tuple[float, float, float, float]] | None = None,
    aux_obstacles: list[tuple[float, float, float, float]] | None = None,
    history_cost: Mapping[tuple[int, int], float] | None = None,
    max_expansions: int = _ASTAR_MAX_EXPANSIONS,
) -> list[tuple[float, float]] | None:
    """State-aware orthogonal A* on 20px grid with off-grid pin snap stubs and legal perpendicular wire crossings."""
    step = _ASTAR_GRID
    opins = other_pins or []
    psegs = prior_segs or []
    aobs = aux_obstacles or []
    min_gx = int(bounds[0] // step) - 4
    min_gy = int(bounds[1] // step) - 4
    max_gx = int(bounds[2] // step) + 4
    max_gy = int(bounds[3] // step) + 4

    # Pre-rasterize unrelated pins & prior wire segments onto the 20px grid
    pin_cells: set[tuple[int, int]] = set()
    for px, py in opins:
        gx_p, gy_p = round(px / step), round(py / step)
        if abs(gx_p * step - px) <= 3.5 and abs(gy_p * step - py) <= 3.5:
            pin_cells.add((gx_p, gy_p))

    prior_h_cells: set[tuple[int, int]] = set()
    prior_v_cells: set[tuple[int, int]] = set()
    prior_end_cells: set[tuple[int, int]] = set()
    prior_h_segs: list[tuple[float, float, float]] = []  # (y, min_x, max_x)
    prior_v_segs: list[tuple[float, float, float]] = []  # (x, min_y, max_y)
    for ax1, ay1, ax2, ay2 in psegs:
        for ex, ey in ((ax1, ay1), (ax2, ay2)):
            gxe, gye = round(ex / step), round(ey / step)
            if abs(gxe * step - ex) <= 3.5 and abs(gye * step - ey) <= 3.5:
                prior_end_cells.add((gxe, gye))
        if abs(ay1 - ay2) < 0.5:
            lo_x, hi_x = min(ax1, ax2), max(ax1, ax2)
            prior_h_segs.append((ay1, lo_x, hi_x))
            gy_line = round(ay1 / step)
            if abs(gy_line * step - ay1) <= 3.5:
                for ix in range(math.floor((lo_x - 3.0) / step), math.ceil((hi_x + 3.0) / step) + 1):
                    prior_h_cells.add((ix, gy_line))
        elif abs(ax1 - ax2) < 0.5:
            lo_y, hi_y = min(ay1, ay2), max(ay1, ay2)
            prior_v_segs.append((ax1, lo_y, hi_y))
            gx_line = round(ax1 / step)
            if abs(gx_line * step - ax1) <= 3.5:
                for iy in range(math.floor((lo_y - 3.0) / step), math.ceil((hi_y + 3.0) / step) + 1):
                    prior_v_cells.add((gx_line, iy))

    prior_wire_cells = prior_h_cells | prior_v_cells

    def _stub_valid(pts: list[tuple[float, float]]) -> bool:
        for i in range(len(pts) - 1):
            x1, y1 = pts[i]
            x2, y2 = pts[i + 1]
            if abs(x1 - x2) < 0.5 and abs(y1 - y2) < 0.5:
                continue
            if _segment_hits_any_obstacle(x1, y1, x2, y2, obstacles, aobs):
                return False
            if _segment_hits_other_pin(x1, y1, x2, y2, opins):
                return False
            if _segment_conflicts_prior_wires(x1, y1, x2, y2, psegs):
                return False
        return True

    def _snap_candidates(
        pt: tuple[float, float],
    ) -> list[tuple[tuple[int, int], list[tuple[float, float]], int, float]]:
        """Return conflict-free (grid_cell, ortho_pts_from_pt_to_cell, end_dir, init_cost) candidates."""
        rx, ry = round(pt[0] / step), round(pt[1] / step)
        if abs(pt[0] - rx * step) < 0.5 and abs(pt[1] - ry * step) < 0.5:
            return [((rx, ry), [pt], -1, 0.0)]
        fx, fy = math.floor(pt[0] / step), math.floor(pt[1] / step)
        corners = sorted(
            {(fx, fy), (fx + 1, fy), (fx, fy + 1), (fx + 1, fy + 1)},
            key=lambda c: abs(c[0] * step - pt[0]) + abs(c[1] * step - pt[1]),
        )
        cands: list[tuple[tuple[int, int], list[tuple[float, float]], int, float]] = []
        for gx_c, gy_c in corners:
            if (gx_c, gy_c) in pin_cells or (gx_c, gy_c) in prior_end_cells:
                continue
            gp = (gx_c * step, gy_c * step)
            dist_cost = (abs(gp[0] - pt[0]) + abs(gp[1] - pt[1])) / step
            if abs(pt[0] - gp[0]) < 0.5:
                variants = [([pt, gp], 1, dist_cost)]
            elif abs(pt[1] - gp[1]) < 0.5:
                variants = [([pt, gp], 0, dist_cost)]
            else:
                variants = [
                    ([pt, (gp[0], pt[1]), gp], 1, dist_cost + _ASTAR_BEND_COST),
                    ([pt, (pt[0], gp[1]), gp], 0, dist_cost + _ASTAR_BEND_COST),
                ]
            for seg_pts, end_dir, cost in variants:
                if _stub_valid(seg_pts):
                    cands.append(((gx_c, gy_c), seg_pts, end_dir, cost))
        return cands

    start_cands = _snap_candidates(start)
    goal_cands = _snap_candidates(goal)
    if not start_cands or not goal_cands:
        return None

    # Map each goal grid cell to its best snap stub (reversed: grid_cell -> goal)
    goal_map: dict[tuple[int, int], list[tuple[list[tuple[float, float]], int]]] = defaultdict(list)
    for gcell, gpts, gdir, _gcost in goal_cands:
        # gpts goes goal -> gcell; reversed goes gcell -> goal; first outgoing dir from gcell is gdir
        goal_map[gcell].append((list(reversed(gpts)), gdir))
    goal_cells = list(goal_map.keys())

    def _heur(cx: int, cy: int) -> float:
        return float(min(abs(gx_t - cx) + abs(gy_t - cy) for gx_t, gy_t in goal_cells))

    # Pre-rasterize blocked grid edges & perpendicular crossing counts for O(1) A* expansion
    blocked_h_edges: set[tuple[int, int]] = set()  # (min_gx, gy) for horizontal step (min_gx, gy)-(min_gx+1, gy)
    blocked_v_edges: set[tuple[int, int]] = set()  # (gx, min_gy) for vertical step (gx, min_gy)-(gx, min_gy+1)
    cross_h_edges: dict[tuple[int, int], int] = defaultdict(int)
    cross_v_edges: dict[tuple[int, int], int] = defaultdict(int)

    for box, inset in (*((b, 10.0) for b in obstacles), *((b, 1.0) for b in aobs)):
        ix1, iy1, ix2, iy2 = box[0] + inset, box[1] + inset, box[2] - inset, box[3] - inset
        if ix1 >= ix2 or iy1 >= iy2:
            continue
        gx_lo = max(min_gx, math.floor(ix1 / step))
        gx_hi = min(max_gx, math.ceil(ix2 / step))
        gy_lo = max(min_gy, math.floor(iy1 / step))
        gy_hi = min(max_gy, math.ceil(iy2 / step))
        for gy_i in range(gy_lo, gy_hi + 1):
            yf = gy_i * step
            if iy1 < yf < iy2:
                for gx_i in range(gx_lo, gx_hi):
                    if (gx_i + 1) * step > ix1 and gx_i * step < ix2:
                        blocked_h_edges.add((gx_i, gy_i))
        for gx_i in range(gx_lo, gx_hi + 1):
            xf = gx_i * step
            if ix1 < xf < ix2:
                for gy_i in range(gy_lo, gy_hi):
                    if (gy_i + 1) * step > iy1 and gy_i * step < iy2:
                        blocked_v_edges.add((gx_i, gy_i))

    for px, py in opins:
        gy_n = round(py / step)
        if abs(gy_n * step - py) <= 3.5:
            for gx_i in range(math.floor((px - 3.5) / step), math.floor((px + 3.5) / step) + 1):
                blocked_h_edges.add((gx_i, gy_n))
        gx_n = round(px / step)
        if abs(gx_n * step - px) <= 3.5:
            for gy_i in range(math.floor((py - 3.5) / step), math.floor((py + 3.5) / step) + 1):
                blocked_v_edges.add((gx_n, gy_i))

    for vx, vy1, vy2 in prior_v_segs:
        gx_lo = math.floor((vx - 3.0) / step)
        gx_hi = math.floor((vx + 3.0) / step)
        for ey in (vy1, vy2):
            gy_e = round(ey / step)
            if abs(gy_e * step - ey) <= 3.0:
                for gx_i in range(gx_lo, gx_hi + 1):
                    blocked_h_edges.add((gx_i, gy_e))
        gx_span = math.floor(vx / step)
        if gx_span * step + 0.5 < vx < (gx_span + 1) * step - 0.5:
            for gy_i in range(math.floor(vy1 / step), math.ceil(vy2 / step) + 1):
                if vy1 + 0.5 < gy_i * step < vy2 - 0.5:
                    cross_h_edges[(gx_span, gy_i)] += 1

    for hy, hx1, hx2 in prior_h_segs:
        gy_lo = math.floor((hy - 3.0) / step)
        gy_hi = math.floor((hy + 3.0) / step)
        for ex in (hx1, hx2):
            gx_e = round(ex / step)
            if abs(gx_e * step - ex) <= 3.0:
                for gy_i in range(gy_lo, gy_hi + 1):
                    blocked_v_edges.add((gx_e, gy_i))
        gy_span = math.floor(hy / step)
        if gy_span * step + 0.5 < hy < (gy_span + 1) * step - 0.5:
            for gx_i in range(math.floor(hx1 / step), math.ceil(hx2 / step) + 1):
                if hx1 + 0.5 < gx_i * step < hx2 - 0.5:
                    cross_v_edges[(gx_i, gy_span)] += 1

    def _seg_blocked_and_cross_cost(ax: int, ay: int, bx: int, by: int, ndir: int) -> tuple[bool, float]:
        if (bx, by) in pin_cells or (bx, by) in prior_end_cells:
            return True, 0.0
        if ndir == 0:
            edge = (ax if ax < bx else bx, ay)
            if edge in blocked_h_edges or ((ax, ay) in prior_h_cells and (bx, by) in prior_h_cells):
                return True, 0.0
            crosses = cross_h_edges.get(edge, 0) + (1 if (bx, by) in prior_v_cells else 0)
            return False, crosses * _ASTAR_WIRE_CROSS_COST
        edge = (ax, ay if ay < by else by)
        if edge in blocked_v_edges or ((ax, ay) in prior_v_cells and (bx, by) in prior_v_cells):
            return True, 0.0
        crosses = cross_v_edges.get(edge, 0) + (1 if (bx, by) in prior_h_cells else 0)
        return False, crosses * _ASTAR_WIRE_CROSS_COST

    # Heap entries: (f_score, g_score, x, y, direction) where direction: 0=H, 1=V, -1=start
    open_heap: list[tuple[float, float, int, int, int]] = []
    best_g: dict[tuple[int, int, int], float] = {}
    came_from: dict[tuple[int, int, int], tuple[int, int, int]] = {}
    start_stub_by_state: dict[tuple[int, int, int], list[tuple[float, float]]] = {}

    for (sx, sy), s_pts, s_dir, s_cost in start_cands:
        st = (sx, sy, s_dir)
        if s_cost < best_g.get(st, float("inf")):
            best_g[st] = s_cost
            start_stub_by_state[st] = s_pts
            heapq.heappush(open_heap, (s_cost + _heur(sx, sy), s_cost, sx, sy, s_dir))

    expansions = 0
    goal_state: tuple[int, int, int] | None = None
    chosen_goal_stub: list[tuple[float, float]] = [goal]

    while open_heap and expansions < max_expansions:
        _f, g, cx, cy, cdir = heapq.heappop(open_heap)
        if g > best_g.get((cx, cy, cdir), float("inf")):
            continue
        if (cx, cy) in goal_map:
            matched_stub: list[tuple[float, float]] | None = None
            for g_pts, g_dir in goal_map[(cx, cy)]:
                # Never turn at (cx, cy) on top of a foreign wire cell
                if (
                    cdir != -1
                    and g_dir != -1
                    and g_dir != cdir
                    and ((cx, cy) in prior_wire_cells or occupancy.get((cx, cy), 0) > 0)
                ):
                    continue
                matched_stub = g_pts
                break
            if matched_stub is not None:
                goal_state = (cx, cy, cdir)
                chosen_goal_stub = matched_stub
                break
        expansions += 1

        cur_on_wire = (cx, cy) in prior_wire_cells or occupancy.get((cx, cy), 0) > 0
        for dx, dy, ndir in ((1, 0, 0), (-1, 0, 0), (0, 1, 1), (0, -1, 1)):
            nx, ny = cx + dx, cy + dy
            if nx < min_gx or nx > max_gx or ny < min_gy or ny > max_gy:
                continue
            # Wire pass-through invariant: never turn on top of a foreign-net conductor cell
            if cdir != -1 and ndir != cdir and cur_on_wire:
                continue
            blocked, cross_cost = _seg_blocked_and_cross_cost(cx, cy, nx, ny, ndir)
            if blocked:
                continue
            bend_cost = _ASTAR_BEND_COST if (cdir != -1 and ndir != cdir) else 0.0
            cong_cost = 2.0 * occupancy.get((nx, ny), 0) + (history_cost.get((nx, ny), 0.0) if history_cost else 0.0)
            ng = g + _ASTAR_STEP_COST + bend_cost + cross_cost + cong_cost
            nstate = (nx, ny, ndir)
            if ng < best_g.get(nstate, float("inf")):
                best_g[nstate] = ng
                came_from[nstate] = (cx, cy, cdir)
                nf = ng + _heur(nx, ny)
                heapq.heappush(open_heap, (nf, ng, nx, ny, ndir))

    if goal_state is None:
        return None

    # Reconstruct grid path
    raw_grid: list[tuple[int, int]] = []
    cur = goal_state
    while cur in came_from:
        raw_grid.append((cur[0], cur[1]))
        cur = came_from[cur]
    raw_grid.append((cur[0], cur[1]))
    raw_grid.reverse()
    start_stub = start_stub_by_state[cur]

    for pt in raw_grid:
        occupancy[pt] = occupancy.get(pt, 0) + 1

    # Assemble start snap stub + interior grid waypoints + goal snap stub
    pts: list[tuple[float, float]] = list(start_stub)
    for ix, iy in raw_grid[1:-1]:
        pts.append((ix * step, iy * step))
    if len(raw_grid) >= 2:
        pts.append((raw_grid[-1][0] * step, raw_grid[-1][1] * step))
    pts.extend(chosen_goal_stub[1:])

    # Ensure strictly orthogonal transitions & simplify collinear points
    ortho: list[tuple[float, float]] = [pts[0]]
    for pt in pts[1:]:
        prev = ortho[-1]
        if abs(prev[0] - pt[0]) >= 0.5 and abs(prev[1] - pt[1]) >= 0.5:
            ortho.append((pt[0], prev[1]))
        ortho.append(pt)

    simplified: list[tuple[float, float]] = [ortho[0]]
    for pt in ortho[1:]:
        if abs(pt[0] - simplified[-1][0]) < 0.5 and abs(pt[1] - simplified[-1][1]) < 0.5:
            continue
        if len(simplified) >= 2:
            p0, p1 = simplified[-2], simplified[-1]
            if (abs(p0[0] - p1[0]) < 0.5 and abs(p1[0] - pt[0]) < 0.5) or (
                abs(p0[1] - p1[1]) < 0.5 and abs(p1[1] - pt[1]) < 0.5
            ):
                simplified[-1] = pt
                continue
        simplified.append(pt)
    return simplified


def _route_net_orthogonal(
    net: str,
    points: list[tuple[float, float]],
    *,
    dc_val: float | None = None,
    obstacles: list[tuple[float, float, float, float]] | None = None,
    occupancy: dict[tuple[int, int], int] | None = None,
    used_labels: list[tuple[float, float, float, float]] | None = None,
    prefer_outer_lane: bool = False,
    other_pins: list[tuple[float, float]] | None = None,
    prior_segs: list[tuple[float, float, float, float]] | None = None,
    aux_obstacles: list[tuple[float, float, float, float]] | None = None,
    allow_distant_stubs: bool = True,
    min_stub_span_x: float = 900.0,
    history_cost: Mapping[tuple[int, int], float] | None = None,
    max_expansions: int = _ASTAR_MAX_EXPANSIONS,
) -> tuple[list[str], float, int, bool, list[tuple[float, float, float, float]]]:
    """Route a multi-terminal net orthogonally, escalating to state-aware A* when obstacles interfere."""
    if not points:
        return [], 0.0, 0, False, []

    svg: list[str] = []
    wire_len = 0.0
    bends = 0
    stroke = "#0369a1"
    obs = obstacles or []
    aobs = aux_obstacles or []
    opins = other_pins or []
    psegs = prior_segs or []
    occ = occupancy if occupancy is not None else {}
    ulabels = used_labels if used_labels is not None else []

    uniq: list[tuple[float, float]] = []
    for pt in points:
        if not any(abs(pt[0] - u[0]) < 0.5 and abs(pt[1] - u[1]) < 0.5 for u in uniq):
            uniq.append(pt)

    if len(uniq) == 1:
        x, y = uniq[0]
        if dc_val is not None:
            svg.append(
                f'    <text x="{x + 8:.1f}" y="{y - 6:.1f}" font-size="9" font-weight="bold" fill="#15803d">{dc_val:.2f}V</text>'
            )
        return svg, 0.0, 0, False, []

    xs = [p[0] for p in uniq]
    ys = [p[1] for p in uniq]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max_x - min_x
    manhattan = span_x + (max_y - min_y)

    if allow_distant_stubs and (span_x > min_stub_span_x or manhattan > min_stub_span_x * 1.45):
        stub_svg, stub_len, stub_bends, segs = _render_distant_stubs(
            net, uniq, stroke=stroke, dc_val=dc_val, obstacles=obs, used_labels=ulabels, other_pins=opins, prior_segs=psegs, aux_obstacles=aobs
        )
        return stub_svg, stub_len, stub_bends, True, segs

    subpaths: list[str] = []
    junction_dots: list[tuple[float, float]] = []
    segs: list[tuple[float, float, float, float]] = []

    if len(uniq) == 2:
        (x1, y1), (x2, y2) = uniq
        hits_direct = _segment_hits_any_obstacle(x1, y1, x2, y2, obs, aobs)
        if not hits_direct and (abs(x1 - x2) < 0.5 or abs(y1 - y2) < 0.5):
            subpaths.append(f"M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}")
            segs.append((x1, y1, x2, y2))
            wire_len += abs(x2 - x1) + abs(y2 - y1)
            lx, ly = (x1 + x2) / 2, (y1 + y2) / 2
        elif not hits_direct and not (
            _segment_hits_any_obstacle(x1, y1, x1, y2, obs, aobs)
            or _segment_hits_any_obstacle(x1, y2, x2, y2, obs, aobs)
            or _segment_hits_other_pin(x1, y1, x1, y2, opins)
            or _segment_hits_other_pin(x1, y2, x2, y2, opins)
            or _segment_conflicts_prior_wires(x1, y1, x1, y2, psegs)
            or _segment_conflicts_prior_wires(x1, y2, x2, y2, psegs)
        ):
            subpaths.append(f"M {x1:.1f} {y1:.1f} L {x1:.1f} {y2:.1f} L {x2:.1f} {y2:.1f}")
            segs.extend([(x1, y1, x1, y2), (x1, y2, x2, y2)])
            wire_len += abs(y2 - y1) + abs(x2 - x1)
            bends += 1
            lx, ly = (x1 + x2) / 2, y2
        elif not hits_direct and not (
            _segment_hits_any_obstacle(x1, y1, x2, y1, obs, aobs)
            or _segment_hits_any_obstacle(x2, y1, x2, y2, obs, aobs)
            or _segment_hits_other_pin(x1, y1, x2, y1, opins)
            or _segment_hits_other_pin(x2, y1, x2, y2, opins)
            or _segment_conflicts_prior_wires(x1, y1, x2, y1, psegs)
            or _segment_conflicts_prior_wires(x2, y1, x2, y2, psegs)
        ):
            subpaths.append(f"M {x1:.1f} {y1:.1f} L {x2:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}")
            segs.extend([(x1, y1, x2, y1), (x2, y1, x2, y2)])
            wire_len += abs(x2 - x1) + abs(y2 - y1)
            bends += 1
            lx, ly = (x1 + x2) / 2, y1
        else:
            trunk_y = _pick_clear_trunk_y((y1 + y2) / 2.0, min_x, max_x, obs, uniq, other_pins=opins, prior_segs=psegs, aux_obstacles=aobs)
            subpaths.append(f"M {x1:.1f} {y1:.1f} L {x1:.1f} {trunk_y:.1f} L {x2:.1f} {trunk_y:.1f} L {x2:.1f} {y2:.1f}")
            segs.extend([(x1, y1, x1, trunk_y), (x1, trunk_y, x2, trunk_y), (x2, trunk_y, x2, y2)])
            wire_len += abs(trunk_y - y1) + abs(x2 - x1) + abs(y2 - trunk_y)
            bends += 2
            lx, ly = (x1 + x2) / 2, trunk_y
    else:
        sorted_ys = sorted(ys)
        cand_y = (min(b[1] for b in obs) - 22.0) if (prefer_outer_lane and obs) else sorted_ys[len(sorted_ys) // 2]
        trunk_y = _pick_clear_trunk_y(cand_y, min_x, max_x, obs, uniq, other_pins=opins, prior_segs=psegs, aux_obstacles=aobs)
        subpaths.append(f"M {min_x:.1f} {trunk_y:.1f} L {max_x:.1f} {trunk_y:.1f}")
        segs.append((min_x, trunk_y, max_x, trunk_y))
        wire_len += max_x - min_x

        for px, py in uniq:
            if abs(py - trunk_y) >= 0.5:
                subpaths.append(f"M {px:.1f} {py:.1f} L {px:.1f} {trunk_y:.1f}")
                segs.append((px, py, px, trunk_y))
                wire_len += abs(py - trunk_y)
                bends += 1
                if min_x + 0.5 < px < max_x - 0.5:
                    junction_dots.append((px, trunk_y))
        lx, ly = (min_x + max_x) / 2, trunk_y

    def _segs_have_conflict(cand_segs: list[tuple[float, float, float, float]]) -> bool:
        if _count_wire_crossings(cand_segs, obs, aux_obstacles=aobs) > 0:
            return True
        return any(
            _segment_hits_other_pin(x1, y1, x2, y2, opins) or _segment_conflicts_prior_wires(x1, y1, x2, y2, psegs)
            for x1, y1, x2, y2 in cand_segs
        )

    # P6 Escalation: if simple trunk route hits an obstacle, unrelated pin, or prior wire, invoke A*
    if _segs_have_conflict(segs):
        bounds = (
            min([min_x] + [b[0] for b in obs]) - 100.0,
            min([min_y] + [b[1] for b in obs]) - 100.0,
            max([max_x] + [b[2] for b in obs]) + 100.0,
            max([max_y] + [b[3] for b in obs]) + 100.0,
        )
        astar_subpaths: list[str] = []
        astar_segs: list[tuple[float, float, float, float]] = []
        astar_len = 0.0
        astar_bends = 0
        astar_ok = True
        connected = [uniq[0]]
        remaining = list(uniq[1:])
        while remaining:
            # Connect nearest remaining terminal to the already-connected set
            best_pair = min(
                ((abs(a[0] - b[0]) + abs(a[1] - b[1]), a, b) for a in connected for b in remaining),
                key=lambda item: item[0],
            )
            _dist, src_pt, dst_pt = best_pair
            path = _astar_pair_orthogonal(src_pt, dst_pt, obs, occ, bounds, other_pins=opins, prior_segs=psegs, aux_obstacles=aobs, history_cost=history_cost, max_expansions=max_expansions)
            if path is None or len(path) < 2:
                astar_ok = False
                break
            pair_segs = [(path[i][0], path[i][1], path[i + 1][0], path[i + 1][1]) for i in range(len(path) - 1)]
            if _segs_have_conflict(pair_segs):
                astar_ok = False
                break
            d_str = "M " + " L ".join(f"{p[0]:.1f} {p[1]:.1f}" for p in path)
            astar_subpaths.append(d_str)
            astar_segs.extend(pair_segs)
            astar_len += sum(abs(x2 - x1) + abs(y2 - y1) for x1, y1, x2, y2 in pair_segs)
            astar_bends += max(0, len(pair_segs) - 1)
            connected.append(dst_pt)
            remaining.remove(dst_pt)

        if astar_ok and astar_segs:
            subpaths = astar_subpaths
            segs = astar_segs
            wire_len = astar_len
            bends = astar_bends
            junction_dots = []
            mid_seg = segs[len(segs) // 2]
            lx, ly = (mid_seg[0] + mid_seg[2]) / 2.0, (mid_seg[1] + mid_seg[3]) / 2.0
        else:
            stub_svg, stub_len, stub_bends, stub_segs = _render_distant_stubs(
                net, uniq, stroke=stroke, dc_val=dc_val, obstacles=obs, used_labels=ulabels, other_pins=opins, prior_segs=psegs, aux_obstacles=aobs
            )
            return stub_svg, stub_len, stub_bends, True, stub_segs

    svg.append(
        f'    <path d="{" ".join(subpaths)}" fill="none" stroke="{stroke}" '
        f'stroke-width="1.8" stroke-linecap="butt" stroke-linejoin="miter"/>'
    )
    for jx, jy in junction_dots:
        svg.append(f'    <circle cx="{jx:.1f}" cy="{jy:.1f}" r="3.2" fill="{stroke}"/>')

    nlx, nly, _lbox = _place_label_clear(lx, ly, net, obs + aobs, ulabels)
    svg.append(
        f'    <text x="{nlx:.1f}" y="{nly:.1f}" text-anchor="middle" font-size="9" fill="#0f766e">{escape(net)}</text>'
    )
    if dc_val is not None:
        svg.append(
            f'    <rect x="{nlx - 22:.1f}" y="{nly + 4:.1f}" width="44" height="14" rx="3" fill="#dcfce7" stroke="#16a34a" stroke-width="0.9"/>'
        )
        svg.append(
            f'    <text x="{nlx:.1f}" y="{nly + 14:.1f}" text-anchor="middle" font-size="9" font-weight="bold" fill="#15803d">{dc_val:.2f}V</text>'
        )

    return svg, wire_len, bends, False, segs


def _stagger_y(target_y: float, used_ys: list[float], min_gap: float = 34.0) -> float:
    y = max(92.0, target_y)
    if all(abs(y - u) >= min_gap for u in used_ys):
        used_ys.append(y)
        return y
    step = max(36.0, min_gap + 2.0)
    for k in range(1, 80):
        for sign in (1.0, -1.0):
            cand = y + sign * k * step
            if cand >= 92.0 and all(abs(cand - u) >= min_gap for u in used_ys):
                used_ys.append(cand)
                return cand
    used_ys.append(y)
    return y


def _render_unified_power_rails(
    power_pins: dict[str, list[tuple[float, float]]],
    *,
    obstacles: list[tuple[float, float, float, float]] | None = None,
    other_pins: list[tuple[float, float]] | None = None,
    flag_bboxes: list[tuple[float, float, float, float]] | None = None,
    min_active_y: float | None = None,
) -> list[str]:
    """Render a shared horizontal power bus for unobstructed top pins; use local flags when obstructed."""
    lines: list[str] = []
    obs = obstacles or []
    opins = other_pins or []
    for net, pts in sorted(power_pins.items()):
        uniq = list(dict.fromkeys(pts))
        if len(uniq) >= 2:
            rail_y = min(p[1] for p in uniq) - 24.0
            if min_active_y is not None:
                rail_y = max(86.0, min(rail_y, min_active_y - 16.0))
            bus_pts: list[tuple[float, float]] = []
            flag_pts: list[tuple[float, float]] = []
            for px, py in uniq:
                hits_obs = any(_segment_hits_box(px, py, px, rail_y, b) for b in obs)
                hits_pin = any(
                    abs(ox - px) <= 1.5 and (min(py, rail_y) - 1.5 <= oy <= max(py, rail_y) + 1.5)
                    and math.hypot(ox - px, oy - py) > 1.5
                    for ox, oy in opins
                )
                if hits_obs or hits_pin:
                    flag_pts.append((px, py))
                else:
                    bus_pts.append((px, py))
            if len(bus_pts) >= 2:
                min_x = min(p[0] for p in bus_pts) - 18.0
                max_x = max(p[0] for p in bus_pts) + 18.0
                mid_x = (min_x + max_x) / 2.0
                subpaths = [f"M {min_x:.1f} {rail_y:.1f} L {max_x:.1f} {rail_y:.1f}"]
                for px, py in bus_pts:
                    subpaths.append(f"M {px:.1f} {py:.1f} L {px:.1f} {rail_y:.1f}")
                lines.append(
                    f'    <path d="{" ".join(subpaths)}" fill="none" stroke="#dc2626" '
                    f'stroke-width="2.2" stroke-linecap="butt" stroke-linejoin="miter"/>'
                )
                lines.append(
                    f'    <text x="{mid_x:.1f}" y="{rail_y - 7:.1f}" text-anchor="middle" '
                    f'font-size="11" font-weight="bold" fill="#dc2626">{escape(net)}</text>'
                )
            else:
                flag_pts.extend(bus_pts)
            for px, py in flag_pts:
                lines.append(draw_power_flag(px, py, net))
                if flag_bboxes is not None:
                    flag_bboxes.append(_power_flag_bbox(px, py))
        elif uniq:
            px, py = uniq[0]
            lines.append(draw_power_flag(px, py, net))
            if flag_bboxes is not None:
                flag_bboxes.append(_power_flag_bbox(px, py))
    return lines


def _compute_dc_potential_rows(
    module: Module,
    motifs: list[Motif],
    power_rails: set[str],
    ground_rails: set[str],
) -> dict[str, int]:
    """Stratify devices into vertical DC-potential rows: 0 (VDD/pull-up), 1 (mid/signal), 2 (VSS/sink)."""
    adj: dict[str, set[str]] = defaultdict(set)
    for dev in module.devices.values():
        if dev.kind in ("nmos", "pmos"):
            a, b = dev.pins.get("D", ""), dev.pins.get("S", "")
        elif dev.kind in ("npn", "pnp"):
            a, b = dev.pins.get("C", ""), dev.pins.get("E", "")
        elif dev.kind == "diode":
            a, b = dev.pins.get("A", ""), dev.pins.get("K", "")
        else:
            a, b = dev.pins.get("P", ""), dev.pins.get("N", "")
        if a and b and a != b:
            adj[a].add(b)
            adj[b].add(a)

    def _bfs(seeds: set[str]) -> dict[str, int]:
        dist: dict[str, int] = {s: 0 for s in seeds}
        queue = list(seeds)
        idx = 0
        while idx < len(queue):
            cur = queue[idx]
            idx += 1
            nd = dist[cur] + 1
            for nxt in adj.get(cur, ()):
                if nxt not in dist:
                    dist[nxt] = nd
                    queue.append(nxt)
        return dist

    d_vdd = _bfs(power_rails)
    d_vss = _bfs(ground_rails)

    net_pot: dict[str, float] = {}
    all_nets = set(adj.keys()) | power_rails | ground_rails
    for n in all_nets:
        if n in power_rails:
            net_pot[n] = 1.0
        elif n in ground_rails:
            net_pot[n] = 0.0
        elif n in d_vdd and n in d_vss:
            net_pot[n] = d_vss[n] / float(d_vdd[n] + d_vss[n])
        elif n in d_vdd:
            net_pot[n] = max(0.55, 1.0 - 0.15 * d_vdd[n])
        elif n in d_vss:
            net_pot[n] = min(0.45, 0.15 * d_vss[n])
        else:
            net_pot[n] = 0.5

    motif_row_hint: dict[str, int] = {}
    for m in motifs:
        if m.kind == "diff_pair":
            for r in m.devices:
                motif_row_hint[r] = 1
        elif m.kind == "tail_source":
            for r in m.devices:
                d = module.devices.get(r)
                if d is not None:
                    motif_row_hint[r] = 0 if d.kind == "pmos" else 2

    rows: dict[str, int] = {}
    for ref, dev in module.devices.items():
        if dev.kind == "pmos" and dev.pins.get("S") in power_rails:
            rows[ref] = 0
            continue
        if dev.kind == "nmos" and dev.pins.get("S") in ground_rails:
            rows[ref] = 2
            continue
        if dev.kind in ("npn", "pnp") and any(dev.pins.get(pn) in ground_rails for pn in ("C", "E")):
            rows[ref] = 2
            continue
        if ref in motif_row_hint:
            rows[ref] = motif_row_hint[ref]
            continue
        if dev.kind in ("nmos", "pmos"):
            terms = [dev.pins.get("D", ""), dev.pins.get("S", "")]
        elif dev.kind in ("npn", "pnp"):
            terms = [dev.pins.get("C", ""), dev.pins.get("E", "")]
        elif dev.kind == "diode":
            terms = [dev.pins.get("A", ""), dev.pins.get("K", "")]
        else:
            terms = [dev.pins.get("P", ""), dev.pins.get("N", "")]
        pots = [net_pot.get(t, 0.5) for t in terms if t]
        avg_p = sum(pots) / len(pots) if pots else 0.5
        if avg_p >= 0.67:
            rows[ref] = 0
        elif avg_p <= 0.33:
            rows[ref] = 2
        else:
            rows[ref] = 1
    return rows


class GridSlotPlacementSolver:
    """Zero-dependency P3-P4 placement solver using Box IR, three-lane partitioning, and 2D slot search."""

    def solve(
        self,
        module: Module,
        motifs: list[Motif],
        boxes: list[SchematicBox],
        power_rails: set[str],
        ground_rails: set[str],
    ) -> PlacementResult:
        all_rails = power_rails | ground_rails
        res = PlacementResult()
        placed_refs: set[str] = set()
        used_bboxes: list[tuple[float, float, float, float]] = []

        def _commit_dev(dev: Device, cx: float, cy: float, *, flip_x: bool = False, horizontal: bool = False) -> SymbolRender:
            sym = _render_device_symbol(dev, cx, cy, flip_x=flip_x, horizontal=horizontal)
            # Nudge down/right if a slot collision occurs
            shift = 0
            while any(_bboxes_overlap(sym.bbox, b) for b in used_bboxes) and shift < 12:
                shift += 1
                sym = _render_device_symbol(
                    dev, cx + (shift // 4) * 150.0, cy + (shift % 4) * 120.0, flip_x=flip_x, horizontal=horizontal
                )
            res.placed_devs[dev.ref] = sym
            placed_refs.add(dev.ref)
            used_bboxes.append(sym.bbox)
            return sym

        x_col_l = 175.0
        x_col_r = 355.0
        x_mid = (x_col_l + x_col_r) / 2.0
        next_free_x = 170.0

        diff_motifs = [m for m in motifs if m.kind == "diff_pair"]
        mirror_motifs = [m for m in motifs if m.kind == "current_mirror"]
        tail_motifs = [m for m in motifs if m.kind == "tail_source"]
        xcoupled_motifs = [m for m in motifs if m.kind == "cross_coupled_pair"]
        cascode_motifs = [m for m in motifs if m.kind == "cascode"]
        ladder_motifs = [m for m in motifs if m.kind == "resistor_ladder"]

        def _emit_xcoupled_pair(d_l: Device, d_r: Device, cx_l: float, cx_r: float, ly: float) -> None:
            sym_l = _commit_dev(d_l, cx_l, ly, flip_x=True)
            sym_r = _commit_dev(d_r, cx_r, ly, flip_x=False)
            dl_x, dl_y = sym_l.pins["D"]
            gl_x, gl_y = sym_l.pins["G"]
            dr_x, dr_y = sym_r.pins["D"]
            gr_x, gr_y = sym_r.pins["G"]
            res.box_internal_svg.append(
                f'    <path d="M {dl_x:.1f} {dl_y:.1f} L {gr_x:.1f} {gr_y:.1f} '
                f'M {dr_x:.1f} {dr_y:.1f} L {gl_x:.1f} {gl_y:.1f}" '
                f'fill="none" stroke="#0369a1" stroke-width="1.8" stroke-linecap="round"/>'
            )
            res.box_routed_pairs.add((d_l.pins["D"], d_l.ref, d_r.ref))
            res.box_routed_pairs.add((d_r.pins["D"], d_r.ref, d_l.ref))

        # P3/P4-1: Differential stages with matched mirror loads, StrongARM vertical latches, and tail sources
        for stage_idx, dp in enumerate(diff_motifs):
            x_off = stage_idx * 380.0
            col_l = x_col_l + x_off
            col_r = x_col_r + x_off
            mid_x = x_mid + x_off
            d_left, d_right = module.devices[dp.devices[0]], module.devices[dp.devices[1]]
            if d_left.ref in placed_refs or d_right.ref in placed_refs:
                continue

            # Detect textbook StrongARM vertical stack: diff-pair drains feed NMOS cross-coupled latch sources
            dp_drains = {d_left.pins.get("D", ""), d_right.pins.get("D", "")} - all_rails - {""}
            stacked_nmos_xc: Motif | None = None
            stacked_pmos_xc: Motif | None = None
            for xc in xcoupled_motifs:
                xa, xb = module.devices[xc.devices[0]], module.devices[xc.devices[1]]
                if xa.ref in placed_refs or xb.ref in placed_refs:
                    continue
                if xa.kind == "nmos" and {xa.pins.get("S", ""), xb.pins.get("S", "")} == dp_drains:
                    stacked_nmos_xc = xc
                    break
            if stacked_nmos_xc is not None:
                n_a, n_b = module.devices[stacked_nmos_xc.devices[0]], module.devices[stacked_nmos_xc.devices[1]]
                latch_drains = {n_a.pins.get("D", ""), n_b.pins.get("D", "")} - all_rails - {""}
                for xc in xcoupled_motifs:
                    if xc is stacked_nmos_xc:
                        continue
                    pa, pb = module.devices[xc.devices[0]], module.devices[xc.devices[1]]
                    if pa.ref in placed_refs or pb.ref in placed_refs:
                        continue
                    if pa.kind == "pmos" and {pa.pins.get("D", ""), pb.pins.get("D", "")} == latch_drains:
                        stacked_pmos_xc = xc
                        break

            # Detect symmetric precharge/reset PMOS transistors attached to StrongARM latch/diff nodes
            rst_top_l: Device | None = None
            rst_top_r: Device | None = None
            rst_mid_l: Device | None = None
            rst_mid_r: Device | None = None
            if stacked_nmos_xc is not None:
                n_l_tmp, n_r_tmp = module.devices[stacked_nmos_xc.devices[0]], module.devices[stacked_nmos_xc.devices[1]]
                if n_l_tmp.pins.get("S") != d_left.pins.get("D"):
                    n_l_tmp, n_r_tmp = n_r_tmp, n_l_tmp
                out_l_net = n_l_tmp.pins.get("D", "")
                out_r_net = n_r_tmp.pins.get("D", "")
                mid_l_net = d_left.pins.get("D", "")
                mid_r_net = d_right.pins.get("D", "")
                for dev in module.devices.values():
                    if dev.ref in placed_refs or dev.kind != "pmos" or dev.pins.get("S", "") not in power_rails:
                        continue
                    if stacked_pmos_xc is not None and dev.ref in stacked_pmos_xc.devices:
                        continue
                    dn = dev.pins.get("D", "")
                    if dn == out_l_net and rst_top_l is None:
                        rst_top_l = dev
                    elif dn == out_r_net and rst_top_r is None:
                        rst_top_r = dev
                    elif dn == mid_l_net and rst_mid_l is None:
                        rst_mid_l = dev
                    elif dn == mid_r_net and rst_mid_r is None:
                        rst_mid_r = dev

            has_wing_rst = any(x is not None for x in (rst_top_l, rst_top_r, rst_mid_l, rst_mid_r))
            if has_wing_rst:
                col_l += 126.0
                col_r += 126.0
                mid_x += 126.0

            dp_y = 420.0 if stacked_nmos_xc is not None else 285.0
            tail_y = 535.0 if stacked_nmos_xc is not None else 400.0

            _commit_dev(d_left, col_l - 16.0, dp_y, flip_x=False)
            _commit_dev(d_right, col_r + 16.0, dp_y, flip_x=True)
            next_free_x = max(next_free_x, col_r + (260.0 if has_wing_rst else 165.0))

            gate_r_net = d_right.pins.get("G", "")
            if gate_r_net in module.ports and gate_r_net not in all_rails:
                gx, gy = res.placed_devs[d_right.ref].pins["G"]
                res.local_right_ports[gate_r_net] = (gx, gy)
                # Leave comfortable visual clearance past the right-side gate port badge before load passives
                next_free_x = max(next_free_x, gx + 148.0)

            if stacked_nmos_xc is not None:
                # Align NMOS latch sources straight above diff-pair drains (zero-bend vertical columns)
                n_l, n_r = module.devices[stacked_nmos_xc.devices[0]], module.devices[stacked_nmos_xc.devices[1]]
                if n_l.pins.get("S") != d_left.pins.get("D"):
                    n_l, n_r = n_r, n_l
                _emit_xcoupled_pair(n_l, n_r, col_l + 16.0, col_r - 16.0, 300.0)
                if stacked_pmos_xc is not None:
                    p_l, p_r = module.devices[stacked_pmos_xc.devices[0]], module.devices[stacked_pmos_xc.devices[1]]
                    if p_l.pins.get("D") != n_l.pins.get("D"):
                        p_l, p_r = p_r, p_l
                    _emit_xcoupled_pair(p_l, p_r, col_l + 16.0, col_r - 16.0, 150.0)
                # Place symmetric precharge/reset PMOS wings flanking the latch
                wing_l = col_l - 124.0
                wing_r = col_r + 124.0
                if rst_top_l is not None:
                    sym_tl = _commit_dev(rst_top_l, wing_l, 150.0, flip_x=False)
                    out_l_net = n_l.pins.get("D", "")
                    if out_l_net in module.ports and out_l_net not in all_rails:
                        dx, dy = sym_tl.pins["D"]
                        res.local_left_ports[out_l_net] = (dx, dy + 16.0)
                if rst_top_r is not None:
                    sym_tr = _commit_dev(rst_top_r, wing_r, 150.0, flip_x=True)
                    out_r_net = n_r.pins.get("D", "")
                    if out_r_net in module.ports and out_r_net not in all_rails:
                        dx, dy = sym_tr.pins["D"]
                        res.local_right_ports[out_r_net] = (dx, dy + 16.0)
                if rst_mid_l is not None:
                    _commit_dev(rst_mid_l, wing_l, 305.0, flip_x=False)
                if rst_mid_r is not None:
                    _commit_dev(rst_mid_r, wing_r, 305.0, flip_x=True)
            else:
                dp_drains = {d_left.pins.get("D", ""), d_right.pins.get("D", "")} - all_rails - {""}
                matched_load = False
                # Prefer a current_mirror whose drains directly match this diff_pair
                cand_mirrors = sorted(
                    [
                        cm
                        for cm in mirror_motifs
                        if len(cm.devices) >= 2 and cm.devices[0] not in placed_refs and cm.devices[1] not in placed_refs
                    ],
                    key=lambda cm: (
                        0
                        if {
                            module.devices[cm.devices[0]].pins.get("D", ""),
                            module.devices[cm.devices[1]].pins.get("D", ""),
                        }
                        & dp_drains
                        else 1
                    ),
                )
                for cm in cand_mirrors:
                    cm_drains = {
                        module.devices[cm.devices[0]].pins.get("D", ""),
                        module.devices[cm.devices[1]].pins.get("D", ""),
                    }
                    if len(diff_motifs) >= 2 and dp_drains and not (cm_drains & dp_drains):
                        continue
                    if len(cm.devices) >= 2 and cm.devices[0] not in placed_refs and cm.devices[1] not in placed_refs:
                        m_l, m_r = module.devices[cm.devices[0]], module.devices[cm.devices[1]]
                        matched_load = True
                        sym_ml = _commit_dev(m_l, col_l + 16.0, 170.0, flip_x=True)
                        sym_mr = _commit_dev(m_r, col_r - 16.0, 170.0, flip_x=False)
                        # Textbook current mirror: straight horizontal gate-to-gate bridge + clean diode-connect tap
                        g_net = m_l.pins.get("G", "")
                        if g_net and g_net == m_r.pins.get("G", "") and g_net not in all_rails:
                            gxl, gyl = sym_ml.pins["G"]
                            gxr, gyr = sym_mr.pins["G"]
                            if abs(gyl - gyr) < 1.0:
                                segs = [f"M {gxl:.1f} {gyl:.1f} L {gxr:.1f} {gyr:.1f}"]
                                dots: list[tuple[float, float]] = []
                                diode_sym = None
                                diode_dev = None
                                if m_l.pins.get("D") == g_net:
                                    diode_sym, diode_dev = sym_ml, m_l
                                elif m_r.pins.get("D") == g_net:
                                    diode_sym, diode_dev = sym_mr, m_r
                                if diode_sym is not None and diode_dev is not None:
                                    dx, dy = diode_sym.pins["D"]
                                    tx = diode_sym.pins["G"][0]
                                    segs.append(f"M {tx:.1f} {gyl:.1f} L {tx:.1f} {dy:.1f} L {dx:.1f} {dy:.1f}")
                                    dots.append((tx, gyl))
                                    dots.append((dx, dy))
                                    res.box_internal_svg.append(
                                        f'    <path d="{" ".join(segs)}" fill="none" stroke="#0369a1" '
                                        f'stroke-width="1.8" stroke-linecap="butt" stroke-linejoin="miter"/>'
                                    )
                                    for jx, jy in dots:
                                        res.box_internal_svg.append(
                                            f'    <circle cx="{jx:.1f}" cy="{jy:.1f}" r="3.2" fill="#0369a1"/>'
                                        )
                                    res.box_routed_pairs.add((g_net, diode_dev.ref, m_l.ref))
                                    res.box_routed_pairs.add((g_net, diode_dev.ref, m_r.ref))
                        break
                if not matched_load and dp_drains:
                    load_kind = "pmos" if d_left.kind == "nmos" else "nmos"
                    load_rail = power_rails if load_kind == "pmos" else ground_rails
                    dl_net, dr_net = d_left.pins.get("D", ""), d_right.pins.get("D", "")
                    l_cand = [
                        d
                        for r, d in module.devices.items()
                        if r not in placed_refs
                        and d.kind == load_kind
                        and d.pins.get("S") in load_rail
                        and d.pins.get("D") == dl_net
                    ]
                    r_cand = [
                        d
                        for r, d in module.devices.items()
                        if r not in placed_refs
                        and d.kind == load_kind
                        and d.pins.get("S") in load_rail
                        and d.pins.get("D") == dr_net
                        and (not l_cand or r != l_cand[0].ref)
                    ]
                    if l_cand and r_cand:
                        _commit_dev(l_cand[0], col_l + 16.0, 170.0, flip_x=True)
                        _commit_dev(r_cand[0], col_r - 16.0, 170.0, flip_x=False)

            for tm in tail_motifs:
                t_ref = tm.devices[0]
                if t_ref not in placed_refs and tm.nets.get("tail") == dp.nets.get("tail"):
                    t_dev = module.devices[t_ref]
                    tx = mid_x - 16.0 if t_dev.kind in ("nmos", "pmos") else mid_x
                    _commit_dev(t_dev, tx, tail_y, flip_x=False)
                    break

            if stacked_nmos_xc is not None:
                # Place StrongARM PMOS precharge/reset switches cleanly beside the latch rows
                latch_nodes = {n_l.pins.get("D", ""), n_r.pins.get("D", "")}
                dp_nodes = {d_left.pins.get("D", ""), d_right.pins.get("D", "")}
                rst_upper: list[Device] = []
                rst_lower: list[Device] = []
                for dev in module.devices.values():
                    if dev.ref in placed_refs or dev.kind != "pmos":
                        continue
                    if dev.pins.get("S") not in power_rails:
                        continue
                    dn = dev.pins.get("D", "")
                    if dn in latch_nodes:
                        rst_upper.append(dev)
                    elif dn in dp_nodes:
                        rst_lower.append(dev)
                if rst_upper or rst_lower:
                    rst_x0 = next_free_x
                    for i, rdev in enumerate(rst_upper):
                        _commit_dev(rdev, rst_x0 + i * 145.0, 155.0, flip_x=False)
                    for i, rdev in enumerate(rst_lower):
                        _commit_dev(rdev, rst_x0 + i * 145.0, 335.0, flip_x=False)
                    cols_used = max(len(rst_upper), len(rst_lower))
                    next_free_x = max(next_free_x, rst_x0 + cols_used * 145.0 + 25.0)

        # P3/P4-2: Standalone cross-coupled regenerative latch boxes with internal 45-degree X-crossings
        unplaced_xc = [
            xc for xc in xcoupled_motifs if xc.devices[0] not in placed_refs and xc.devices[1] not in placed_refs
        ]
        if unplaced_xc:
            latch_col_l = next_free_x + 40.0
            latch_col_r = latch_col_l + 180.0
            ordered_xc = sorted(
                unplaced_xc,
                key=lambda m: 0 if module.devices[m.devices[0]].kind == "pmos" else 1,
            )
            for idx, xc in enumerate(ordered_xc):
                d_l, d_r = module.devices[xc.devices[0]], module.devices[xc.devices[1]]
                ly = 175.0 + idx * 145.0
                _emit_xcoupled_pair(d_l, d_r, latch_col_l, latch_col_r, ly)
            next_free_x = max(next_free_x, latch_col_r + 150.0)

        # P3/P4-3: Standalone current mirrors (e.g., beta-multiplier, bias banks)
        for cm in mirror_motifs:
            unplaced = [module.devices[r] for r in cm.devices if r not in placed_refs]
            if len(unplaced) >= 2:
                base_y = 175.0 if unplaced[0].kind == "pmos" else 315.0
                _commit_dev(unplaced[0], next_free_x + 30.0, base_y, flip_x=True)
                for idx, dev in enumerate(unplaced[1:], start=1):
                    _commit_dev(dev, next_free_x + 30.0 + idx * 165.0, base_y, flip_x=False)
                next_free_x += 165.0 * len(unplaced) + 40.0

        # P3/P4-4: Vertical cascode stacks aligned by conduction axis_anchor with strict DC polarity
        for cs in cascode_motifs:
            bot_ref, top_ref = cs.devices[0], cs.devices[1]
            if bot_ref not in placed_refs and top_ref not in placed_refs:
                d_src_side, d_mid_side = module.devices[bot_ref], module.devices[top_ref]
                axis_x = next_free_x + 36.0
                if d_src_side.kind == "pmos":
                    # PMOS conducts top-to-bottom: rail-sourced device (S=VDD) sits on top, cascode below it
                    _commit_dev(d_src_side, axis_x - _channel_axis_dx(d_src_side, flip_x=False), 170.0, flip_x=False)
                    _commit_dev(d_mid_side, axis_x - _channel_axis_dx(d_mid_side, flip_x=False), 305.0, flip_x=False)
                else:
                    # NMOS conducts top-to-bottom: cascode sits above, rail-sourced device (S=VSS) sits at bottom
                    _commit_dev(d_mid_side, axis_x - _channel_axis_dx(d_mid_side, flip_x=False), 265.0, flip_x=False)
                    _commit_dev(d_src_side, axis_x - _channel_axis_dx(d_src_side, flip_x=False), 400.0, flip_x=False)
                next_free_x += 145.0

        # P3/P4-5: Vertical resistor ladders
        for rl in ladder_motifs:
            r0, r1 = rl.devices[0], rl.devices[1]
            if r0 not in placed_refs and r1 not in placed_refs:
                _commit_dev(module.devices[r0], next_free_x + 10.0, 210.0, horizontal=False)
                _commit_dev(module.devices[r1], next_free_x + 10.0, 345.0, horizontal=False)
                next_free_x += 130.0

        # P3/P4-6: Submodule instances (directional pins + top/bottom rails + multi-column wrapping)
        top_in_nets = {p.name for p in module.ports.values() if p.direction == "in"}
        top_out_nets = {p.name for p in module.ports.values() if p.direction == "out"}
        inst_col_x = next_free_x
        inst_top_y = 140.0
        max_col_right = next_free_x
        for inst in module.instances.values():
            ports_list = list(inst.pin_bindings.keys())
            t_ports = [pn for pn in ports_list if inst.pin_bindings.get(pn) in power_rails]
            b_ports = [pn for pn in ports_list if inst.pin_bindings.get(pn) in ground_rails]
            sig_ports = [pn for pn in ports_list if pn not in t_ports and pn not in b_ports]
            l_fixed = [pn for pn in sig_ports if inst.pin_bindings.get(pn) in top_in_nets]
            r_fixed = [pn for pn in sig_ports if inst.pin_bindings.get(pn) in top_out_nets and pn not in l_fixed]
            rem = [pn for pn in sig_ports if pn not in l_fixed and pn not in r_fixed]
            target_left = max(len(l_fixed), (len(sig_ports) + 1) // 2)
            need_left = max(0, target_left - len(l_fixed))
            l_ports: list[str] | None = l_fixed + rem[:need_left]
            r_ports: list[str] | None = rem[need_left:] + r_fixed

            probe = draw_subckt_block(
                0.0,
                0.0,
                name=inst.name,
                module_name=inst.module_name,
                ports=ports_list,
                left_ports=l_ports,
                right_ports=r_ports,
                top_ports=t_ports,
                bottom_ports=b_ports,
            )
            blk_h = probe.bbox[3] - probe.bbox[1]
            blk_w = probe.bbox[2] - probe.bbox[0]
            if inst_top_y > 140.0 and inst_top_y + blk_h > 760.0:
                inst_col_x = max_col_right + 180.0
                inst_top_y = 140.0
            cy = inst_top_y + blk_h / 2.0
            cx = inst_col_x + blk_w / 2.0
            sym = draw_subckt_block(
                cx,
                cy,
                name=inst.name,
                module_name=inst.module_name,
                ports=ports_list,
                left_ports=l_ports,
                right_ports=r_ports,
                top_ports=t_ports,
                bottom_ports=b_ports,
            )
            res.placed_insts[inst.name] = sym
            used_bboxes.append(sym.bbox)
            max_col_right = max(max_col_right, sym.bbox[2])
            inst_top_y = sym.bbox[3] + (88.0 if (t_ports or b_ports) else 64.0)
        if module.instances:
            next_free_x = max_col_right + 120.0

        # P3/P4-6b: Multi-stage complementary CS gain stages + horizontal Miller compensation networks
        known_nets: set[str] = set()
        for r in placed_refs:
            known_nets.update(n for n in module.devices[r].pins.values() if n and n not in all_rails)
        for inst in module.instances.values():
            known_nets.update(n for n in inst.pin_bindings.values() if n and n not in all_rails)

        # Pair unplaced PMOS (S on power rail) + NMOS (S on ground rail) sharing a non-rail drain net
        cs_stages: list[tuple[str, Device, Device]] = []
        pmos_by_drain: dict[str, list[Device]] = defaultdict(list)
        nmos_by_drain: dict[str, list[Device]] = defaultdict(list)
        for dev in module.devices.values():
            if dev.ref in placed_refs:
                continue
            d_net = dev.pins.get("D", "")
            s_net = dev.pins.get("S", "")
            if not d_net or d_net in all_rails:
                continue
            if dev.kind == "pmos" and s_net in power_rails:
                pmos_by_drain[d_net].append(dev)
            elif dev.kind == "nmos" and s_net in ground_rails:
                nmos_by_drain[d_net].append(dev)
        for d_net in pmos_by_drain:
            if d_net in nmos_by_drain and len(pmos_by_drain[d_net]) == 1 and len(nmos_by_drain[d_net]) == 1:
                cs_stages.append((d_net, pmos_by_drain[d_net][0], nmos_by_drain[d_net][0]))

        # Order complementary stages along signal flow from known_nets -> output
        ordered_stages: list[tuple[str, Device, Device]] = []
        pending_stages = list(cs_stages)
        flow_nets = set(known_nets)
        while pending_stages:
            picked_idx = 0
            for idx, (_out_n, p_d, n_d) in enumerate(pending_stages):
                if p_d.pins.get("G", "") in flow_nets or n_d.pins.get("G", "") in flow_nets:
                    picked_idx = idx
                    break
            st = pending_stages.pop(picked_idx)
            ordered_stages.append(st)
            flow_nets.add(st[0])

        stage_out_nets = {out_n for out_n, _p, _n in ordered_stages}

        # Helper to find unplaced 1-element or 2-element series Miller passives bridging known_nets -> out_net
        def _find_miller_bridges(out_net: str, src_nets: set[str]) -> list[list[Device]]:
            unplaced_passives = [
                d for d in module.devices.values()
                if d.ref not in placed_refs and d.kind in ("cap", "res")
                and d.pins.get("P", "") not in all_rails and d.pins.get("N", "") not in all_rails
            ]
            bridges: list[list[Device]] = []
            used_p: set[str] = set()
            # 1-element direct bridge (e.g., Miller capacitor CC)
            for d in unplaced_passives:
                p_n, n_n = d.pins.get("P", ""), d.pins.get("N", "")
                if (p_n in src_nets and n_n == out_net) or (n_n in src_nets and p_n == out_net):
                    bridges.append([d])
                    used_p.add(d.ref)
            # 2-element series bridge (e.g., nulling resistor RZ + Miller cap CC via intermediate node)
            rem = [d for d in unplaced_passives if d.ref not in used_p]
            for i, d1 in enumerate(rem):
                if d1.ref in used_p:
                    continue
                n1 = {d1.pins.get("P", ""), d1.pins.get("N", "")}
                for d2 in rem[i + 1 :]:
                    if d2.ref in used_p:
                        continue
                    n2 = {d2.pins.get("P", ""), d2.pins.get("N", "")}
                    shared = n1 & n2
                    if len(shared) != 1:
                        continue
                    mid_node = next(iter(shared))
                    if mid_node in stage_out_nets or mid_node in module.ports:
                        continue
                    end1 = next(iter(n1 - shared))
                    end2 = next(iter(n2 - shared))
                    if end1 in src_nets and end2 == out_net:
                        bridges.append([d1, d2])
                        used_p.update((d1.ref, d2.ref))
                        break
                    if end2 in src_nets and end1 == out_net:
                        bridges.append([d2, d1])
                        used_p.update((d1.ref, d2.ref))
                        break
            return bridges

        for out_net, p_dev, n_dev in ordered_stages:
            bridges = _find_miller_bridges(out_net, known_nets)
            if bridges:
                max_chain = max(len(ch) for ch in bridges)
                base_my = 285.0 if len(bridges) == 1 else 255.0
                for b_idx, chain in enumerate(bridges):
                    my = base_my + b_idx * 70.0
                    for c_idx, p_elem in enumerate(chain):
                        _commit_dev(p_elem, next_free_x + c_idx * 115.0, my, horizontal=True)
                next_free_x += max_chain * 115.0 + 35.0
            stage_x = next_free_x
            _commit_dev(p_dev, stage_x, 170.0, flip_x=False)
            _commit_dev(n_dev, stage_x, 400.0, flip_x=False)
            next_free_x = stage_x + 155.0
            known_nets.add(out_net)

        # P3/P4-7: Shunt-to-ground load passives
        shunt_x = next_free_x - 10.0
        for dev in module.devices.values():
            if dev.ref in placed_refs:
                continue
            if dev.kind in ("cap", "res", "ind"):
                p_net, n_net = dev.pins.get("P", ""), dev.pins.get("N", "")
                if (n_net in ground_rails and p_net not in all_rails) or (
                    p_net in ground_rails and n_net not in all_rails
                ):
                    sig_net = p_net if n_net in ground_rails else n_net
                    sig_ys = [
                        sym.pins[pname][1]
                        for r, sym in res.placed_devs.items()
                        for pname, pnet in module.devices[r].pins.items()
                        if pnet == sig_net and pname in sym.pins
                    ]
                    anchor_y = (sum(sig_ys) / len(sig_ys)) if sig_ys else 230.0
                    _commit_dev(dev, shunt_x, anchor_y + 34.0, horizontal=False)
                    shunt_x += 105.0
                    next_free_x = max(next_free_x, shunt_x + 40.0)

        # P3/P4-7b: Unfold parallel rail-sourced mirror/bias banks horizontally with vertical downstream load chains
        bank_groups: dict[tuple[str, str, str], list[Device]] = defaultdict(list)
        for ref, dev in module.devices.items():
            if ref in placed_refs or dev.kind not in ("pmos", "nmos"):
                continue
            g_net = dev.pins.get("G", "")
            s_net = dev.pins.get("S", "")
            if g_net and g_net not in all_rails and s_net in all_rails:
                bank_groups[(dev.kind, g_net, s_net)].append(dev)

        def _other_conducting_net(dev: Device, entry_net: str) -> str:
            if dev.kind in ("nmos", "pmos"):
                d_n, s_n = dev.pins.get("D", ""), dev.pins.get("S", "")
                return s_n if d_n == entry_net else (d_n if s_n == entry_net else "")
            if dev.kind in ("npn", "pnp"):
                c_n, e_n = dev.pins.get("C", ""), dev.pins.get("E", "")
                return c_n if e_n == entry_net else (e_n if c_n == entry_net else "")
            if dev.kind == "diode":
                a_n, k_n = dev.pins.get("A", ""), dev.pins.get("K", "")
                return k_n if a_n == entry_net else (a_n if k_n == entry_net else "")
            p_n, n_n = dev.pins.get("P", ""), dev.pins.get("N", "")
            return n_n if p_n == entry_net else (p_n if n_n == entry_net else "")

        def _device_touches_conducting(dev: Device, net: str) -> bool:
            if dev.kind in ("nmos", "pmos"):
                return net in (dev.pins.get("D", ""), dev.pins.get("S", ""))
            if dev.kind in ("npn", "pnp"):
                return net in (dev.pins.get("C", ""), dev.pins.get("E", ""))
            if dev.kind == "diode":
                return net in (dev.pins.get("A", ""), dev.pins.get("K", ""))
            return net in (dev.pins.get("P", ""), dev.pins.get("N", ""))

        for (bkind, _gnet, _snet), bdevs in bank_groups.items():
            unplaced_bank = [d for d in bdevs if d.ref not in placed_refs]
            if len(unplaced_bank) < 2:
                continue
            bank_y = 170.0 if bkind == "pmos" else 400.0
            col_pitch = 140.0
            for b_idx, mdev in enumerate(unplaced_bank):
                col_x = next_free_x + b_idx * col_pitch
                _commit_dev(mdev, col_x, bank_y, flip_x=False)
                # Trace vertical load chain beneath a top-row PMOS mirror leg
                if bkind == "pmos":
                    cur_net = mdev.pins.get("D", "")
                    chain_y = 305.0
                    for _depth in range(3):
                        if not cur_net or cur_net in all_rails:
                            break
                        cands = [
                            d
                            for r, d in module.devices.items()
                            if r not in placed_refs
                            and d.kind in ("res", "cap", "diode", "npn", "pnp", "nmos")
                            and _device_touches_conducting(d, cur_net)
                        ]
                        if not cands:
                            break
                        # Prefer passive first, then BJT/NMOS sink
                        cands.sort(key=lambda d: (0 if d.kind in ("res", "cap", "diode") else 1, d.ref))
                        nxt_dev = cands[0]
                        dx_align = _channel_axis_dx(mdev, flip_x=False) - _channel_axis_dx(nxt_dev, flip_x=False)
                        _commit_dev(nxt_dev, col_x + dx_align, chain_y, flip_x=False, horizontal=False)
                        cur_net = _other_conducting_net(nxt_dev, cur_net)
                        chain_y += 135.0
            next_free_x += len(unplaced_bank) * col_pitch + 20.0

        # P3/P4-8: Remaining devices stratified by DC-potential rows (0=top/VDD, 1=mid, 2=bottom/VSS)
        dc_rows = _compute_dc_potential_rows(module, motifs, power_rails, ground_rails)
        remaining = [d for ref, d in module.devices.items() if ref not in placed_refs]
        used_rows = {dc_rows.get(d.ref, 1) for d in remaining}
        if not placed_refs and used_rows == {0, 2}:
            row_ys = (170.0, 240.0, 310.0)
        else:
            row_ys = (170.0, 305.0, 440.0)
        row_next_x: dict[int, float] = {0: next_free_x, 1: next_free_x, 2: next_free_x}
        col_step = 145.0
        for dev in remaining:
            row_idx = dc_rows.get(dev.ref, 1)
            cx = row_next_x[row_idx]
            cy = row_ys[row_idx]
            is_horiz = dev.kind in ("res", "cap", "ind") and not any(n in all_rails for n in dev.pins.values())
            _commit_dev(dev, cx, cy, flip_x=False, horizontal=is_horiz)
            row_next_x[row_idx] = cx + col_step

        return res



class SimulatedAnnealingPlacementSolver:
    """Zero-dependency deterministic simulated-annealing HPWL optimizer over GridSlotPlacementSolver."""

    def __init__(self, *, seed: int = 42, iterations: int = 120) -> None:
        self.seed = seed
        self.iterations = max(0, iterations)

    @staticmethod
    def _compute_hpwl(
        module: Module,
        placed_devs: dict[str, SymbolRender],
        placed_insts: dict[str, SymbolRender],
        all_rails: set[str],
    ) -> float:
        net_xs: dict[str, list[float]] = defaultdict(list)
        net_ys: dict[str, list[float]] = defaultdict(list)
        for ref, sym in placed_devs.items():
            dev = module.devices[ref]
            for pname, (px, py) in sym.pins.items():
                net = dev.pins.get(pname)
                if net and net not in all_rails:
                    net_xs[net].append(px)
                    net_ys[net].append(py)
        for iname, sym in placed_insts.items():
            inst = module.instances[iname]
            for pname, (px, py) in sym.pins.items():
                net = inst.pin_bindings.get(pname)
                if net and net not in all_rails:
                    net_xs[net].append(px)
                    net_ys[net].append(py)
        total = 0.0
        for net, xs in net_xs.items():
            if len(xs) >= 2:
                ys = net_ys[net]
                total += (max(xs) - min(xs)) + (max(ys) - min(ys))
        return total

    def solve(
        self,
        module: Module,
        motifs: list[Motif],
        boxes: list[SchematicBox],
        power_rails: set[str],
        ground_rails: set[str],
    ) -> PlacementResult:
        base = GridSlotPlacementSolver().solve(module, motifs, boxes, power_rails, ground_rails)
        all_rails = power_rails | ground_rails
        motif_refs = {ref for m in motifs for ref in m.devices}
        # Only swap non-motif devices of the same kind (preserving exact symbol size & zero overlap)
        swappable_groups: dict[str, list[str]] = defaultdict(list)
        for ref, dev in module.devices.items():
            if ref not in motif_refs and ref in base.placed_devs:
                swappable_groups[dev.kind].append(ref)
        groups = [refs for refs in swappable_groups.values() if len(refs) >= 2]
        if not groups or self.iterations == 0:
            return base

        rng = random.Random(self.seed)
        cur_devs = dict(base.placed_devs)
        cur_cost = self._compute_hpwl(module, cur_devs, base.placed_insts, all_rails)
        best_devs = dict(cur_devs)
        best_cost = cur_cost

        def _swap_symbols(a_ref: str, b_ref: str, devs_map: dict[str, SymbolRender]) -> None:
            sa, sb = devs_map[a_ref], devs_map[b_ref]
            ax = (sa.bbox[0] + sa.bbox[2]) / 2.0
            ay = (sa.bbox[1] + sa.bbox[3]) / 2.0
            bx = (sb.bbox[0] + sb.bbox[2]) / 2.0
            by = (sb.bbox[1] + sb.bbox[3]) / 2.0
            da, db = module.devices[a_ref], module.devices[b_ref]
            horiz_a = (sa.bbox[2] - sa.bbox[0]) > (sa.bbox[3] - sa.bbox[1])
            horiz_b = (sb.bbox[2] - sb.bbox[0]) > (sb.bbox[3] - sb.bbox[1])
            devs_map[a_ref] = _render_device_symbol(da, bx, by, horizontal=horiz_b)
            devs_map[b_ref] = _render_device_symbol(db, ax, ay, horizontal=horiz_a)

        temp = max(20.0, cur_cost * 0.1)
        for _step in range(self.iterations):
            grp = groups[rng.randrange(len(groups))]
            a_ref, b_ref = rng.sample(grp, 2)
            cand_devs = dict(cur_devs)
            _swap_symbols(a_ref, b_ref, cand_devs)
            cand_cost = self._compute_hpwl(module, cand_devs, base.placed_insts, all_rails)
            delta = cand_cost - cur_cost
            if delta <= 0.0 or rng.random() < math.exp(-delta / max(temp, 1e-6)):
                cur_devs = cand_devs
                cur_cost = cand_cost
                if cur_cost < best_cost:
                    best_cost = cur_cost
                    best_devs = dict(cur_devs)
            temp *= 0.96

        return PlacementResult(
            placed_devs=best_devs,
            placed_insts=base.placed_insts,
            local_right_ports=base.local_right_ports,
            local_left_ports=base.local_left_ports,
            box_internal_svg=base.box_internal_svg,
        )


def compile_schematic(
    module: Module,
    *,
    dc_op: Mapping[str, float] | None = None,
    instance_prefix: str = "",
    solver: PlacementSolver | None = None,
    max_stub_span_x: float | None = None,
) -> CompiledSchematic:
    """Compile a coordinate-free CktIR Module via Box IR + P1-P7 into a routed SVG schematic + metrics."""
    # P1: Rail classification
    power_rails, ground_rails = classify_rails(module)
    all_rails = power_rails | ground_rails

    # P2: Motif detection & Box IR construction
    motifs = detect_motifs(module)
    boxes = build_box_ir(module, motifs)

    # P3-P4: Three-lane partitioning & 2D slot placement
    active_solver = solver if solver is not None else GridSlotPlacementSolver()
    placement = active_solver.solve(module, motifs, boxes, power_rails, ground_rails)
    placed_devs = placement.placed_devs
    placed_insts = placement.placed_insts

    # Gather pin coordinates per net, unified power rails, and ground flags
    net_points: dict[str, list[tuple[float, float]]] = defaultdict(list)
    power_pins: dict[str, list[tuple[float, float]]] = defaultdict(list)
    rail_flags_svg: list[str] = []
    flag_bboxes: list[tuple[float, float, float, float]] = []

    # Track internal cross-coupled box pins already connected by 45-degree primitives
    internal_box_pins: set[tuple[str, str, str]] = set()
    for net, ref_a, ref_b in placement.box_routed_pairs:
        internal_box_pins.add((net, ref_a, "D"))
        internal_box_pins.add((net, ref_b, "G"))

    for ref, sym in placed_devs.items():
        dev = module.devices[ref]
        for pin_name, (px, py) in sym.pins.items():
            net = dev.pins.get(pin_name)
            if not net:
                continue
            if net in power_rails:
                power_pins[net].append((px, py))
            elif net in ground_rails:
                rail_flags_svg.append(draw_ground_flag(px, py, net))
                flag_bboxes.append(_ground_flag_bbox(px, py))
            else:
                if (net, ref, pin_name) in internal_box_pins and pin_name == "G":
                    # Gate pin is already joined to partner drain by 45-degree box crossing
                    continue
                net_points[net].append((px, py))

    for iname, sym in placed_insts.items():
        inst = module.instances[iname]
        for port_name, (px, py) in sym.pins.items():
            net = inst.pin_bindings.get(port_name)
            if not net:
                continue
            if net in power_rails:
                power_pins[net].append((px, py))
            elif net in ground_rails:
                rail_flags_svg.append(draw_ground_flag(px, py, net))
                flag_bboxes.append(_ground_flag_bbox(px, py))
            else:
                net_points[net].append((px, py))

    all_bboxes = [s.bbox for s in placed_devs.values()] + [s.bbox for s in placed_insts.values()]
    all_pin_pts = [
        pt
        for sym in (*placed_devs.values(), *placed_insts.values())
        for pt in sym.pins.values()
    ]
    active_ys = [
        sym.bbox[1]
        for ref, sym in placed_devs.items()
        if module.devices[ref].kind in ("nmos", "pmos", "npn", "pnp")
    ]
    min_active_y = min(active_ys) if active_ys else None
    rail_flags_svg.extend(
        _render_unified_power_rails(
            power_pins,
            obstacles=all_bboxes,
            other_pins=all_pin_pts,
            flag_bboxes=flag_bboxes,
            min_active_y=min_active_y,
        )
    )
    max_x = max((b[2] for b in all_bboxes), default=500.0) + 140.0
    max_y = max((b[3] for b in all_bboxes), default=340.0) + 90.0
    width = max(720.0, max_x)
    height = max(340.0, max_y)

    # P5: Directional port badges with Y-sorted alignment and staggering
    port_badges_svg: list[str] = []
    port_badge_boxes: list[tuple[float, float, float, float]] = []
    used_left_y: list[float] = []
    used_right_y: list[float] = []
    pending_left: list[tuple[float, str]] = []
    pending_right: list[tuple[float, str]] = []
    for port in module.ports.values():
        if port.name in all_rails:
            continue
        pts = net_points.get(port.name, [])
        if not pts:
            continue
        if port.name in placement.local_left_ports:
            gx, gy = placement.local_left_ports[port.name]
            bx = max(82.0, gx - 64.0)
            port_badges_svg.append(draw_port_badge(bx, gy, port.name, side="left"))
            port_badge_boxes.append(_port_badge_bbox(bx, gy, port.name, side="left"))
            net_points[port.name].append((bx, gy))
            used_left_y.append(gy)
            continue
        if port.name in placement.local_right_ports and (len(pts) == 1 or port.direction == "out"):
            gx, gy = placement.local_right_ports[port.name]
            bx = gx + (64.0 if port.direction == "out" else 36.0)
            port_badges_svg.append(draw_port_badge(bx, gy, port.name, side="right"))
            port_badge_boxes.append(_port_badge_bbox(bx, gy, port.name, side="right"))
            net_points[port.name].append((bx, gy))
            used_right_y.append(gy)
            continue

        avg_y = sum(p[1] for p in pts) / len(pts)
        if port.direction == "out":
            rightmost_y = max(pts, key=lambda p: p[0])[1]
            target_y = rightmost_y if abs(rightmost_y - avg_y) <= 24.0 else avg_y
            pending_right.append((target_y, port.name))
        else:
            pending_left.append((avg_y, port.name))

    left_iter = sorted(pending_left, key=lambda item: item[0]) if module.instances else pending_left
    for target_y, pname in left_iter:
        by = _stagger_y(target_y, used_left_y)
        bx = 82.0
        port_badges_svg.append(draw_port_badge(bx, by, pname, side="left"))
        port_badge_boxes.append(_port_badge_bbox(bx, by, pname, side="left"))
        net_points[pname].append((bx, by))
    for target_y, pname in sorted(pending_right, key=lambda item: item[0]):
        by = _stagger_y(target_y, used_right_y, min_gap=20.0)
        bx = width - 82.0
        port_badges_svg.append(draw_port_badge(bx, by, pname, side="right"))
        port_badge_boxes.append(_port_badge_bbox(bx, by, pname, side="right"))
        net_points[pname].append((bx, by))

    for _pname, _ppts in net_points.items():
        if _pname in module.ports and _pname not in all_rails and _ppts:
            all_pin_pts.append(_ppts[-1])
    aux_obstacles = flag_bboxes + port_badge_boxes

    # P6: Route all non-rail nets (shortest-HPWL first + 2-pass negotiated rip-up & reroute)
    dc_map: dict[str, float] = {}
    pref = instance_prefix.strip().lower().rstrip(".")
    pref_dot = f"{pref}." if pref else ""
    for k, v in (dc_op or {}).items():
        lk = k.lower()
        dc_map[lk] = v
        if pref_dot and lk.startswith(pref_dot):
            dc_map[lk[len(pref_dot) :]] = v

    # Pre-seed prior_segs with unified power rail segments so signal wires never collinearly overlap power buses
    base_prior_segs: list[tuple[float, float, float, float]] = []
    for rline in rail_flags_svg:
        if 'stroke="#dc2626"' in rline and 'd="' in rline:
            d_val = rline.split('d="', 1)[1].split('"', 1)[0]
            base_prior_segs.extend(_parse_svg_path_segments(d_val))

    feedback_nets = find_symmetry_safe_feedback_nets(module, motifs, power_rails, ground_rails)
    is_single_page_analog = len(module.devices) <= 25 and len(module.instances) == 0
    if max_stub_span_x is not None:
        allow_stubs = True
        eff_stub_span = max_stub_span_x
    elif is_single_page_analog:
        allow_stubs = False
        eff_stub_span = 900.0
    elif len(module.devices) + len(module.instances) > 25:
        allow_stubs = True
        eff_stub_span = 520.0
    else:
        allow_stubs = True
        eff_stub_span = 1200.0

    def _net_hpwl(net_name: str) -> float:
        pts_n = net_points[net_name]
        if len(pts_n) < 2:
            return 0.0
        xs_n = [p[0] for p in pts_n]
        ys_n = [p[1] for p in pts_n]
        return (max(xs_n) - min(xs_n)) + (max(ys_n) - min(ys_n))

    ordered_nets = sorted(net_points, key=lambda n: (_net_hpwl(n), n))

    def _run_routing_pass(
        net_order: list[str],
        hist_cost: Mapping[tuple[int, int], float] | None = None,
    ) -> tuple[
        list[str],
        float,
        int,
        list[str],
        list[tuple[float, float, float, float]],
        dict[tuple[int, int], int],
        list[tuple[float, float, float, float]],
    ]:
        p_wires: list[str] = ['  <g class="wires">', *placement.box_internal_svg]
        p_len = 0.0
        p_bends = 0
        p_stubbed: list[str] = []
        p_segs: list[tuple[float, float, float, float]] = []
        p_occ: dict[tuple[int, int], int] = {}
        p_labels: list[tuple[float, float, float, float]] = list(port_badge_boxes)
        p_prior: list[tuple[float, float, float, float]] = list(base_prior_segs)
        for net in net_order:
            dc_val = dc_map.get(net.lower())
            net_pts_cur = net_points[net]
            other_pin_pts = [
                pt for pt in all_pin_pts if not any(abs(pt[0] - p[0]) < 1.0 and abs(pt[1] - p[1]) < 1.0 for p in net_pts_cur)
            ]
            w_lines, w_len, w_bends, is_stub, segs = _route_net_orthogonal(
                net,
                net_pts_cur,
                dc_val=dc_val,
                obstacles=all_bboxes,
                occupancy=p_occ,
                used_labels=p_labels,
                prefer_outer_lane=(net in feedback_nets and len(net_pts_cur) >= 3),
                other_pins=other_pin_pts,
                prior_segs=p_prior,
                aux_obstacles=aux_obstacles,
                allow_distant_stubs=allow_stubs,
                min_stub_span_x=eff_stub_span,
                history_cost=hist_cost,
                max_expansions=(3000 if len(module.instances) > 10 else (10000 if len(module.instances) >= 2 else _ASTAR_MAX_EXPANSIONS)),
            )
            p_wires.extend(w_lines)
            p_len += w_len
            p_bends += w_bends
            p_segs.extend(segs)
            p_prior.extend(segs)
            if is_stub:
                p_stubbed.append(net)
        p_wires.append("  </g>")
        return p_wires, p_len, p_bends, p_stubbed, p_segs, p_occ, p_labels

    wires_svg, total_wire_len, total_bends, stubbed_nets, all_segments, occupancy, used_labels = _run_routing_pass(
        ordered_nets
    )
    # Pass 2 negotiated rip-up & reroute: promote failed nets first with congestion history penalty
    if stubbed_nets and len(ordered_nets) <= 80:
        history_cost: dict[tuple[int, int], float] = {
            cell: 3.0 * cnt for cell, cnt in occupancy.items() if cnt >= 1
        }
        stub_set = set(stubbed_nets)
        pass2_order = sorted(stubbed_nets, key=lambda n: (_net_hpwl(n), n)) + [
            n for n in ordered_nets if n not in stub_set
        ]
        p2 = _run_routing_pass(pass2_order, hist_cost=history_cost)
        p1_cross = _count_wire_crossings(all_segments, all_bboxes, aux_obstacles=aux_obstacles)
        p2_cross = _count_wire_crossings(p2[4], all_bboxes, aux_obstacles=aux_obstacles)
        if (len(p2[3]), p2_cross, p2[1]) < (len(stubbed_nets), p1_cross, total_wire_len):
            wires_svg, total_wire_len, total_bends, stubbed_nets, all_segments, occupancy, used_labels = p2
    distant_stubs = len(stubbed_nets)

    # Pure geometric pin coordinate table (zero net metadata) for zero-trust audit
    pin_coords: dict[tuple[str, str], tuple[float, float]] = {}
    for ref, sym in placed_devs.items():
        for pname, coord in sym.pins.items():
            pin_coords[(ref, pname)] = coord
    for iname, sym in placed_insts.items():
        for pname, coord in sym.pins.items():
            pin_coords[(f"inst:{iname}", pname)] = coord

    # P7: Compute 8-dimensional tiered layout quality metrics
    overlaps = _count_overlaps(all_bboxes)
    crossings = _count_wire_crossings(all_segments, all_bboxes, aux_obstacles=aux_obstacles)
    label_collisions = _count_overlaps(used_labels)
    utilization, aspect_ratio = _compute_compactness_metrics(all_bboxes)
    aspect_penalty = max(0.0, (aspect_ratio - 3.5) * 4.0)
    compact_bonus = 2.0 if 0.25 <= utilization <= 0.55 else 0.0
    # Honest stub penalty: exempt only hierarchical multi-instance bus stubs when full routing fails
    if len(module.instances) >= 2:
        stub_penalized_nets = sum(1 for n in stubbed_nets if not re.search(r"\d+$", n))
    else:
        stub_penalized_nets = distant_stubs
    routed_nets = max(1, len(net_points))
    bend_penalty = (total_bends / routed_nets) * 3.0
    len_penalty = (total_wire_len / routed_nets) * 0.008
    score = max(
        0.0,
        min(
            100.0,
            100.0
            - overlaps * 35.0
            - crossings * 25.0
            - label_collisions * 10.0
            - stub_penalized_nets * 4.0
            - bend_penalty
            - len_penalty
            - aspect_penalty
            + compact_bonus,
        ),
    )

    motif_summary = ", ".join(sorted({m.kind for m in motifs})) or "general"
    subtitle = module.desc or f"CktIR Analog Schematic ({motif_summary})"

    svg_lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{int(width)}" height="{int(height)}" '
        f'viewBox="0 0 {int(width)} {int(height)}" '
        f'font-family="Inter, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">',
        f'  <rect x="0.5" y="0.5" width="{int(width) - 1}" height="{int(height) - 1}" fill="#ffffff" stroke="#e2e8f0" stroke-width="1" rx="10"/>',
        f'  <line x1="20" y1="68" x2="{int(width) - 20}" y2="68" stroke="#f1f5f9" stroke-width="1.2"/>',
        f'  <text x="24" y="34" font-size="17" font-weight="700" fill="#0f172a">'
        f'{escape(module.name)} <tspan font-size="13" font-weight="500" fill="#64748b">({escape(module.kind)})</tspan></text>',
        f'  <text x="24" y="54" font-size="11.5" fill="#475569">{escape(subtitle)}</text>',
        f'  <text x="{int(width) - 24}" y="34" text-anchor="end" font-size="10.5" fill="#64748b">'
        f"motifs: {escape(motif_summary)} · util: {utilization:.0%} · score: {round(score, 1):.1f}</text>",
        *wires_svg,
        *rail_flags_svg,
        *port_badges_svg,
        *(sym.svg for sym in placed_devs.values()),
        *(sym.svg for sym in placed_insts.values()),
        "</svg>",
    ]
    prelim = CompiledSchematic(
        svg="\n".join(svg_lines) + "\n",
        motifs=motifs,
        metrics=LayoutMetrics(
            device_count=len(placed_devs),
            instance_count=len(placed_insts),
            motif_count=len(motifs),
            device_overlaps=overlaps,
            total_wire_length=round(total_wire_len, 1),
            wire_bends=total_bends,
            layout_score=round(score, 1),
            area_utilization=utilization,
            aspect_ratio=aspect_ratio,
            distant_net_stubs=distant_stubs,
            wire_device_crossings=crossings,
            label_collisions=label_collisions,
        ),
        boxes=boxes,
        pin_coords=pin_coords,
    )
    audit = audit_svg_connectivity(prelim, module)
    prelim.metrics = LayoutMetrics(
        device_count=len(placed_devs),
        instance_count=len(placed_insts),
        motif_count=len(motifs),
        device_overlaps=overlaps,
        total_wire_length=round(total_wire_len, 1),
        wire_bends=total_bends,
        layout_score=round(score, 1),
        area_utilization=utilization,
        aspect_ratio=aspect_ratio,
        distant_net_stubs=distant_stubs,
        wire_device_crossings=crossings,
        label_collisions=label_collisions,
        connectivity_opens=len(audit.opens),
        connectivity_shorts=len(audit.shorts),
        floating_ports=len(audit.floating_ports),
    )
    return prelim


_PATH_TOKEN_RE = re.compile(r"[ML]|-?\d+(?:\.\d+)?")


def _parse_svg_path_segments(d_attr: str) -> list[tuple[float, float, float, float]]:
    """Parse M/L SVG path commands into concrete (x1, y1, x2, y2) segments."""
    tokens = _PATH_TOKEN_RE.findall(d_attr)
    segs: list[tuple[float, float, float, float]] = []
    i = 0
    cur: tuple[float, float] | None = None
    cmd = ""
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("M", "L"):
            cmd = tok
            i += 1
            continue
        if i + 1 >= len(tokens):
            break
        x, y = float(tokens[i]), float(tokens[i + 1])
        i += 2
        if cmd == "M":
            cur = (x, y)
            cmd = "L"
        elif cmd == "L" and cur is not None:
            if abs(cur[0] - x) > 1e-6 or abs(cur[1] - y) > 1e-6:
                segs.append((cur[0], cur[1], x, y))
            cur = (x, y)
    return segs


def _pt_on_ortho_segment(px: float, py: float, seg: tuple[float, float, float, float], tol: float = 1.2) -> bool:
    """Return True if (px, py) lies on an orthogonal segment (diagonal segments are endpoint-only)."""
    x1, y1, x2, y2 = seg
    if abs(y1 - y2) < 0.5:
        return abs(py - y1) <= tol and (min(x1, x2) - tol <= px <= max(x1, x2) + tol)
    if abs(x1 - x2) < 0.5:
        return abs(px - x1) <= tol and (min(y1, y2) - tol <= py <= max(y1, y2) + tol)
    return False


def audit_svg_connectivity(compiled: CompiledSchematic, module: Module) -> ConnectivityAuditReport:
    """Zero-trust geometric connectivity audit over emitted SVG wire/junction/flag geometry.

    Reconstructs electrical equivalence classes strictly from emitted SVG segments,
    junction dots, visible net-stub/rail labels, and symbol pin world coordinates
    without consulting internal router net metadata.
    """
    root = ET.fromstring(compiled.svg)

    def _tag(el: ET.Element) -> str:
        return el.tag.rsplit("}", 1)[-1]

    wire_segs: list[tuple[float, float, float, float]] = []
    junctions: list[tuple[float, float]] = []
    # (bbox, label_text) for distant net stub pills inside <g class="wires">
    stub_labels: list[tuple[tuple[float, float, float, float], str]] = []
    # (anchor_pt, rail_name) for power/ground flags and unified power rails
    rail_anchors: list[tuple[tuple[float, float], str]] = []
    # (tip_anchor_pt, port_name) for directional port badges
    port_anchors: list[tuple[tuple[float, float], str]] = []

    for elem in root:
        t = _tag(elem)
        cls = elem.attrib.get("class", "")
        if t == "g" and cls == "wires":
            children = list(elem)
            pending_rect: tuple[float, float, float, float] | None = None
            for child in children:
                ct = _tag(child)
                if ct == "path":
                    wire_segs.extend(_parse_svg_path_segments(child.attrib.get("d", "")))
                elif ct == "circle":
                    cx = float(child.attrib.get("cx", "0"))
                    cy = float(child.attrib.get("cy", "0"))
                    junctions.append((cx, cy))
                elif ct == "rect" and child.attrib.get("fill") == "#ecfeff":
                    rx = float(child.attrib.get("x", "0"))
                    ry = float(child.attrib.get("y", "0"))
                    rw = float(child.attrib.get("width", "0"))
                    rh = float(child.attrib.get("height", "0"))
                    pending_rect = (rx, ry, rx + rw, ry + rh)
                elif ct == "text" and pending_rect is not None:
                    lbl = (child.text or "").strip()
                    if lbl:
                        stub_labels.append((pending_rect, lbl))
                    pending_rect = None
        elif t == "path" and elem.attrib.get("stroke") == "#dc2626":
            # Unified power rail bus: segments connect all attached power pins
            wire_segs.extend(_parse_svg_path_segments(elem.attrib.get("d", "")))
        elif t == "g" and cls in ("rail power", "rail ground", "power-flag", "ground-flag"):
            lbl = ""
            pts: list[tuple[float, float]] = []
            for child in elem:
                ct = _tag(child)
                if ct == "line":
                    pts.append((float(child.attrib["x1"]), float(child.attrib["y1"])))
                    pts.append((float(child.attrib["x2"]), float(child.attrib["y2"])))
                elif ct == "text":
                    lbl = (child.text or "").strip()
            if lbl and pts:
                # First line's (x1, y1) is the pin anchor in draw_power_flag / draw_ground_flag
                rail_anchors.append((pts[0], lbl))
        elif t == "g" and cls == "port-badge":
            lbl = ""
            tip_pt: tuple[float, float] | None = None
            for child in elem:
                ct = _tag(child)
                if ct == "polygon":
                    raw_pts = child.attrib.get("points", "").strip().split()
                    if raw_pts:
                        tx_s, ty_s = raw_pts[0].split(",", 1)
                        tip_pt = (float(tx_s), float(ty_s))
                elif ct == "text":
                    lbl = (child.text or "").strip()
            if lbl and tip_pt is not None:
                port_anchors.append((tip_pt, lbl))

    # Union-Find over segment indices, pin indices, stub-label nodes, and rail-label nodes
    parent: dict[str, str] = {}

    def _find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: str, b: str) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    # 1. Connect wire segments sharing endpoints or touching orthogonally at an endpoint (T-tap)
    #    Diagonal segments (45-deg cross-coupled latches) ONLY connect at their endpoints.
    seg_nodes = [f"seg:{i}" for i in range(len(wire_segs))]
    for sn in seg_nodes:
        _find(sn)
    for i, s1 in enumerate(wire_segs):
        p1a, p1b = (s1[0], s1[1]), (s1[2], s1[3])
        is_diag1 = abs(s1[0] - s1[2]) >= 0.5 and abs(s1[1] - s1[3]) >= 0.5
        for j in range(i + 1, len(wire_segs)):
            s2 = wire_segs[j]
            p2a, p2b = (s2[0], s2[1]), (s2[2], s2[3])
            is_diag2 = abs(s2[0] - s2[2]) >= 0.5 and abs(s2[1] - s2[3]) >= 0.5
            # Endpoint-to-endpoint contact (works for both orthogonal & diagonal)
            if (
                math.hypot(p1a[0] - p2a[0], p1a[1] - p2a[1]) <= 1.2
                or math.hypot(p1a[0] - p2b[0], p1a[1] - p2b[1]) <= 1.2
                or math.hypot(p1b[0] - p2a[0], p1b[1] - p2a[1]) <= 1.2
                or math.hypot(p1b[0] - p2b[0], p1b[1] - p2b[1]) <= 1.2
            ):
                _union(seg_nodes[i], seg_nodes[j])
                continue
            # Endpoint-on-orthogonal-segment T-tap (diagonal segments never T-tap mid-segment)
            if not is_diag2 and (_pt_on_ortho_segment(p1a[0], p1a[1], s2) or _pt_on_ortho_segment(p1b[0], p1b[1], s2)):
                _union(seg_nodes[i], seg_nodes[j])
            elif not is_diag1 and (_pt_on_ortho_segment(p2a[0], p2a[1], s1) or _pt_on_ortho_segment(p2b[0], p2b[1], s1)):
                _union(seg_nodes[i], seg_nodes[j])

    # 2. Explicit junction dots unite all orthogonal segments passing through them
    for jx, jy in junctions:
        hit_segs = [seg_nodes[i] for i, s in enumerate(wire_segs) if _pt_on_ortho_segment(jx, jy, s, tol=1.5)]
        for k in range(1, len(hit_segs)):
            _union(hit_segs[0], hit_segs[k])

    # 3. Distant net stubs sharing the same visible label unite with the free wire tip pointing into each pill edge
    # Compute endpoint incidence count so we only match true open stub tips (degree-1 endpoints)
    ep_counts: dict[tuple[int, int], int] = defaultdict(int)
    for s in wire_segs:
        ep_counts[(round(s[0] * 2), round(s[1] * 2))] += 1
        ep_counts[(round(s[2] * 2), round(s[3] * 2))] += 1
    free_tips: list[tuple[int, float, float]] = []
    for i, s in enumerate(wire_segs):
        for ex, ey in ((s[0], s[1]), (s[2], s[3])):
            if ep_counts[(round(ex * 2), round(ey * 2))] == 1:
                free_tips.append((i, ex, ey))

    for (bx1, by1, bx2, by2), lbl in stub_labels:
        lbl_node = f"stub:{lbl}"
        _find(lbl_node)
        bx_c = (bx1 + bx2) / 2.0
        by_c = (by1 + by2) / 2.0
        # Exact geometric contact targets: 2px outside each of the 4 edge midpoints of the pill
        edge_targets = (
            (bx1 - 2.0, by_c),
            (bx2 + 2.0, by_c),
            (bx_c, by1 - 2.0),
            (bx_c, by2 + 2.0),
        )
        best_idx: int | None = None
        best_dist = 999.0
        for i, ex, ey in free_tips:
            d = min(math.hypot(ex - tx, ey - ty) for tx, ty in edge_targets)
            if d < best_dist:
                best_dist = d
                best_idx = i
        if best_idx is not None and best_dist <= 3.5:
            _union(lbl_node, seg_nodes[best_idx])
        else:
            # Fallback for nudged pills whose leader line was blocked by obstacles: nearest free tip outside pill
            best_idx = None
            best_dist = 999.0
            for i, ex, ey in free_tips:
                if bx1 <= ex <= bx2 and by1 <= ey <= by2:
                    continue
                dx = max(bx1 - ex, 0.0, ex - bx2)
                dy = max(by1 - ey, 0.0, ey - by2)
                d = math.hypot(dx, dy)
                if d < best_dist:
                    best_dist = d
                    best_idx = i
            if best_idx is not None and best_dist <= 80.0:
                _union(lbl_node, seg_nodes[best_idx])

    # 4. Connect pins to touching segments & rail flags
    pin_keys = list(compiled.pin_coords.keys())
    for pk in pin_keys:
        px, py = compiled.pin_coords[pk]
        pnode = f"pin:{pk[0]}:{pk[1]}"
        _find(pnode)
        for i, s in enumerate(wire_segs):
            p1a, p1b = (s[0], s[1]), (s[2], s[3])
            if (
                math.hypot(px - p1a[0], py - p1a[1]) <= 1.5
                or math.hypot(px - p1b[0], py - p1b[1]) <= 1.5
                or _pt_on_ortho_segment(px, py, s, tol=1.2)
            ):
                _union(pnode, seg_nodes[i])
        for (ax, ay), rlbl in rail_anchors:
            if math.hypot(px - ax, py - ay) <= 1.5:
                _union(pnode, f"rail:{rlbl}")

    # 5. Also unite unified power rail segments with individual power flags sharing the same rail label
    #    (detect unified rail text labels immediately above red rail paths)
    red_rail_texts: list[tuple[float, float, str]] = []
    for elem in root:
        if _tag(elem) == "text" and elem.attrib.get("fill") == "#dc2626":
            lbl = (elem.text or "").strip()
            if lbl:
                red_rail_texts.append((float(elem.attrib.get("x", "0")), float(elem.attrib.get("y", "0")), lbl))
    for rx, ry, rlbl in red_rail_texts:
        for i, s in enumerate(wire_segs):
            if abs(s[1] - s[3]) < 0.5 and abs((s[1] - 7.0) - ry) <= 3.0 and (min(s[0], s[2]) <= rx <= max(s[0], s[2])):
                _union(seg_nodes[i], f"rail:{rlbl}")

    # 6. Compare reconstructed pin equivalence classes against ground-truth module netlist
    net_to_pin_nodes: dict[str, list[str]] = defaultdict(list)
    for ref, dev in module.devices.items():
        for pname, net in dev.pins.items():
            if net and (ref, pname) in compiled.pin_coords:
                net_to_pin_nodes[net].append(f"pin:{ref}:{pname}")
    for iname, inst in module.instances.items():
        for pname, net in inst.pin_bindings.items():
            if net and (f"inst:{iname}", pname) in compiled.pin_coords:
                net_to_pin_nodes[net].append(f"pin:inst:{iname}:{pname}")

    opens: list[str] = []
    comp_to_nets: dict[str, set[str]] = defaultdict(set)
    for net, pnodes in sorted(net_to_pin_nodes.items()):
        roots = {_find(pn) for pn in pnodes}
        if len(pnodes) >= 2 and len(roots) > 1:
            opens.append(net)
        for r in roots:
            comp_to_nets[r].add(net)

    shorts_set: set[tuple[str, str]] = set()
    for nets in comp_to_nets.values():
        if len(nets) >= 2:
            snets = sorted(nets)
            for i in range(len(snets)):
                for j in range(i + 1, len(snets)):
                    shorts_set.add((snets[i], snets[j]))

    # 7. Verify every rendered port badge has an incident wire connected to its net's pins
    floating_set: set[str] = set()
    for (px, py), plbl in port_anchors:
        port_node = f"port:{plbl}"
        _find(port_node)
        touched = False
        for i, s in enumerate(wire_segs):
            p1a, p1b = (s[0], s[1]), (s[2], s[3])
            if (
                math.hypot(px - p1a[0], py - p1a[1]) <= 1.5
                or math.hypot(px - p1b[0], py - p1b[1]) <= 1.5
                or _pt_on_ortho_segment(px, py, s, tol=1.2)
            ):
                _union(port_node, seg_nodes[i])
                touched = True
        if not touched:
            floating_set.add(plbl)
        elif plbl in net_to_pin_nodes:
            pin_roots = {_find(pn) for pn in net_to_pin_nodes[plbl]}
            if _find(port_node) not in pin_roots:
                floating_set.add(plbl)

    shorts = tuple(sorted(shorts_set))
    opens_t = tuple(sorted(opens))
    floating_t = tuple(sorted(floating_set))
    return ConnectivityAuditReport(
        opens=opens_t,
        shorts=shorts,
        passed=(not opens_t and not shorts and not floating_t),
        floating_ports=floating_t,
    )


def render_module_svg(
    module: Module,
    *,
    dc_op: Mapping[str, float] | None = None,
    instance_prefix: str = "",
) -> str:
    """Render a CktIR Module into a routed analog schematic SVG."""
    return compile_schematic(module, dc_op=dc_op, instance_prefix=instance_prefix).svg
