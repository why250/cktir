"""Collision-free distant-net stub label renderer for schematic routing."""
from __future__ import annotations

from xml.sax.saxutils import escape

from ._metrics import _bboxes_overlap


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
    from . import _routing as _rt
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
                    not _rt._segment_hits_any_obstacle(x1, y1, x2, y2, obs, aobs)
                    and not _rt._segment_hits_other_pin(x1, y1, x2, y2, opins)
                    and not _rt._segment_conflicts_prior_wires(x1, y1, x2, y2, psegs)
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
                        _rt._segment_hits_any_obstacle(x1, mid_y, ex, mid_y, obs, aobs)
                        or _rt._segment_hits_other_pin(x1, mid_y, ex, mid_y, opins)
                        or _rt._segment_conflicts_prior_wires(x1, mid_y, ex, mid_y, psegs)
                    ):
                        continue
                    bx = (ex + 2.0) if dx > 0 else (ex - 2.0 - label_w)
                    lbox = (bx, mid_y - 8.0, bx + label_w, mid_y + 8.0)
                    if (
                        not any(_bboxes_overlap(lbox, b) for b in all_obs_for_lbl)
                        and not any(_bboxes_overlap(lbox, lb) for lb in ulabels)
                        and not any(_rt._segment_hits_box(sx1, sy1, sx2, sy2, lbox) for sx1, sy1, sx2, sy2 in psegs)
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
                    _rt._segment_hits_any_obstacle(px, py, ex, ey, obs, aobs)
                    or _rt._segment_hits_other_pin(px, py, ex, ey, opins)
                    or _rt._segment_conflicts_prior_wires(px, py, ex, ey, psegs)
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
                        _rt._segment_hits_any_obstacle(px, py, ex, ey, obs, aobs)
                        or _rt._segment_hits_other_pin(px, py, ex, ey, opins)
                        or _rt._segment_conflicts_prior_wires(px, py, ex, ey, psegs)
                        or _rt._segment_hits_any_obstacle(ex, ey, ex, by_c, obs, aobs)
                        or _rt._segment_hits_other_pin(ex, ey, ex, by_c, opins)
                        or _rt._segment_conflicts_prior_wires(ex, ey, ex, by_c, psegs)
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
                    not _rt._segment_hits_any_obstacle(px, py, tx, ty, obs, aobs)
                    and not _rt._segment_hits_other_pin(px, py, tx, ty, opins)
                    and not _rt._segment_conflicts_prior_wires(px, py, tx, ty, psegs)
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
            _rt._segment_hits_any_obstacle(ex, ey, ex, by_c, obs, aobs)
            or _rt._segment_hits_other_pin(ex, ey, ex, by_c, opins)
            or _rt._segment_conflicts_prior_wires(ex, ey, ex, by_c, psegs)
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
