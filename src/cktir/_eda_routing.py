"""Shared stdlib orthogonal trunk-and-drop schematic router for EDA backends."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class RoutedWire:
    """Single orthogonal wire segment on a named electrical net."""

    x1: float
    y1: float
    x2: float
    y2: float
    net: str


@dataclass(frozen=True)
class RoutingPlan:
    """Result of orthogonal net routing across all signal nets in a module."""

    wires: tuple[RoutedWire, ...]
    junctions: tuple[tuple[float, float, str], ...]
    stub_pins: tuple[tuple[float, float, str], ...]


def _q(val: float) -> int:
    """Quantize coordinates to 0.001 units for exact KiCad/LTspice/Xschem comparison."""
    return round(val * 1000.0)


def _uq(qval: int) -> float:
    return round(qval / 1000.0, 4)


def route_nets_orthogonal(
    net_pins: Mapping[str, Sequence[tuple[float, float]]],
    *,
    grid_step: float,
    all_pin_coords: Mapping[tuple[float, float], set[str]] | None = None,
    avoid_collisions: bool = True,
    max_tracks: int = 60,
) -> RoutingPlan:
    """Route multi-pin nets orthogonally with sub-grid-accurate collision avoidance."""
    step_q = _q(grid_step)
    pin_pts: dict[tuple[int, int], set[str]] = {}
    if all_pin_coords:
        for (px, py), pnets in all_pin_coords.items():
            pin_pts.setdefault((_q(px), _q(py)), set()).update(pnets)

    wire_pts: dict[tuple[int, int], set[str]] = {}
    emitted_h: list[tuple[int, int, int, str]] = []
    emitted_v: list[tuple[int, int, int, str]] = []
    wires_out: list[RoutedWire] = []
    junctions_out: list[tuple[float, float, str]] = []
    stub_pins_out: list[tuple[float, float, str]] = []

    def _seg_hits_other(x1: int, y1: int, x2: int, y2: int, net: str) -> bool:
        if not avoid_collisions:
            return False
        if x1 == x2:
            lo_y, hi_y = min(y1, y2), max(y1, y2)
            if any(px == x1 and lo_y <= py <= hi_y and any(p != net for p in pnets) for d in (pin_pts, wire_pts) for (px, py), pnets in d.items()):
                return True
            if any(vx == x1 and max(lo_y, vlo) <= min(hi_y, vhi) and vnet != net for vx, vlo, vhi, vnet in emitted_v):
                return True
            return any(hnet != net and hlo <= x1 <= hhi and hy in (lo_y, hi_y) for hy, hlo, hhi, hnet in emitted_h)
        if y1 == y2:
            lo_x, hi_x = min(x1, x2), max(x1, x2)
            if any(py == y1 and lo_x <= px <= hi_x and any(p != net for p in pnets) for d in (pin_pts, wire_pts) for (px, py), pnets in d.items()):
                return True
            if any(hy == y1 and max(lo_x, hlo) <= min(hi_x, hhi) and hnet != net for hy, hlo, hhi, hnet in emitted_h):
                return True
            return any(vnet != net and vlo <= y1 <= vhi and vx in (lo_x, hi_x) for vx, vlo, vhi, vnet in emitted_v)
        return False

    def _emit(x1: int, y1: int, x2: int, y2: int, net: str) -> None:
        if x1 == x2 and y1 == y2:
            return
        wire_pts.setdefault((x1, y1), set()).add(net)
        wire_pts.setdefault((x2, y2), set()).add(net)
        if x1 == x2:
            emitted_v.append((x1, min(y1, y2), max(y1, y2), net))
        elif y1 == y2:
            emitted_h.append((y1, min(x1, x2), max(x1, x2), net))
        wires_out.append(RoutedWire(_uq(x1), _uq(y1), _uq(x2), _uq(y2), net))

    def _plan_drop(px: int, py: int, ty: int, net: str) -> tuple[int, list[tuple[int, int, int, int]]] | None:
        if py == ty:
            return None if _seg_hits_other(px, ty, px, ty, net) else (px, [])
        if not _seg_hits_other(px, py, px, ty, net):
            return (px, [(px, py, px, ty)])
        for k in range(1, 20):
            for dx in (k * step_q, -k * step_q):
                nx = px + dx
                if not _seg_hits_other(px, py, nx, py, net) and not _seg_hits_other(nx, py, nx, ty, net):
                    return (nx, [(px, py, nx, py), (nx, py, nx, ty)])
        return None

    def _route_trunk(uniq: list[tuple[int, int]], base_ty: int, net: str) -> bool:
        best: tuple[int, int, int, int, int, list[tuple[int, int, int, int]], list[int]] | None = None
        for k in range(max_tracks):
            for dy in ((0,) if k == 0 else (k * step_q, -k * step_q)):
                ty = base_ty + dy
                land_xs: list[int] = []
                all_segs: list[tuple[int, int, int, int]] = []
                jogs, ok = 0, True
                for px, py in uniq:
                    planned = _plan_drop(px, py, ty, net)
                    if planned is None:
                        ok = False
                        break
                    lx, segs = planned
                    land_xs.append(lx)
                    jogs += int(len(segs) > 1)
                    all_segs.extend(segs)
                if not ok:
                    continue
                tlo, thi = min(land_xs), max(land_xs)
                if _seg_hits_other(tlo, ty, thi, ty, net):
                    continue
                score = (jogs, abs(dy))
                if jogs == 0 or best is None or score < (best[0], best[1]):
                    best = (jogs, abs(dy), ty, tlo, thi, all_segs, land_xs)
                    if jogs == 0:
                        break
            if best is not None and best[0] == 0:
                break
        if best is None:
            return False
        _, _, ty, tlo, thi, all_segs, land_xs = best
        _emit(tlo, ty, thi, ty, net)
        for ax, ay, bx, by in all_segs:
            _emit(ax, ay, bx, by, net)
        seen_j: set[int] = set()
        for lx, (_, py) in zip(land_xs, uniq, strict=True):
            if tlo < lx < thi and py != ty and lx not in seen_j:
                seen_j.add(lx)
                junctions_out.append((_uq(lx), _uq(ty), net))
        return True

    for net, raw_pts in sorted(net_pins.items()):
        q_pts = [(_q(px), _q(py)) for px, py in raw_pts]
        uniq = list(dict.fromkeys(q_pts))
        if not uniq:
            continue
        if len(uniq) == 1:
            if len(q_pts) == 1:
                stub_pins_out.append((_uq(uniq[0][0]), _uq(uniq[0][1]), net))
            continue
        if len(uniq) == 2:
            (x1, y1), (x2, y2) = uniq
            if (x1 == x2 or y1 == y2) and not _seg_hits_other(x1, y1, x2, y2, net):
                _emit(x1, y1, x2, y2, net)
                continue
            l_bend = next(
                ((cx, cy) for cx, cy in ((x1, y2), (x2, y1)) if y1 != y2 and not _seg_hits_other(x1, y1, cx, cy, net) and not _seg_hits_other(cx, cy, x2, y2, net)),
                None,
            )
            if l_bend is not None:
                _emit(x1, y1, l_bend[0], l_bend[1], net)
                _emit(l_bend[0], l_bend[1], x2, y2, net)
                continue
            base_ty = y1 + (step_q if y1 == y2 else 0)
        else:
            ys = sorted(pt[1] for pt in uniq)
            mid_y = ys[len(ys) // 2]
            base_ty = round(mid_y / step_q) * step_q if step_q > 0 else mid_y
        if not _route_trunk(uniq, base_ty, net):
            for px, py in uniq:
                stub_pins_out.append((_uq(px), _uq(py), net))

    return RoutingPlan(wires=tuple(wires_out), junctions=tuple(junctions_out), stub_pins=tuple(stub_pins_out))
@dataclass(frozen=True)
class PlacedSymbolPlan:
    """Upstream component placement produced by a schematic layout compiler."""

    ref: str
    x: float
    y: float
    orient: str = "R0"


@dataclass
class ModuleGeometryPlan:
    """Module-level placement & optional wire geometry handoff for EDA backends."""

    module_name: str
    grid_step: float
    placements: dict[str, PlacedSymbolPlan] = field(default_factory=dict)
    wires: dict[str, tuple[tuple[float, float, float, float], ...]] = field(default_factory=dict)


def reanchor_geometry_plan(
    plan: ModuleGeometryPlan,
    devices: Mapping[str, object],
    target_grid_step: float,
    allowed_orients_fn: Callable[[str, object], tuple[str, ...]],
    *,
    scale: float = 1.0,
    min_sep_x: float = 0.0,
    min_sep_y: float = 0.0,
) -> dict[str, tuple[str, float, float]]:
    """Scale upstream layout coordinates to target EDA grid and prevent symbol overlaps."""
    placed: list[tuple[float, float]] = []
    out: dict[str, tuple[str, float, float]] = {}

    def _clear(cx: float, cy: float) -> bool:
        return all(abs(cx - px) >= min_sep_x - 1e-4 or abs(cy - py) >= min_sep_y - 1e-4 for px, py in placed)

    for ref, dev in devices.items():
        if ref not in plan.placements:
            continue
        sym_p = plan.placements[ref]
        ox = round(round((sym_p.x * scale) / target_grid_step) * target_grid_step, 4)
        oy = round(round((sym_p.y * scale) / target_grid_step) * target_grid_step, 4)
        allowed = allowed_orients_fn(ref, dev)
        orient = sym_p.orient if sym_p.orient in allowed else allowed[0]
        if (min_sep_x > 0 or min_sep_y > 0) and not _clear(ox, oy):
            for step in range(1, 20):
                found = next(((ox, round(oy + dy, 4)) for dy in (step * target_grid_step, -step * target_grid_step) if _clear(ox, oy + dy)), None)
                if found is not None:
                    ox, oy = found
                    break
        placed.append((ox, oy))
        out[ref] = (orient, ox, oy)
    return out


def resolve_upstream_geometry(
    design: object, *, layout_compiler: str = "auto", solver: str = "default",
) -> dict[str, ModuleGeometryPlan] | None:
    """Resolve optional upstream ModuleGeometryPlan map from cktir-flow if requested/available."""
    if layout_compiler == "builtin":
        return None
    from .schematic import SchematicCompilerUnavailableError, get_schematic_compiler

    try:
        plugin = get_schematic_compiler("flow")
    except SchematicCompilerUnavailableError:
        if layout_compiler == "flow":
            raise
        return None
    if not hasattr(plugin, "compile_geometry"):
        if layout_compiler == "flow":
            raise SchematicCompilerUnavailableError("Installed 'flow' compiler lacks compile_geometry().")
        return None
    out: dict[str, ModuleGeometryPlan] = {}
    for mod_name, mod in getattr(design, "modules", {}).items():
        raw = plugin.compile_geometry(mod, solver=solver)
        placements = {
            ref: PlacedSymbolPlan(ref=ref, x=float(p.x), y=float(p.y), orient=str(getattr(p, "orient", "R0")))
            for ref, p in (getattr(raw, "placements", {}) or {}).items()
        }
        out[mod_name] = ModuleGeometryPlan(
            module_name=str(getattr(raw, "module_name", mod_name)),
            grid_step=float(getattr(raw, "grid_step", 20.0)),
            placements=placements,
            wires=dict(getattr(raw, "wires", {}) or {}),
        )
    return out
