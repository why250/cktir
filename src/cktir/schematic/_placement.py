"""DC-potential stratification, GridSlotPlacementSolver, and SimulatedAnnealingPlacementSolver."""
from __future__ import annotations

import math
import random
from collections import defaultdict

from ..model import Device, Module
from ..motifs import (
    Motif,
    SchematicBox,
)
from ..symbols import (
    SymbolRender,
    draw_bjt,
    draw_mosfet,
    draw_subckt_block,
    draw_two_terminal,
)
from ._metrics import PlacementResult, _bboxes_overlap
from ._routing import _channel_axis_dx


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
        col_step = 145.0
        if not placed_refs and len(remaining) >= 6 and len(used_rows) == 1:
            max_cols = max(4, math.ceil(math.sqrt(len(remaining) * 1.5)))
            base_y = row_ys[1]
            for idx, dev in enumerate(remaining):
                r_band, c_band = divmod(idx, max_cols)
                cx = next_free_x + c_band * col_step
                cy = base_y + r_band * 135.0
                is_horiz = dev.kind in ("res", "cap", "ind") and not any(n in all_rails for n in dev.pins.values())
                _commit_dev(dev, cx, cy, flip_x=False, horizontal=is_horiz)
        else:
            row_next_x: dict[int, float] = {0: next_free_x, 1: next_free_x, 2: next_free_x}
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


class HighsMilpPlacementSolver:
    """Optional HiGHS MILP slot-assignment solver (`pip install cktir[milp]`) with stdlib SA fallback."""

    def __init__(self, *, time_limit_s: float = 2.0) -> None:
        self.time_limit_s = time_limit_s

    def solve(
        self,
        module: Module,
        motifs: list[Motif],
        boxes: list[SchematicBox],
        power_rails: set[str],
        ground_rails: set[str],
    ) -> PlacementResult:
        base = GridSlotPlacementSolver().solve(module, motifs, boxes, power_rails, ground_rails)
        try:
            import highspy  # type: ignore[import-not-found]
        except ImportError:
            return SimulatedAnnealingPlacementSolver(iterations=80).solve(
                module, motifs, boxes, power_rails, ground_rails
            )

        all_rails = power_rails | ground_rails
        motif_refs = {ref for m in motifs for ref in m.devices}
        swappable_groups: dict[str, list[str]] = defaultdict(list)
        for ref, dev in module.devices.items():
            if ref not in motif_refs and ref in base.placed_devs:
                swappable_groups[dev.kind].append(ref)
        groups = [refs for refs in swappable_groups.values() if len(refs) >= 2]
        if not groups:
            return base

        # Solve per-group slot assignment MILP minimizing anchor-weighted Manhattan wirelength
        new_devs = dict(base.placed_devs)
        for grp in groups:
            n = len(grp)
            slots = []
            for ref in grp:
                sym = new_devs[ref]
                cx = (sym.bbox[0] + sym.bbox[2]) / 2.0
                cy = (sym.bbox[1] + sym.bbox[3]) / 2.0
                horiz = (sym.bbox[2] - sym.bbox[0]) > (sym.bbox[3] - sym.bbox[1])
                slots.append((cx, cy, horiz))
            # Estimate fixed anchor centroid per device from non-group neighbors
            anchors: list[tuple[float, float] | None] = []
            grp_set = set(grp)
            for ref in grp:
                dev = module.devices[ref]
                pts: list[tuple[float, float]] = []
                for net in dev.pins.values():
                    if not net or net in all_rails:
                        continue
                    for oref, osym in new_devs.items():
                        if oref not in grp_set and net in module.devices[oref].pins.values():
                            pts.append(((osym.bbox[0] + osym.bbox[2]) / 2.0, (osym.bbox[1] + osym.bbox[3]) / 2.0))
                anchors.append((sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)) if pts else None)

            h = highspy.Highs()
            h.setOptionValue("output_flag", False)
            h.setOptionValue("time_limit", float(self.time_limit_s))
            x_vars = [[h.addBinary() for _j in range(n)] for _i in range(n)]
            for i in range(n):
                h.addConstr(sum(x_vars[i][j] for j in range(n)) == 1)
                h.addConstr(sum(x_vars[j][i] for j in range(n)) == 1)
            obj = 0
            for i in range(n):
                anc = anchors[i]
                if anc is None:
                    continue
                for j in range(n):
                    cost = abs(slots[j][0] - anc[0]) + abs(slots[j][1] - anc[1])
                    obj = obj + cost * x_vars[i][j]
            h.minimize(obj)
            vals = h.getSolution().col_value
            if vals:
                for i, ref in enumerate(grp):
                    best_j = max(range(n), key=lambda j: vals[i * n + j])
                    cx, cy, horiz = slots[best_j]
                    new_devs[ref] = _render_device_symbol(module.devices[ref], cx, cy, horizontal=horiz)

        return PlacementResult(
            placed_devs=new_devs,
            placed_insts=base.placed_insts,
            local_right_ports=base.local_right_ports,
            local_left_ports=base.local_left_ports,
            box_internal_svg=base.box_internal_svg,
        )
