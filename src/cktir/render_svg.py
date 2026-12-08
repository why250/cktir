"""Topology-aware analog schematic SVG compiler for CktIR v1.2."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from html import escape

from .model import Device, Module
from .motifs import Motif, classify_rails, detect_motifs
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

# Thresholds derived from textbook compact layout guidelines (1 device pitch ~ 60-80px)
_DISTANT_SPAN_X = 360.0
_DISTANT_MANHATTAN = 520.0


@dataclass(frozen=True)
class LayoutMetrics:
    """Quantitative schematic layout quality metrics."""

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


@dataclass
class CompiledSchematic:
    """Complete compiled schematic result including SVG, motifs, and quality metrics."""

    svg: str
    motifs: list[Motif] = field(default_factory=list)
    metrics: LayoutMetrics = field(default_factory=lambda: LayoutMetrics(0, 0, 0, 0, 0.0, 0, 100.0))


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


def _render_device_symbol(dev: Device, cx: float, cy: float, *, flip_x: bool = False, horizontal: bool = False) -> SymbolRender:
    title = f"{dev.ref} ({dev.kind}.{dev.variant})"
    sub = _device_subtitle(dev)
    if dev.kind in ("nmos", "pmos"):
        return draw_mosfet(cx, cy, kind=dev.kind, ref=dev.ref, title=title, subtitle=sub, flip_x=flip_x)
    if dev.kind in ("npn", "pnp"):
        return draw_bjt(cx, cy, kind=dev.kind, ref=dev.ref, title=title, subtitle=sub, flip_x=flip_x)
    return draw_two_terminal(cx, cy, kind=dev.kind, ref=dev.ref, title=title, subtitle=sub, horizontal=horizontal)


def _pick_clear_trunk_y(
    candidate_y: float,
    min_x: float,
    max_x: float,
    obstacles: list[tuple[float, float, float, float]],
) -> float:
    """Shift a horizontal routing trunk Y away from device symbol bodies if obstructed."""

    def _hits(y: float) -> bool:
        for ox1, oy1, ox2, oy2 in obstacles:
            if not (max_x <= ox1 + 4 or min_x >= ox2 - 4) and (oy1 + 6 < y < oy2 - 6):
                return True
        return False

    if not _hits(candidate_y):
        return candidate_y
    for delta in (24.0, -24.0, 44.0, -44.0, 64.0, -64.0):
        if not _hits(candidate_y + delta):
            return candidate_y + delta
    return candidate_y


def _render_distant_stubs(
    net: str,
    points: list[tuple[float, float]],
    *,
    stroke: str,
    dc_val: float | None = None,
) -> tuple[list[str], float, int]:
    """Emit short local labeled stubs instead of long cross-canvas perimeter wires."""
    svg: list[str] = []
    subpaths: list[str] = []
    wire_len = 0.0
    stub_len = 16.0
    for idx, (px, py) in enumerate(points):
        subpaths.append(f"M {px:.1f} {py:.1f} L {px + stub_len:.1f} {py:.1f}")
        wire_len += stub_len
        label_w = max(28.0, len(net) * 6.2 + 10.0)
        bx = px + stub_len + 2.0
        svg.append(
            f'    <rect x="{bx:.1f}" y="{py - 8:.1f}" width="{label_w:.1f}" height="16" rx="3" '
            f'fill="#ecfeff" stroke="#0891b2" stroke-width="0.9"/>'
        )
        svg.append(
            f'    <text x="{bx + label_w / 2:.1f}" y="{py + 3:.1f}" text-anchor="middle" '
            f'font-size="9" font-weight="bold" fill="#0f766e">{escape(net)}</text>'
        )
        if idx == 0 and dc_val is not None:
            svg.append(
                f'    <text x="{bx + label_w + 6:.1f}" y="{py + 3:.1f}" '
                f'font-size="9" font-weight="bold" fill="#15803d">{dc_val:.2f}V</text>'
            )
    if subpaths:
        svg.insert(
            0,
            f'    <path d="{" ".join(subpaths)}" fill="none" stroke="{stroke}" '
            f'stroke-width="1.8" stroke-linecap="butt" stroke-linejoin="miter"/>',
        )
    return svg, wire_len, 0


def _route_net_orthogonal(
    net: str,
    points: list[tuple[float, float]],
    *,
    dc_val: float | None = None,
    obstacles: list[tuple[float, float, float, float]] | None = None,
) -> tuple[list[str], float, int, bool]:
    """Route a multi-terminal net as a single merged SVG path with confirmed-branch dots."""
    if not points:
        return [], 0.0, 0, False

    svg: list[str] = []
    wire_len = 0.0
    bends = 0
    stroke = "#0369a1"

    # Deduplicate nearly identical points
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
        return svg, 0.0, 0, False

    xs = [p[0] for p in uniq]
    ys = [p[1] for p in uniq]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max_x - min_x
    manhattan = span_x + (max_y - min_y)

    # Convert overly long cross-block routes into clean labeled local stubs
    if span_x > _DISTANT_SPAN_X or manhattan > _DISTANT_MANHATTAN:
        stub_svg, stub_len, stub_bends = _render_distant_stubs(net, uniq, stroke=stroke, dc_val=dc_val)
        return stub_svg, stub_len, stub_bends, True

    subpaths: list[str] = []
    junction_dots: list[tuple[float, float]] = []

    if len(uniq) == 2:
        (x1, y1), (x2, y2) = uniq
        if abs(x1 - x2) < 0.5 or abs(y1 - y2) < 0.5:
            subpaths.append(f"M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}")
            wire_len += abs(x2 - x1) + abs(y2 - y1)
            lx, ly = (x1 + x2) / 2, (y1 + y2) / 2
        else:
            subpaths.append(f"M {x1:.1f} {y1:.1f} L {x1:.1f} {y2:.1f} L {x2:.1f} {y2:.1f}")
            wire_len += abs(y2 - y1) + abs(x2 - x1)
            bends += 1
            lx, ly = (x1 + x2) / 2, y2
    else:
        sorted_ys = sorted(ys)
        trunk_y = _pick_clear_trunk_y(sorted_ys[len(sorted_ys) // 2], min_x, max_x, obstacles or [])
        subpaths.append(f"M {min_x:.1f} {trunk_y:.1f} L {max_x:.1f} {trunk_y:.1f}")
        wire_len += max_x - min_x

        for px, py in uniq:
            if abs(py - trunk_y) >= 0.5:
                subpaths.append(f"M {px:.1f} {py:.1f} L {px:.1f} {trunk_y:.1f}")
                wire_len += abs(py - trunk_y)
                bends += 1
                if min_x + 0.5 < px < max_x - 0.5:
                    junction_dots.append((px, trunk_y))
        lx, ly = (min_x + max_x) / 2, trunk_y

    svg.append(
        f'    <path d="{" ".join(subpaths)}" fill="none" stroke="{stroke}" '
        f'stroke-width="1.8" stroke-linecap="butt" stroke-linejoin="miter"/>'
    )
    for jx, jy in junction_dots:
        svg.append(f'    <circle cx="{jx:.1f}" cy="{jy:.1f}" r="3.2" fill="{stroke}"/>')

    # Net label & optional DC operating-point voltage badge
    svg.append(
        f'    <text x="{lx:.1f}" y="{ly - 6:.1f}" text-anchor="middle" font-size="9" fill="#0f766e">{escape(net)}</text>'
    )
    if dc_val is not None:
        svg.append(
            f'    <rect x="{lx - 22:.1f}" y="{ly + 4:.1f}" width="44" height="14" rx="3" fill="#dcfce7" stroke="#16a34a" stroke-width="0.9"/>'
        )
        svg.append(
            f'    <text x="{lx:.1f}" y="{ly + 14:.1f}" text-anchor="middle" font-size="9" font-weight="bold" fill="#15803d">{dc_val:.2f}V</text>'
        )

    return svg, wire_len, bends, False


def compile_schematic(
    module: Module,
    *,
    dc_op: Mapping[str, float] | None = None,
    instance_prefix: str = "",
) -> CompiledSchematic:
    """Compile a coordinate-free CktIR Module into a routed analog SVG schematic + metrics."""
    power_rails, ground_rails = classify_rails(module)
    all_rails = power_rails | ground_rails
    motifs = detect_motifs(module)

    placed_devs: dict[str, SymbolRender] = {}
    placed_insts: dict[str, SymbolRender] = {}
    placed_refs: set[str] = set()

    # 1. Place recognized analog core motifs with compact textbook pitches
    x_col_l = 200.0
    x_col_r = 390.0
    x_mid = (x_col_l + x_col_r) / 2.0
    next_free_x = 170.0

    diff_motifs = [m for m in motifs if m.kind == "diff_pair"]
    mirror_motifs = [m for m in motifs if m.kind == "current_mirror"]
    tail_motifs = [m for m in motifs if m.kind == "tail_source"]

    for stage_idx, dp in enumerate(diff_motifs):
        x_off = stage_idx * 360.0
        col_l = x_col_l + x_off
        col_r = x_col_r + x_off
        mid_x = x_mid + x_off
        d_left, d_right = module.devices[dp.devices[0]], module.devices[dp.devices[1]]
        if d_left.ref in placed_refs or d_right.ref in placed_refs:
            continue
        placed_devs[d_left.ref] = _render_device_symbol(d_left, col_l - 16.0, 305.0, flip_x=False)
        placed_devs[d_right.ref] = _render_device_symbol(d_right, col_r + 16.0, 305.0, flip_x=True)
        placed_refs.update((d_left.ref, d_right.ref))
        next_free_x = max(next_free_x, col_r + 160.0)

        # Place matching current-mirror load directly above this diff pair
        for cm in mirror_motifs:
            if len(cm.devices) >= 2 and cm.devices[0] not in placed_refs and cm.devices[1] not in placed_refs:
                m_l, m_r = module.devices[cm.devices[0]], module.devices[cm.devices[1]]
                placed_devs[m_l.ref] = _render_device_symbol(m_l, col_l + 16.0, 175.0, flip_x=True)
                placed_devs[m_r.ref] = _render_device_symbol(m_r, col_r - 16.0, 175.0, flip_x=False)
                placed_refs.update((m_l.ref, m_r.ref))
                break

        # Place tail current source centered below this diff pair
        for tm in tail_motifs:
            t_ref = tm.devices[0]
            if t_ref not in placed_refs and tm.nets.get("tail") == dp.nets.get("tail"):
                t_dev = module.devices[t_ref]
                tx = mid_x - 16.0 if t_dev.kind in ("nmos", "pmos") else mid_x
                placed_devs[t_ref] = _render_device_symbol(t_dev, tx, 435.0, flip_x=False)
                placed_refs.add(t_ref)
                break

    # 2. Place submodule instances in clean left-to-right column(s)
    inst_y = 210.0
    for inst in module.instances.values():
        ports_list = list(inst.pin_bindings.keys())
        placed_insts[inst.name] = draw_subckt_block(
            next_free_x,
            inst_y,
            name=inst.name,
            module_name=inst.module_name,
            ports=ports_list,
        )
        inst_y += 155.0
    if module.instances:
        next_free_x += 185.0

    # 3. Place remaining devices cleanly on a non-overlapping signal-flow grid
    remaining = [d for ref, d in module.devices.items() if ref not in placed_refs]
    col_step = 150.0
    row_step = 130.0
    max_per_col = 3
    for idx, dev in enumerate(remaining):
        col = idx // max_per_col
        row = idx % max_per_col
        cx = next_free_x + col * col_step
        cy = 180.0 + row * row_step
        is_horiz = dev.kind in ("res", "cap", "ind") and not any(n in all_rails for n in dev.pins.values())
        placed_devs[dev.ref] = _render_device_symbol(dev, cx, cy, flip_x=False, horizontal=is_horiz)
        placed_refs.add(dev.ref)

    # 4. Gather pin coordinates per net and emit local power/ground flags
    net_points: dict[str, list[tuple[float, float]]] = defaultdict(list)
    rail_flags_svg: list[str] = []

    for ref, sym in placed_devs.items():
        dev = module.devices[ref]
        for pin_name, (px, py) in sym.pins.items():
            net = dev.pins.get(pin_name)
            if not net:
                continue
            if net in power_rails:
                rail_flags_svg.append(draw_power_flag(px, py, net))
            elif net in ground_rails:
                rail_flags_svg.append(draw_ground_flag(px, py, net))
            else:
                net_points[net].append((px, py))

    for iname, sym in placed_insts.items():
        inst = module.instances[iname]
        for port_name, (px, py) in sym.pins.items():
            net = inst.pin_bindings.get(port_name)
            if not net:
                continue
            if net in power_rails:
                rail_flags_svg.append(draw_power_flag(px, py, net))
            elif net in ground_rails:
                rail_flags_svg.append(draw_ground_flag(px, py, net))
            else:
                net_points[net].append((px, py))

    # 5. Compute canvas bounds from all symbols
    all_bboxes = [s.bbox for s in placed_devs.values()] + [s.bbox for s in placed_insts.values()]
    max_x = max((b[2] for b in all_bboxes), default=500.0) + 120.0
    max_y = max((b[3] for b in all_bboxes), default=340.0) + 90.0
    width = max(680.0, max_x)
    height = max(340.0, max_y)

    # 6. Place directional port badges on left (inputs/bias) and right (outputs)
    port_badges_svg: list[str] = []
    for port in module.ports.values():
        if port.name in all_rails:
            continue
        pts = net_points.get(port.name, [])
        if not pts:
            continue
        avg_y = sum(p[1] for p in pts) / len(pts)
        if port.direction == "out":
            bx = width - 82.0
            port_badges_svg.append(draw_port_badge(bx, avg_y, port.name, side="right"))
            net_points[port.name].append((bx, avg_y))
        else:
            bx = 82.0
            port_badges_svg.append(draw_port_badge(bx, avg_y, port.name, side="left"))
            net_points[port.name].append((bx, avg_y))

    # 7. Route all non-rail nets orthogonally
    wires_svg: list[str] = ['  <g class="wires">']
    total_wire_len = 0.0
    total_bends = 0
    distant_stubs = 0
    dc_map: dict[str, float] = {}
    pref = instance_prefix.strip().lower().rstrip(".")
    pref_dot = f"{pref}." if pref else ""
    for k, v in (dc_op or {}).items():
        lk = k.lower()
        dc_map[lk] = v
        if pref_dot and lk.startswith(pref_dot):
            dc_map[lk[len(pref_dot) :]] = v
    for net in sorted(net_points):
        dc_val = dc_map.get(net.lower())
        w_lines, w_len, w_bends, is_stub = _route_net_orthogonal(
            net, net_points[net], dc_val=dc_val, obstacles=all_bboxes
        )
        wires_svg.extend(w_lines)
        total_wire_len += w_len
        total_bends += w_bends
        if is_stub:
            distant_stubs += 1
    wires_svg.append("  </g>")

    # 8. Compute quantitative layout quality metrics (overlaps, utilization, aspect ratio)
    overlaps = _count_overlaps(all_bboxes)
    utilization, aspect_ratio = _compute_compactness_metrics(all_bboxes)
    aspect_penalty = max(0.0, (aspect_ratio - 3.5) * 4.0)
    compact_bonus = 2.0 if 0.25 <= utilization <= 0.55 else 0.0
    score = max(
        0.0,
        min(
            100.0,
            100.0 - overlaps * 35.0 - total_bends * 1.2 - total_wire_len * 0.004 - aspect_penalty + compact_bonus,
        ),
    )
    metrics = LayoutMetrics(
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
    )

    # 9. Assemble complete SVG document
    motif_summary = ", ".join(sorted({m.kind for m in motifs})) or "general"
    subtitle = module.desc or f"CktIR v1.2 Analog Schematic ({motif_summary})"

    svg_lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{int(width)}" height="{int(height)}" '
        f'viewBox="0 0 {int(width)} {int(height)}" font-family="ui-monospace, Consolas, Menlo, monospace">',
        f'  <rect x="0" y="0" width="{int(width)}" height="{int(height)}" fill="#f8fafc" rx="10"/>',
        f'  <text x="24" y="34" font-size="18" font-weight="bold" fill="#0f172a">'
        f"{escape(module.name)} ({escape(module.kind)})</text>",
        f'  <text x="24" y="54" font-size="11" fill="#475569">{escape(subtitle)}</text>',
        f'  <text x="{int(width) - 24}" y="34" text-anchor="end" font-size="10" fill="#64748b">'
        f"motifs: {escape(motif_summary)} | util: {metrics.area_utilization:.0%} | score: {metrics.layout_score:.1f}</text>",
        *wires_svg,
        *rail_flags_svg,
        *port_badges_svg,
        *(sym.svg for sym in placed_devs.values()),
        *(sym.svg for sym in placed_insts.values()),
        "</svg>",
    ]
    return CompiledSchematic(svg="\n".join(svg_lines) + "\n", motifs=motifs, metrics=metrics)


def render_module_svg(
    module: Module,
    *,
    dc_op: Mapping[str, float] | None = None,
    instance_prefix: str = "",
) -> str:
    """Render a CktIR Module into a routed analog schematic SVG."""
    return compile_schematic(module, dc_op=dc_op, instance_prefix=instance_prefix).svg
