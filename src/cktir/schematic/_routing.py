"""Orthogonal A* routing, obstacle checking, and distant-stub rendering."""
from __future__ import annotations

import heapq
import math
from collections import defaultdict
from collections.abc import Mapping
from html import escape

from ..model import Device
from ._metrics import _bboxes_overlap

_DISTANT_SPAN_X = 360.0
_DISTANT_MANHATTAN = 520.0
_ASTAR_GRID = 20.0
_ASTAR_MAX_EXPANSIONS = 25000
_ASTAR_STEP_COST = 1.0
_ASTAR_BEND_COST = 3.0
_ASTAR_WIRE_CROSS_COST = 5.0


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
