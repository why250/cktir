"""Topology-aware analog schematic SVG compiler for CktIR v0.3."""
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


def _route_net_orthogonal(
    net: str,
    points: list[tuple[float, float]],
    *,
    dc_val: float | None = None,
    obstacles: list[tuple[float, float, float, float]] | None = None,
) -> tuple[list[str], float, int]:
    """Route a multi-terminal net with orthogonal Manhattan segments and junction dots."""
    if not points:
        return [], 0.0, 0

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
        return svg, 0.0, 0

    if len(uniq) == 2:
        (x1, y1), (x2, y2) = uniq
        if abs(x1 - x2) < 0.5 or abs(y1 - y2) < 0.5:
            svg.append(f'    <line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="{stroke}" stroke-width="1.8"/>')
            wire_len += abs(x2 - x1) + abs(y2 - y1)
            lx, ly = (x1 + x2) / 2, (y1 + y2) / 2
        else:
            # Clean L-bend
            svg.append(
                f'    <polyline points="{x1:.1f},{y1:.1f} {x1:.1f},{y2:.1f} {x2:.1f},{y2:.1f}" '
                f'fill="none" stroke="{stroke}" stroke-width="1.8" stroke-linejoin="round"/>'
            )
            wire_len += abs(y2 - y1) + abs(x2 - x1)
            bends += 1
            lx, ly = (x1 + x2) / 2, y2
    else:
        # Trunk-and-branch orthogonal routing
        xs = [p[0] for p in uniq]
        ys = [p[1] for p in uniq]
        # Prefer horizontal trunk at median Y
        sorted_ys = sorted(ys)
        min_x, max_x = min(xs), max(xs)
        trunk_y = _pick_clear_trunk_y(sorted_ys[len(sorted_ys) // 2], min_x, max_x, obstacles or [])

        svg.append(
            f'    <line x1="{min_x:.1f}" y1="{trunk_y:.1f}" x2="{max_x:.1f}" y2="{trunk_y:.1f}" stroke="{stroke}" stroke-width="1.8"/>'
        )
        wire_len += max_x - min_x

        for px, py in uniq:
            if abs(py - trunk_y) >= 0.5:
                svg.append(
                    f'    <line x1="{px:.1f}" y1="{py:.1f}" x2="{px:.1f}" y2="{trunk_y:.1f}" stroke="{stroke}" stroke-width="1.8"/>'
                )
                wire_len += abs(py - trunk_y)
                bends += 1
                if min_x + 0.5 < px < max_x - 0.5:
                    svg.append(f'    <circle cx="{px:.1f}" cy="{trunk_y:.1f}" r="3.2" fill="{stroke}"/>')
        lx, ly = (min_x + max_x) / 2, trunk_y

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

    return svg, wire_len, bends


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

    # 1. Place recognized analog core motifs symmetrically (diff_pair + current_mirror + tail_source)
    x_col_l = 220.0
    x_col_r = 460.0
    x_mid = (x_col_l + x_col_r) / 2.0
    next_free_x = 180.0

    diff_motifs = [m for m in motifs if m.kind == "diff_pair"]
    mirror_motifs = [m for m in motifs if m.kind == "current_mirror"]
    tail_motifs = [m for m in motifs if m.kind == "tail_source"]

    for stage_idx, dp in enumerate(diff_motifs):
        x_off = stage_idx * 440.0
        col_l = x_col_l + x_off
        col_r = x_col_r + x_off
        mid_x = x_mid + x_off
        d_left, d_right = module.devices[dp.devices[0]], module.devices[dp.devices[1]]
        if d_left.ref in placed_refs or d_right.ref in placed_refs:
            continue
        placed_devs[d_left.ref] = _render_device_symbol(d_left, col_l - 16.0, 320.0, flip_x=False)
        placed_devs[d_right.ref] = _render_device_symbol(d_right, col_r + 16.0, 320.0, flip_x=True)
        placed_refs.update((d_left.ref, d_right.ref))
        next_free_x = max(next_free_x, col_r + 180.0)

        # Place matching current-mirror load directly above this diff pair
        for cm in mirror_motifs:
            if len(cm.devices) >= 2 and cm.devices[0] not in placed_refs and cm.devices[1] not in placed_refs:
                m_l, m_r = module.devices[cm.devices[0]], module.devices[cm.devices[1]]
                placed_devs[m_l.ref] = _render_device_symbol(m_l, col_l + 16.0, 170.0, flip_x=True)
                placed_devs[m_r.ref] = _render_device_symbol(m_r, col_r - 16.0, 170.0, flip_x=False)
                placed_refs.update((m_l.ref, m_r.ref))
                break

        # Place tail current source centered below this diff pair
        for tm in tail_motifs:
            t_ref = tm.devices[0]
            if t_ref not in placed_refs and tm.nets.get("tail") == dp.nets.get("tail"):
                t_dev = module.devices[t_ref]
                tx = mid_x - 16.0 if t_dev.kind in ("nmos", "pmos") else mid_x
                placed_devs[t_ref] = _render_device_symbol(t_dev, tx, 465.0, flip_x=False)
                placed_refs.add(t_ref)
                break

    # 2. Place submodule instances in clean left-to-right column(s)
    inst_y = 220.0
    for inst in module.instances.values():
        ports_list = list(inst.pin_bindings.keys())
        placed_insts[inst.name] = draw_subckt_block(
            next_free_x,
            inst_y,
            name=inst.name,
            module_name=inst.module_name,
            ports=ports_list,
        )
        inst_y += 170.0
    if module.instances:
        next_free_x += 200.0

    # 3. Place remaining devices cleanly on a non-overlapping signal-flow grid
    remaining = [d for ref, d in module.devices.items() if ref not in placed_refs]
    col_step = 170.0
    row_step = 145.0
    max_per_col = 3
    for idx, dev in enumerate(remaining):
        col = idx // max_per_col
        row = idx % max_per_col
        cx = next_free_x + col * col_step
        cy = 185.0 + row * row_step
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
    max_x = max((b[2] for b in all_bboxes), default=520.0) + 120.0
    max_y = max((b[3] for b in all_bboxes), default=360.0) + 90.0
    width = max(720.0, max_x)
    height = max(360.0, max_y)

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
        w_lines, w_len, w_bends = _route_net_orthogonal(
            net, net_points[net], dc_val=dc_val, obstacles=all_bboxes
        )
        wires_svg.extend(w_lines)
        total_wire_len += w_len
        total_bends += w_bends
    wires_svg.append("  </g>")

    # 8. Compute quantitative layout quality metrics
    overlaps = _count_overlaps(all_bboxes)
    score = max(0.0, min(100.0, 100.0 - overlaps * 35.0 - total_bends * 1.2 - total_wire_len * 0.004))
    metrics = LayoutMetrics(
        device_count=len(placed_devs),
        instance_count=len(placed_insts),
        motif_count=len(motifs),
        device_overlaps=overlaps,
        total_wire_length=round(total_wire_len, 1),
        wire_bends=total_bends,
        layout_score=round(score, 1),
    )

    # 9. Assemble complete SVG document
    motif_summary = ", ".join(sorted({m.kind for m in motifs})) or "general"
    subtitle = module.desc or f"CktIR v0.3 Analog Schematic ({motif_summary})"

    svg_lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{int(width)}" height="{int(height)}" '
        f'viewBox="0 0 {int(width)} {int(height)}" font-family="ui-monospace, Consolas, Menlo, monospace">',
        f'  <rect x="0" y="0" width="{int(width)}" height="{int(height)}" fill="#f8fafc" rx="10"/>',
        f'  <text x="24" y="34" font-size="18" font-weight="bold" fill="#0f172a">'
        f"{escape(module.name)} ({escape(module.kind)})</text>",
        f'  <text x="24" y="54" font-size="11" fill="#475569">{escape(subtitle)}</text>',
        f'  <text x="{int(width) - 24}" y="34" text-anchor="end" font-size="10" fill="#64748b">'
        f"motifs: {escape(motif_summary)} | score: {metrics.layout_score:.1f}</text>",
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
