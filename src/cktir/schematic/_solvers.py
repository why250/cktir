"""Simulated-annealing and HiGHS MILP placement solvers over GridSlotPlacementSolver."""
from __future__ import annotations

import math
import random
from collections import defaultdict

from ..model import Module
from ..motifs import Motif, SchematicBox
from ..symbols import SymbolRender
from ._placement import GridSlotPlacementSolver, PlacementResult, _render_device_symbol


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
