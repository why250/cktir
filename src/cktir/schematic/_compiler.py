"""Top-level schematic compilation pipeline and plugin dispatch."""
from __future__ import annotations

import inspect
import math
import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from html import escape
from typing import Any

from ..model import Module
from ..motifs import build_box_ir, classify_rails, detect_motifs, find_symmetry_safe_feedback_nets
from ..symbols import draw_ground_flag, draw_port_badge, draw_power_flag
from ._audit import ConnectivityAuditReport, _parse_svg_path_segments, audit_svg_connectivity
from ._metrics import (
    CompiledSchematic,
    LayoutMetrics,
    PlacementSolver,
    _compute_compactness_metrics,
    _count_overlaps,
    _ground_flag_bbox,
    _port_badge_bbox,
    _power_flag_bbox,
)
from ._placement import GridSlotPlacementSolver, HighsMilpPlacementSolver, SimulatedAnnealingPlacementSolver
from ._plugin import BuiltinSchematicCompiler, SchematicCompilerPlugin, get_schematic_compiler
from ._routing import _ASTAR_MAX_EXPANSIONS, _count_wire_crossings, _route_net_orthogonal, _segment_hits_box, _stagger_y


def _render_unified_power_rails(
    power_pins: dict[str, list[tuple[float, float]]], *,
    obstacles: list[tuple[float, float, float, float]] | None = None,
    other_pins: list[tuple[float, float]] | None = None,
    flag_bboxes: list[tuple[float, float, float, float]] | None = None, min_active_y: float | None = None,
) -> list[str]:
    """Render a shared horizontal power bus for unobstructed top pins; use local flags when obstructed."""
    lines: list[str] = []
    obs = obstacles or []
    opins = other_pins or []
    used_bars: list[tuple[float, float, float]] = []  # (min_x, max_x, rail_y)
    # Render the highest-fanout power domain first so it gets the primary top rail bar
    ordered_rails = sorted(power_pins.items(), key=lambda kv: (-len(set(kv[1])), kv[0]))
    for net, pts in ordered_rails:
        uniq = list(dict.fromkeys(pts))
        if len(uniq) >= 2:
            rail_y = min(p[1] for p in uniq) - 24.0
            if min_active_y is not None:
                rail_y = max(86.0, min(rail_y, min_active_y - 16.0))
            span_min = min(p[0] for p in uniq) - 18.0
            span_max = max(p[0] for p in uniq) + 18.0
            # Never overlap another power domain's horizontal bus (prevents multi-domain AVDD/DVDD shorts)
            if any(not (span_max < bmin - 8.0 or span_min > bmax + 8.0) for bmin, bmax, _by in used_bars):
                for px, py in uniq:
                    lines.append(draw_power_flag(px, py, net))
                    if flag_bboxes is not None:
                        flag_bboxes.append(_power_flag_bbox(px, py))
                continue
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
                used_bars.append((min_x, max_x, rail_y))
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


def _candidate_key(report: ConnectivityAuditReport, stubs: int, bends: int) -> tuple[int, int, int]:
    """Rank routing candidates strictly by connectivity violations first, then stubs and bends."""
    return (len(report.opens) + len(report.shorts) + len(report.floating_ports), stubs, bends)


def compile_schematic(
    module: Module, *, dc_op: Mapping[str, float] | None = None, instance_prefix: str = "",
    solver: PlacementSolver | str | None = None, max_stub_span_x: float | None = None,
    compiler: str | SchematicCompilerPlugin | None = None,
) -> CompiledSchematic:
    """Compile a CktIR Module into a clean routed SVG schematic with quality metrics."""
    if compiler is not None:
        is_builtin_name = isinstance(compiler, str) and compiler.strip().lower() in ("", "default", "builtin")
        if not is_builtin_name and not isinstance(compiler, BuiltinSchematicCompiler):
            plugin = get_schematic_compiler(compiler) if isinstance(compiler, str) else compiler
            if not isinstance(plugin, BuiltinSchematicCompiler):
                if isinstance(solver, str):
                    solver_name = solver
                elif isinstance(solver, SimulatedAnnealingPlacementSolver):
                    solver_name = "sa"
                elif solver is None:
                    solver_name = "default"
                else:
                    solver_name = "grid"
                kwargs: dict[str, Any] = {"dc_op": dc_op, "solver": solver_name}
                sig = inspect.signature(plugin.compile)
                has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                if has_varkw or "instance_prefix" in sig.parameters:
                    kwargs["instance_prefix"] = instance_prefix
                if has_varkw or "max_stub_span_x" in sig.parameters:
                    kwargs["max_stub_span_x"] = max_stub_span_x
                compiled = plugin.compile(module, **kwargs)
                audit = audit_svg_connectivity(compiled, module)
                merged_audited = tuple(dict.fromkeys((
                    *compiled.metrics.audited_metrics,
                    "connectivity_opens", "connectivity_shorts", "floating_ports",
                )))
                compiled.metrics = replace(
                    compiled.metrics, connectivity_opens=len(audit.opens), connectivity_shorts=len(audit.shorts),
                    floating_ports=len(audit.floating_ports), audited_metrics=merged_audited,
                )
                if not compiled.solver_used:
                    compiled.solver_used = solver_name or "default"
                return compiled

    if isinstance(solver, str):
        s_key = solver.strip().lower()
        if s_key == "sa":
            solver = SimulatedAnnealingPlacementSolver()
        elif s_key == "milp":
            solver = HighsMilpPlacementSolver()
        elif s_key in ("", "default", "grid"):
            solver = GridSlotPlacementSolver()
        else:
            raise ValueError(f"Unknown placement solver '{solver}'. Expected 'default', 'grid', 'sa', or 'milp'.")
    # P1: Rail classification
    power_rails, ground_rails = classify_rails(module)
    all_rails = power_rails | ground_rails

    # P2: Motif detection & Box IR construction
    motifs = detect_motifs(module)
    boxes = build_box_ir(module, motifs)

    # P3-P4: Three-lane partitioning & 2D slot placement
    active_solver = solver if solver is not None else GridSlotPlacementSolver()
    placement = active_solver.solve(module, motifs, boxes, power_rails, ground_rails)
    if isinstance(active_solver, (SimulatedAnnealingPlacementSolver, HighsMilpPlacementSolver)):
        solver_used = active_solver.last_solver_used or "grid"
        fallback_reason = active_solver.last_fallback_reason
    elif isinstance(active_solver, GridSlotPlacementSolver):
        solver_used = "grid"
        fallback_reason = ""
    else:
        solver_used = type(active_solver).__name__
        fallback_reason = ""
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
    all_pin_pts = [pt for sym in (*placed_devs.values(), *placed_insts.values()) for pt in sym.pins.values()]
    active_ys = [
        sym.bbox[1]
        for ref, sym in placed_devs.items()
        if module.devices[ref].kind in ("nmos", "pmos", "npn", "pnp")
    ]
    min_active_y = min(active_ys) if active_ys else None
    rail_flags_svg.extend(
        _render_unified_power_rails(
            power_pins, obstacles=all_bboxes, other_pins=all_pin_pts, flag_bboxes=flag_bboxes,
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

    def _run_routing_pass(net_order: list[str], hist_cost: Mapping[tuple[int, int], float] | None = None) -> tuple[
        list[str], float, int, list[str], list[tuple[float, float, float, float]], dict[tuple[int, int], int],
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
                net, net_pts_cur, dc_val=dc_val, obstacles=all_bboxes, occupancy=p_occ, used_labels=p_labels,
                prefer_outer_lane=(net in feedback_nets and len(net_pts_cur) >= 3), other_pins=other_pin_pts,
                prior_segs=p_prior, aux_obstacles=aux_obstacles, allow_distant_stubs=allow_stubs,
                min_stub_span_x=eff_stub_span, history_cost=hist_cost,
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
        history_cost: dict[tuple[int, int], float] = {cell: 3.0 * cnt for cell, cnt in occupancy.items() if cnt >= 1}
        stub_set = set(stubbed_nets)
        pass2_order = sorted(stubbed_nets, key=lambda n: (_net_hpwl(n), n)) + [
            n for n in ordered_nets if n not in stub_set
        ]
        p2 = _run_routing_pass(pass2_order, hist_cost=history_cost)
        p1_cross = _count_wire_crossings(all_segments, all_bboxes, aux_obstacles=aux_obstacles)
        p2_cross = _count_wire_crossings(p2[4], all_bboxes, aux_obstacles=aux_obstacles)
        if (len(p2[3]), p2_cross, p2[1]) < (len(stubbed_nets), p1_cross, total_wire_len):
            wires_svg, total_wire_len, total_bends, stubbed_nets, all_segments, occupancy, used_labels = p2

    # Pure geometric pin coordinate table (zero net metadata) for zero-trust audit
    pin_coords: dict[tuple[str, str], tuple[float, float]] = {}
    for ref, sym in placed_devs.items():
        for pname, coord in sym.pins.items():
            pin_coords[(ref, pname)] = coord
    for iname, sym in placed_insts.items():
        for pname, coord in sym.pins.items():
            pin_coords[(f"inst:{iname}", pname)] = coord

    def _finalize_pass(pass_tuple: tuple) -> tuple[CompiledSchematic, ConnectivityAuditReport]:
        w_svg, w_len, w_bends, s_nets, segs, _occ, u_labels = pass_tuple
        d_stubs = len(s_nets)
        ovl = _count_overlaps(all_bboxes)
        crs = _count_wire_crossings(segs, all_bboxes, aux_obstacles=aux_obstacles)
        lbl_col = _count_overlaps(u_labels)
        util, ar = _compute_compactness_metrics(all_bboxes)
        stub_pen = sum(1 for n in s_nets if not re.search(r"\d+$", n)) if len(module.instances) >= 2 else d_stubs
        r_edges = max(1, sum(max(1, len(pts) - 1) for pts in net_points.values()))
        sc = max(0.0, min(100.0, 100.0 - ovl * 35.0 - crs * 25.0 - lbl_col * 10.0 - stub_pen * 4.0 - (w_bends / r_edges) * 3.0 - (w_len / r_edges) * 0.008 - max(0.0, (ar - 3.5) * 4.0) + (2.0 if 0.25 <= util <= 0.55 else 0.0)))
        msum = ", ".join(sorted({m.kind for m in motifs})) or "general"
        sub = module.desc or f"CktIR Analog Schematic ({msum})"
        lines = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{int(width)}" height="{int(height)}" viewBox="0 0 {int(width)} {int(height)}" font-family="Inter, -apple-system, BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif">',
            f'  <rect x="0.5" y="0.5" width="{int(width) - 1}" height="{int(height) - 1}" fill="#ffffff" stroke="#e2e8f0" stroke-width="1" rx="10"/>',
            f'  <line x1="20" y1="68" x2="{int(width) - 20}" y2="68" stroke="#f1f5f9" stroke-width="1.2"/>',
            f'  <text x="24" y="34" font-size="17" font-weight="700" fill="#0f172a">{escape(module.name)} <tspan font-size="13" font-weight="500" fill="#64748b">({escape(module.kind)})</tspan></text>',
            f'  <text x="24" y="54" font-size="11.5" fill="#475569">{escape(sub)}</text>',
            f'  <text x="{int(width) - 24}" y="34" text-anchor="end" font-size="10.5" fill="#64748b">motifs: {escape(msum)} · util: {util:.0%} · score: {round(sc, 1):.1f}</text>',
            *w_svg, *rail_flags_svg, *port_badges_svg,
            *(sym.svg for sym in placed_devs.values()), *(sym.svg for sym in placed_insts.values()),
            "</svg>",
        ]
        cand = CompiledSchematic(
            svg="\n".join(lines) + "\n", motifs=motifs, boxes=boxes, pin_coords=pin_coords,
            solver_used=solver_used, fallback_reason=fallback_reason,
            metrics=LayoutMetrics(
                device_count=len(placed_devs), instance_count=len(placed_insts), motif_count=len(motifs),
                device_overlaps=ovl, total_wire_length=round(w_len, 1), wire_bends=w_bends,
                layout_score=round(sc, 1), area_utilization=util, aspect_ratio=ar,
                distant_net_stubs=d_stubs, wire_device_crossings=crs, label_collisions=lbl_col,
            ),
        )
        aud = audit_svg_connectivity(cand, module)
        cand.metrics = LayoutMetrics(
            device_count=len(placed_devs), instance_count=len(placed_insts), motif_count=len(motifs),
            device_overlaps=ovl, total_wire_length=round(w_len, 1), wire_bends=w_bends,
            layout_score=round(sc, 1), area_utilization=util, aspect_ratio=ar,
            distant_net_stubs=d_stubs, wire_device_crossings=crs, label_collisions=lbl_col,
            connectivity_opens=len(aud.opens), connectivity_shorts=len(aud.shorts),
            floating_ports=len(aud.floating_ports),
            audited_metrics=(
                'device_overlaps', 'wire_device_crossings', 'label_collisions',
                'connectivity_opens', 'connectivity_shorts', 'floating_ports',
            ),
        )
        return cand, aud

    best_comp, best_aud = _finalize_pass((wires_svg, total_wire_len, total_bends, stubbed_nets, all_segments, occupancy, used_labels))
    if not best_aud.passed:
        conflicted = set(best_aud.opens) | set(best_aud.floating_ports) | {n for pair in best_aud.shorts for n in pair}
        retry_order = [n for n in ordered_nets if n in conflicted] + [n for n in ordered_nets if n not in conflicted]
        retry_comp, retry_aud = _finalize_pass(_run_routing_pass(retry_order))
        best_key = _candidate_key(best_aud, best_comp.metrics.distant_net_stubs, best_comp.metrics.wire_bends)
        retry_key = _candidate_key(retry_aud, retry_comp.metrics.distant_net_stubs, retry_comp.metrics.wire_bends)
        if retry_aud.passed and retry_comp.metrics.hard_gates_passed and retry_key < best_key:
            best_comp, best_aud = retry_comp, retry_aud
        elif not best_aud.passed and retry_key < best_key:
            best_comp, best_aud = retry_comp, retry_aud
    return best_comp

def render_module_svg(
    module: Module, *, dc_op: Mapping[str, float] | None = None, instance_prefix: str = "",
    solver: PlacementSolver | str | None = None, compiler: str | SchematicCompilerPlugin | None = None,
) -> str:
    """Convenience wrapper returning only the rendered SVG string."""
    return compile_schematic(
        module, dc_op=dc_op, instance_prefix=instance_prefix, solver=solver, compiler=compiler,
    ).svg
