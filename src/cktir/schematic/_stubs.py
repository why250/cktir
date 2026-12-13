"""Collision-free distant-net stub label renderer for schematic routing."""
from __future__ import annotations

from xml.sax.saxutils import escape

from ._metrics import _bboxes_overlap


def _render_distant_stubs(
    net: str, points: list[tuple[float, float]], *, stroke: str, dc_val: float | None = None,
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
    wire_len, stub_len = 0.0, 14.0
    obs, aobs = obstacles or [], aux_obstacles or []
    all_obs_for_lbl = obs + aobs
    opins, psegs = other_pins or [], prior_segs or []
    ulabels = used_labels if used_labels is not None else []
    label_w = max(28.0, len(net) * 6.0 + 8.0)

    def _seg_clear(x1: float, y1: float, x2: float, y2: float) -> bool:
        return (
            not _rt._segment_hits_any_obstacle(x1, y1, x2, y2, obs, aobs)
            and not _rt._segment_hits_other_pin(x1, y1, x2, y2, opins)
            and not _rt._segment_conflicts_prior_wires(x1, y1, x2, y2, psegs)
        )

    def _box_clear(lbox: tuple[float, float, float, float], check_wires: bool = False) -> bool:
        if any(_bboxes_overlap(lbox, b) for b in all_obs_for_lbl) or any(_bboxes_overlap(lbox, lb) for lb in ulabels):
            return False
        return not (check_wires and any(_rt._segment_hits_box(*s, lbox) for s in psegs))

    # Join vertically stacked co-located pins (e.g. M5.D-M3.D, M3.S-M1.D) with one vertical wire + shared pill
    consumed: set[int] = set()
    for i, (x1, y1) in enumerate(points):
        if i in consumed:
            continue
        best_j, best_dy = None, 165.0
        for j in range(i + 1, len(points)):
            if j in consumed:
                continue
            x2, y2 = points[j]
            dy = abs(y2 - y1)
            if abs(x1 - x2) < 1.0 and 16.0 <= dy <= best_dy and _seg_clear(x1, y1, x2, y2):
                best_j, best_dy = j, dy
        if best_j is None:
            continue
        x2, y2 = points[best_j]
        base_mid_y, lo_y, hi_y = (y1 + y2) / 2.0, min(y1, y2), max(y1, y2)
        cand_ys = [base_mid_y] + [
            base_mid_y + off for off in (34.0, -34.0, 22.0, -22.0) if lo_y + 12.0 <= base_mid_y + off <= hi_y - 12.0
        ]
        placed_mid = False
        for mid_y in cand_ys:
            for dx in (-1.0, 1.0):
                ex = x1 + dx * 10.0
                if not _seg_clear(x1, mid_y, ex, mid_y):
                    continue
                bx = (ex + 2.0) if dx > 0 else (ex - 2.0 - label_w)
                lbox = (bx, mid_y - 8.0, bx + label_w, mid_y + 8.0)
                if _box_clear(lbox, check_wires=True):
                    consumed.update((i, best_j))
                    subpaths.extend([
                        f"M {x1:.1f} {y1:.1f} L {x1:.1f} {mid_y:.1f}",
                        f"M {x1:.1f} {mid_y:.1f} L {x2:.1f} {y2:.1f}",
                        f"M {x1:.1f} {mid_y:.1f} L {ex:.1f} {mid_y:.1f}",
                    ])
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

    dirs = ((1.0, 0.0), (-1.0, 0.0), (0.0, -1.0), (0.0, 1.0))
    for idx, (px, py) in enumerate(points):
        if idx in consumed:
            continue
        chosen: tuple[float, float, float, float] | None = None
        # 1) Try zero-nudge straight stubs across all 4 directions first
        for slen in (stub_len, 24.0, 34.0, 48.0, 64.0, 84.0):
            for dx, dy in dirs:
                ex, ey = px + dx * slen, py + dy * slen
                if not _seg_clear(px, py, ex, ey):
                    continue
                bx = (ex + 2.0) if dx > 0 else ((ex - 2.0 - label_w) if dx < 0 else (ex - label_w / 2.0))
                by_c = ey if dx != 0 else (ey + dy * 10.0)
                if _box_clear((bx, by_c - 8.0, bx + label_w, by_c + 8.0)):
                    chosen = (ex, ey, bx, by_c)
                    break
            if chosen is not None:
                break
        # 2) If all straight slots are occupied, try horizontal stub + clear vertical leader to nudged pill
        if chosen is None:
            for slen in (stub_len, 28.0, 44.0, 64.0, 90.0):
                for nudge in (-18.0, 18.0, -36.0, 36.0, -54.0, 54.0, -72.0, 72.0):
                    for dx in (1.0, -1.0):
                        ex, ey, by_c = px + dx * slen, py, py + nudge
                        if not (_seg_clear(px, py, ex, ey) and _seg_clear(ex, ey, ex, by_c)):
                            continue
                        bx = (ex + 2.0) if dx > 0 else (ex - 2.0 - label_w)
                        if _box_clear((bx, by_c - 8.0, bx + label_w, by_c + 8.0)):
                            chosen = (ex, ey, bx, by_c)
                            break
                    if chosen is not None:
                        break
                if chosen is not None:
                    break
        if chosen is None:
            ex, ey = px, py - stub_len
            for dx, dy in dirs:
                tx, ty = px + dx * stub_len, py + dy * stub_len
                if _seg_clear(px, py, tx, ty):
                    ex, ey = tx, ty
                    break
            bx, by_c = ((ex - 2.0 - label_w) if ex < px else (ex + 2.0)), ey
            for nudge in (0.0, -18.0, 18.0, -36.0, 36.0, -54.0, 54.0):
                if nudge != 0.0 and not _seg_clear(ex, ey, ex, ey + nudge):
                    continue
                if not any(_bboxes_overlap((bx, ey + nudge - 8.0, bx + label_w, ey + nudge + 8.0), lb) for lb in ulabels):
                    by_c = ey + nudge
                    break
            chosen = (ex, ey, bx, by_c)

        ex, ey, bx, by_c = chosen
        ulabels.append((bx, by_c - 8.0, bx + label_w, by_c + 8.0))
        subpaths.append(f"M {px:.1f} {py:.1f} L {ex:.1f} {ey:.1f}")
        segs.append((px, py, ex, ey))
        wire_len += abs(ex - px) + abs(ey - py)
        if abs(by_c - ey) > 10.0 and _seg_clear(ex, ey, ex, by_c):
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
