"""D4 zero-jog Xschem schematic backend and cross-EDA SVS roundtrip verifier."""
from __future__ import annotations

from pathlib import Path

from .backend import SpiceBackend
from .model import Design, Device, Module
from .motifs import classify_rails, detect_motifs
from .svs import SvsResult, check_svs

D4_ORIENTS: tuple[str, ...] = ("R0", "R90", "R180", "R270", "MX", "MY", "MXR90", "MYR90")


def apply_d4(dx: float, dy: float, orient: str) -> tuple[float, float]:
    """Apply a dihedral D4 orientation transform to a local pin offset (dx, dy)."""
    o = orient.upper()
    if o == "R0":
        return (dx, dy)
    if o == "R90":
        return (-dy, dx)
    if o == "R180":
        return (-dx, -dy)
    if o == "R270":
        return (dy, -dx)
    if o == "MY":
        return (-dx, dy)
    if o == "MX":
        return (dx, -dy)
    if o == "MYR90":
        return (-dy, -dx)
    if o == "MXR90":
        return (dy, dx)
    raise ValueError(f"Unsupported D4 orientation '{orient}'. Expected one of {D4_ORIENTS}.")


def _snap_grid(val: float, grid_step: float) -> float:
    return round(round(val / grid_step) * grid_step, 4)


def solve_d4_zero_jog_origin(
    pin_offsets: dict[str, tuple[float, float]], target_anchors: dict[str, tuple[float, float]], *,
    grid_step: float = 20.0, allowed_orients: tuple[str, ...] = ("R0", "MY"),
) -> tuple[str, float, float, float]:
    """Solve (orient, origin_x, origin_y, total_error) on a legal EDA grid with D4 orientation constraints."""
    best: tuple[float, str, float, float] | None = None
    common = [p for p in target_anchors if p in pin_offsets]
    for orient in allowed_orients:
        t_offsets = {p: apply_d4(pin_offsets[p][0], pin_offsets[p][1], orient) for p in pin_offsets}
        if common:
            ox_raw = sum(target_anchors[p][0] - t_offsets[p][0] for p in common) / len(common)
            oy_raw = sum(target_anchors[p][1] - t_offsets[p][1] for p in common) / len(common)
        else:
            ox_raw, oy_raw = 0.0, 0.0
        ox = _snap_grid(ox_raw, grid_step)
        oy = _snap_grid(oy_raw, grid_step)
        err = sum(
            abs((ox + t_offsets[p][0]) - target_anchors[p][0])
            + abs((oy + t_offsets[p][1]) - target_anchors[p][1])
            for p in common
        )
        cand = (err, orient, ox, oy)
        if best is None or cand[0] < best[0]:
            best = cand
    assert best is not None
    return best[1], best[2], best[3], round(best[0], 4)


def _build_neighbor_target_anchors(
    dev: Device, placed_pins: dict[str, tuple[float, float]], net_to_pins: dict[str, list[tuple[float, float]]], *,
    ignore_nets: set[str] | frozenset[str] = frozenset(),
) -> dict[str, tuple[float, float]]:
    """Build per-pin target anchor coordinates from already-placed neighboring pins on shared nets."""
    anchors: dict[str, tuple[float, float]] = {}
    for pin_name, net in dev.pins.items():
        if pin_name in placed_pins:
            anchors[pin_name] = placed_pins[pin_name]
            continue
        qualified = f"{dev.ref}.{pin_name}"
        if qualified in placed_pins:
            anchors[pin_name] = placed_pins[qualified]
            continue
        if net in ignore_nets:
            continue
        pts = net_to_pins.get(net)
        if pts:
            ax = sum(pt[0] for pt in pts) / len(pts)
            ay = sum(pt[1] for pt in pts) / len(pts)
            anchors[pin_name] = (ax, ay)
    return anchors


def _place_with_d4_anchors(
    offsets: dict[str, tuple[float, float]], anchors: dict[str, tuple[float, float]], base_x: float, base_y: float,
    placed_origins: list[tuple[float, float]], *, grid_step: float, allowed_orients: tuple[str, ...],
    min_sep_x: float, min_sep_y: float, max_pull: float,
) -> tuple[str, float, float, float]:
    """Solve D4 orientation & origin using neighbor anchors while preventing symbol overlap."""
    base_ox = _snap_grid(base_x, grid_step)
    base_oy = _snap_grid(base_y, grid_step)
    def _clear(cx: float, cy: float) -> bool:
        return all(abs(cx - px) >= min_sep_x - 1e-4 or abs(cy - py) >= min_sep_y - 1e-4 for px, py in placed_origins)

    if not anchors:
        if _clear(base_ox, base_oy):
            return allowed_orients[0], base_ox, base_oy, 0.0
        for step in range(1, 20):
            for dy in (step * min_sep_y, -step * min_sep_y):
                if _clear(base_ox, base_oy + dy):
                    return allowed_orients[0], base_ox, base_oy + dy, 0.0
        return allowed_orients[0], base_ox, base_oy, 0.0

    orient, ox_sol, oy_sol, err = solve_d4_zero_jog_origin(
        offsets, anchors, grid_step=grid_step, allowed_orients=allowed_orients,
    )
    if (abs(ox_sol - base_ox) <= max_pull and abs(oy_sol - base_oy) <= max_pull and _clear(ox_sol, oy_sol)):
        return orient, ox_sol, oy_sol, err

    candidates = (
        [(ox_sol, base_oy), (base_ox, oy_sol)]
        if abs(base_oy - oy_sol) >= abs(base_ox - ox_sol)
        else [(base_ox, oy_sol), (ox_sol, base_oy)]
    )
    for cx, cy in [*candidates, (base_ox, base_oy)]:
        if _clear(cx, cy):
            return orient, cx, cy, err
    for step in range(1, 20):
        for dy in (step * min_sep_y, -step * min_sep_y):
            if _clear(base_ox, base_oy + dy):
                return orient, base_ox, base_oy + dy, err
    return orient, base_ox, base_oy, err


_XSCHEM_D4_ROT_MIR: dict[str, tuple[int, int]] = {
    "R0": (0, 0), "R90": (1, 0), "R180": (2, 0), "R270": (3, 0), "MY": (0, 1), "MX": (2, 1), "MYR90": (1, 1),
    "MXR90": (3, 1),
}


_PORT_SYMS: dict[str, str] = {"in": "devices/ipin.sym", "out": "devices/opin.sym", "inout": "devices/iopin.sym"}
_ALL_PORT_SYMS: frozenset[str] = frozenset({"devices/lab_pin.sym", *_PORT_SYMS.values()})


class XschemBackend:
    """Open-source Xschem (.sch) schematic and companion SPICE (.spice) materializer using D4 grid alignment."""

    name = "xschem"

    _SYM_MAP: dict[str, str] = {
        "nmos": "devices/nmos4.sym", "pmos": "devices/pmos4.sym", "res": "devices/res.sym", "cap": "devices/capa.sym",
        "ind": "devices/ind.sym", "diode": "devices/diode.sym", "npn": "devices/npn.sym", "pnp": "devices/pnp.sym",
        "vsrc": "devices/vsource.sym", "isrc": "devices/isource.sym",
    }

    _PIN_OFFSETS: dict[str, dict[str, tuple[float, float]]] = {
        "devices/nmos4.sym": {"D": (20.0, -30.0), "G": (-20.0, 0.0), "S": (20.0, 30.0), "B": (20.0, 0.0)},
        "devices/pmos4.sym": {"S": (20.0, -30.0), "G": (-20.0, 0.0), "D": (20.0, 30.0), "B": (20.0, 0.0)},
        "devices/res.sym": {"P": (0.0, -30.0), "N": (0.0, 30.0)},
        "devices/capa.sym": {"P": (0.0, -30.0), "N": (0.0, 30.0)},
        "devices/ind.sym": {"P": (0.0, -30.0), "N": (0.0, 30.0)},
        "devices/diode.sym": {"A": (0.0, -30.0), "K": (0.0, 30.0)},
        "devices/npn.sym": {"C": (20.0, -30.0), "B": (-20.0, 0.0), "E": (20.0, 30.0)},
        "devices/pnp.sym": {"E": (20.0, -30.0), "B": (-20.0, 0.0), "C": (20.0, 30.0)},
        "devices/vsource.sym": {"P": (0.0, -30.0), "N": (0.0, 30.0)},
        "devices/isource.sym": {"P": (0.0, -30.0), "N": (0.0, 30.0)},
    }

    def emit_netlist(self, design: Design) -> str:
        return SpiceBackend().emit_netlist(design)

    def render_xschem_sch(self, mod: Module) -> str:
        from .backends_eda import _compute_grid_positions

        pos = _compute_grid_positions(mod)
        motifs = detect_motifs(mod)
        power, ground = classify_rails(mod)
        all_rails = power | ground
        port_dirs = {pname: p.direction for pname, p in mod.ports.items()}
        port_names = set(port_dirs)
        mirror_right_refs = {m.devices[1] for m in motifs if m.kind == "diff_pair" and len(m.devices) == 2}
        mirror_left_refs = {m.devices[0] for m in motifs if m.kind == "current_mirror" and len(m.devices) >= 2}

        lines = ["v {xschem version=3.4.5 file_version=1.2}", "G {}", "K {}", "V {}", "S {}", "E {}"]
        net_pins: dict[str, list[tuple[int, int]]] = {}
        net_pins_f: dict[str, list[tuple[float, float]]] = {}
        all_pin_coords: dict[tuple[int, int], set[str]] = {}
        placed_origins: list[tuple[float, float]] = []
        placed_pins: dict[str, tuple[float, float]] = {}
        placed_port_pts: set[tuple[int, int]] = set()
        emitted_ports: set[str] = set()
        emitted_h: list[tuple[int, int, int, str]] = []
        emitted_v: list[tuple[int, int, int, str]] = []
        wire_pts: dict[tuple[int, int], set[str]] = {}
        x_dev_offset = 240 if mod.instances else 0

        def _emit_pin_sym(px: int, py: int, name: str, net: str) -> None:
            if (px, py) in placed_port_pts:
                return
            placed_port_pts.add((px, py))
            if net in port_names and net not in emitted_ports:
                emitted_ports.add(net)
                psym = _PORT_SYMS.get(port_dirs.get(net, ""), "devices/iopin.sym")
            else:
                psym = "devices/lab_pin.sym"
            lines.append(f"C {{{psym}}} {px} {py} 0 0 {{name={name} lab={net}}}")

        inst_y = 120
        for inst in mod.instances.values():
            lines.append(f"C {{{inst.module_name}.sym}} 120 {inst_y} 0 0 {{name={inst.name}}}")
            placed_origins.append((120.0, float(inst_y)))
            for p_idx, (pname, net) in enumerate(inst.pin_bindings.items()):
                px, py = 200, inst_y + p_idx * 40
                _emit_pin_sym(px, py, f"p_{inst.name}_{pname}", net)
                all_pin_coords.setdefault((px, py), set()).add(net)
                if net not in all_rails:
                    net_pins.setdefault(net, []).append((px, py))
                    net_pins_f.setdefault(net, []).append((float(px), float(py)))
            inst_y += max(160, len(inst.pin_bindings) * 40 + 60)

        for ref, dev in mod.devices.items():
            col, row = pos[ref]
            sym = self._SYM_MAP.get(dev.kind, "devices/res.sym")
            offsets = self._PIN_OFFSETS.get(sym, {"P": (0.0, -30.0), "N": (0.0, 30.0)})
            target_x = 160.0 + x_dev_offset + col * 180.0
            target_y = 120.0 + row * 160.0

            if ref in (mirror_right_refs | mirror_left_refs):
                allowed: tuple[str, ...] = ("MY",)
            elif dev.kind in ("res", "cap", "ind", "diode"):
                allowed = ("R0", "R90", "R180", "R270")
            else:
                allowed = ("R0", "MY")

            anchors = _build_neighbor_target_anchors(dev, placed_pins, net_pins_f, ignore_nets=all_rails)
            orient, ox, oy, _err = _place_with_d4_anchors(
                offsets, anchors, target_x, target_y, placed_origins, grid_step=20.0, allowed_orients=allowed,
                min_sep_x=80.0, min_sep_y=100.0, max_pull=220.0,
            )
            for pn, net in dev.pins.items():
                if pn in offsets:
                    ddx, ddy = apply_d4(offsets[pn][0], offsets[pn][1], orient)
                    pt = (int(round(ox + ddx)), int(round(oy + ddy)))
                    if pt in all_pin_coords and net not in all_pin_coords[pt]:
                        ox, oy = _snap_grid(target_x, 20.0), _snap_grid(target_y, 20.0)
                        break
            placed_origins.append((ox, oy))
            rot, mir = _XSCHEM_D4_ROT_MIR.get(orient, (0, 0))
            def _rp(v: str) -> str:
                return mod.params[v[1:-1]] if (v.startswith("{") and v.endswith("}") and v[1:-1] in mod.params) else v
            attrs = [f"name={ref}"]
            if dev.kind in ("nmos", "pmos"):
                md = _rp(dev.params.get("md", dev.kind))
                attrs += [f"model={md}", f"w={_rp(dev.params.get('w', '1u'))}", f"l={_rp(dev.params.get('l', '180n'))}", f"m={_rp(dev.params.get('m', '1'))}"]
            elif dev.kind in ("npn", "pnp", "diode"):
                md = _rp(dev.params.get("md", dev.kind))
                attrs.append(f"model={md}")
                if "area" in dev.params:
                    attrs.append(f"area={_rp(dev.params['area'])}")
                elif dev.kind == "pnp":
                    attrs.append('format="@spiceprefix@name @pinlist @model m=@m"')
                elif dev.kind == "npn":
                    attrs.append('format="@name @pinlist @model m=@m"')
                else:
                    attrs.append('format="@name @pinlist @model"')
                if dev.kind in ("npn", "pnp") and "m" in dev.params:
                    attrs.append(f"m={_rp(dev.params['m'])}")
            else:
                if dev.value:
                    attrs.append(f"value={_rp(dev.value)}")
                if "m" in dev.params and _rp(dev.params["m"]) != "1":
                    attrs.append(f"m={_rp(dev.params['m'])}")
            lines.append(f"C {{{sym}}} {int(round(ox))} {int(round(oy))} {rot} {mir} {{{' '.join(attrs)}}}")

            for pin_name, net in dev.pins.items():
                if pin_name not in offsets:
                    continue
                dx, dy = apply_d4(offsets[pin_name][0], offsets[pin_name][1], orient)
                px, py = int(round(ox + dx)), int(round(oy + dy))
                all_pin_coords.setdefault((px, py), set()).add(net)
                if net in all_rails or net in port_names:
                    _emit_pin_sym(px, py, f"l_{ref}_{pin_name}", net)
                if net not in all_rails:
                    net_pins.setdefault(net, []).append((px, py))
                    net_pins_f.setdefault(net, []).append((float(px), float(py)))

        def _seg_hits_other_pin(x1: int, y1: int, x2: int, y2: int, net: str) -> bool:
            if x1 == x2:
                lo_y, hi_y = min(y1, y2), max(y1, y2)
                if any(px == x1 and lo_y <= py <= hi_y and any(p != net for p in pnets) for pts_d in (all_pin_coords, wire_pts) for (px, py), pnets in pts_d.items()):
                    return True
                if any(vx == x1 and max(lo_y, vlo) <= min(hi_y, vhi) and vnet != net for vx, vlo, vhi, vnet in emitted_v):
                    return True
                return any(hnet != net and hlo <= x1 <= hhi and hy in (lo_y, hi_y) for hy, hlo, hhi, hnet in emitted_h)
            if y1 == y2:
                lo_x, hi_x = min(x1, x2), max(x1, x2)
                if any(py == y1 and lo_x <= px <= hi_x and any(p != net for p in pnets) for pts_d in (all_pin_coords, wire_pts) for (px, py), pnets in pts_d.items()):
                    return True
                if any(hy == y1 and max(lo_x, hlo) <= min(hi_x, hhi) and hnet != net for hy, hlo, hhi, hnet in emitted_h):
                    return True
                return any(vnet != net and vlo <= y1 <= vhi and vx in (lo_x, hi_x) for vx, vlo, vhi, vnet in emitted_v)
            return False

        def _pt_hits_other_net(x: int, y: int, net: str) -> bool:
            return _seg_hits_other_pin(x, y, x, y, net)

        def _emit_wire(x1: int, y1: int, x2: int, y2: int, net: str) -> None:
            if x1 == x2 and y1 == y2:
                return
            wire_pts.setdefault((x1, y1), set()).add(net)
            wire_pts.setdefault((x2, y2), set()).add(net)
            if x1 == x2:
                emitted_v.append((x1, min(y1, y2), max(y1, y2), net))
            elif y1 == y2:
                emitted_h.append((y1, min(x1, x2), max(x1, x2), net))
            lines.append(f"N {x1} {y1} {x2} {y2} {{lab={net}}}")

        def _plan_drop_to_trunk(px: int, py: int, ty: int, net: str) -> tuple[int, list[tuple[int, int, int, int]]] | None:
            if py == ty:
                return None if _pt_hits_other_net(px, ty, net) else (px, [])
            if not _seg_hits_other_pin(px, py, px, ty, net):
                return (px, [(px, py, px, ty)])
            for k in range(1, 20):
                for dx in (20 * k, -20 * k):
                    nx = px + dx
                    if not _seg_hits_other_pin(px, py, nx, py, net) and not _seg_hits_other_pin(nx, py, nx, ty, net):
                        return (nx, [(px, py, nx, py), (nx, py, nx, ty)])
            return None

        def _route_trunk_and_drops(uniq: list[tuple[int, int]], base_ty: int, net: str) -> bool:
            best_plan: tuple[int, int, int, int, int, list[tuple[int, int, int, int]]] | None = None
            for k in range(60):
                offsets_y = (0,) if k == 0 else (20 * k, -20 * k)
                for dy in offsets_y:
                    ty = base_ty + dy
                    land_xs: list[int] = []
                    all_segs: list[tuple[int, int, int, int]] = []
                    jogs = 0
                    ok = True
                    for px, py in uniq:
                        planned = _plan_drop_to_trunk(px, py, ty, net)
                        if planned is None:
                            ok = False
                            break
                        lx, segs = planned
                        land_xs.append(lx)
                        if len(segs) > 1:
                            jogs += 1
                        all_segs.extend(segs)
                    if not ok:
                        continue
                    tlo, thi = min(land_xs), max(land_xs)
                    if _seg_hits_other_pin(tlo, ty, thi, ty, net):
                        continue
                    score = (jogs, abs(dy))
                    if jogs == 0:
                        _emit_wire(tlo, ty, thi, ty, net)
                        for ax, ay, bx, by in all_segs:
                            _emit_wire(ax, ay, bx, by, net)
                        return True
                    if best_plan is None or score < (best_plan[0], best_plan[1]):
                        best_plan = (jogs, abs(dy), ty, tlo, thi, all_segs)
            if best_plan is not None:
                _, _, ty, tlo, thi, all_segs = best_plan
                _emit_wire(tlo, ty, thi, ty, net)
                for ax, ay, bx, by in all_segs:
                    _emit_wire(ax, ay, bx, by, net)
                return True
            return False

        for net, pts in sorted(net_pins.items()):
            uniq = list(dict.fromkeys(pts))
            if not uniq:
                continue
            if len(uniq) == 1:
                # Single coordinate (either 1-pin stub or exact D4 zero-jog abutment); ensure labeled if not already a port
                if net not in port_names and len(pts) == 1:
                    px, py = uniq[0]
                    _emit_pin_sym(px, py, f"l_stub_{net}", net)
                continue

            if len(uniq) == 2:
                (x1, y1), (x2, y2) = uniq
                if (x1 == x2 or y1 == y2) and not _seg_hits_other_pin(x1, y1, x2, y2, net):
                    _emit_wire(x1, y1, x2, y2, net)
                    continue
                for cx, cy in ((x1, y2), (x2, y1)) if y1 != y2 else ():
                    if not _seg_hits_other_pin(x1, y1, cx, cy, net) and not _seg_hits_other_pin(cx, cy, x2, y2, net):
                        _emit_wire(x1, y1, cx, cy, net)
                        _emit_wire(cx, cy, x2, y2, net)
                        break
                else:
                    if not _route_trunk_and_drops(uniq, y1 + (20 if y1 == y2 else 0), net):
                        for idx_p, (px, py) in enumerate(uniq):
                            _emit_pin_sym(px, py, f"l_route_{net}_{idx_p}", net)
            else:
                ys = sorted(pt[1] for pt in uniq)
                base_ty = int(_snap_grid(float(ys[len(ys) // 2]), 20.0))
                if not _route_trunk_and_drops(uniq, base_ty, net):
                    for idx_p, (px, py) in enumerate(uniq):
                        _emit_pin_sym(px, py, f"l_route_{net}_{idx_p}", net)

        return "\n".join(lines) + "\n"

    def materialize(self, design: Design, out_dir: Path) -> list[Path]:
        if not design.ok:
            raise ValueError("Cannot materialize Xschem files for invalid design.")
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        sp_path = out_dir / f"{design.root.name}.spice"
        sp_path.write_text(self.emit_netlist(design), encoding="utf-8")
        written.append(sp_path)
        for mod in design.modules.values():
            sch_path = out_dir / f"{mod.name}.sch"
            sch_path.write_text(self.render_xschem_sch(mod), encoding="utf-8")
            written.append(sch_path)
        return written


def verify_eda_roundtrip_svs(design: Design, backend_name: str, work_dir: Path) -> dict[str, object]:
    """Materialize a design to an EDA backend, read back its netlist, and prove SVS equivalence."""
    from .backend import get_backend
    from .import_spice import import_spice_file
    from .parser import load_design

    backend = get_backend(backend_name)
    out_dir = work_dir / f"mat_{backend_name}"
    written = backend.materialize(design, out_dir)

    if backend_name in ("ltspice", "xschem"):
        ext = ".cir" if backend_name == "ltspice" else ".spice"
        sp_file = next(p for p in written if p.suffix == ext)
        reimp_dir = work_dir / f"reimp_{backend_name}"
        reimp_files = import_spice_file(sp_file, reimp_dir)
        target = next((f for f in reimp_files if f.stem.startswith(design.root.name.lower())), reimp_files[0])
        reimported = load_design(target)
        # Standard 2-terminal SPICE R/C/L primitives omit optional passive substrate pins (B/SUB).
        from dataclasses import replace

        norm_modules = {}
        for mname, mod in design.modules.items():
            norm_devs = {}
            for dref, dev in mod.devices.items():
                if dev.kind in ("res", "cap", "ind") and ("B" in dev.pins or "SUB" in dev.pins):
                    norm_devs[dref] = replace(dev, pins={k: v for k, v in dev.pins.items() if k not in ("B", "SUB")})
                else:
                    norm_devs[dref] = dev
            norm_modules[mname] = replace(mod, devices=norm_devs)
        ref_design = replace(design, root=norm_modules[design.root.name], modules=norm_modules)
        svs_res = check_svs(ref_design, reimported, allow_port_rename=True)
        return {
            "ok": svs_res.equivalent, "backend": backend_name, "verification_method": "companion_netlist",
            "files": [str(p) for p in written], "svs": svs_res.to_dict(),
        }

    if backend_name == "kicad":
        import re

        net_file = next(p for p in written if p.suffix == ".net")
        net_text = net_file.read_text(encoding="utf-8")
        net_map: dict[str, set[tuple[str, str]]] = {}
        for m in re.finditer(r'\(net \(code "\d+"\) \(name "([^"]+)"\) ([^\n]+)\)', net_text):
            nname, body = m.group(1), m.group(2)
            nodes = set(re.findall(r'\(node \(ref "([^"]+)"\) \(pin "([^"]+)"\)\)', body))
            net_map[nname] = nodes
        expected: dict[str, set[tuple[str, str]]] = {}
        for dev in design.root.devices.values():
            for pin, net in dev.pins.items():
                expected.setdefault(net, set()).add((dev.ref, pin))
        ok = net_map == expected
        return {"ok": ok, "backend": backend_name, "files": [str(p) for p in written], "net_count": len(net_map)}

    raise ValueError(f"Roundtrip SVS verification not implemented for backend '{backend_name}'.")



def _norm_design_for_xschem_svs(design: Design) -> Design:
    """Strip optional passive substrate pins (B/SUB) that 2-pin SPICE/Xschem symbols omit."""
    from dataclasses import replace

    norm_modules: dict[str, Module] = {}
    for mname, mod in design.modules.items():
        norm_devs = {}
        for dref, dev in mod.devices.items():
            if dev.kind in ("res", "cap", "ind") and ("B" in dev.pins or "SUB" in dev.pins):
                norm_devs[dref] = replace(dev, pins={k: v for k, v in dev.pins.items() if k not in ("B", "SUB")})
            else:
                norm_devs[dref] = dev
        norm_modules[mname] = replace(mod, devices=norm_devs)
    return replace(design, root=norm_modules[design.root.name], modules=norm_modules)


def _extract_xschem_sch_design(schematic: Path, module_name: str, *, module_params: dict[str, str] | None = None) -> Design:
    """Parse saved Xschem .sch geometry (components, pin coords, N wires, lab_pin) into a Design."""
    import re

    from .model import Port

    inv_sym = {v: k for k, v in XschemBackend._SYM_MAP.items()}
    inv_rot_mir = {v: k for k, v in _XSCHEM_D4_ROT_MIR.items()}
    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def _find(pt: tuple[int, int]) -> tuple[int, int]:
        parent.setdefault(pt, pt)
        while parent[pt] != pt:
            parent[pt] = parent[parent[pt]]
            pt = parent[pt]
        return pt

    def _union(a: tuple[int, int], b: tuple[int, int]) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    comp_re = re.compile(r"^C\s+\{([^}]+)\}\s+(-?\d+)\s+(-?\d+)\s+(\d+)\s+(\d+)\s+\{(.*)\}\s*$")
    wire_re = re.compile(r"^N\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+\{(.*)\}\s*$")
    kv_re = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)=("[^"]*"|[^\s]+)')

    def _parse_attrs(raw_s: str) -> dict[str, str]:
        return {k: (v[1:-1] if len(v) >= 2 and v[0] == '"' and v[-1] == '"' else v) for k, v in kv_re.findall(raw_s)}

    lab_pin_at: dict[tuple[int, int], list[str]] = {}
    wire_lab_at: dict[tuple[int, int], list[str]] = {}
    raw_comps: list[tuple[str, int, int, str, dict[str, str]]] = []
    wire_segments: list[tuple[tuple[int, int], tuple[int, int], str]] = []

    for line in schematic.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        mw = wire_re.match(s)
        if mw:
            p1 = (int(mw.group(1)), int(mw.group(2)))
            p2 = (int(mw.group(3)), int(mw.group(4)))
            attrs = _parse_attrs(mw.group(5))
            _union(p1, p2)
            wlab = attrs.get("lab", "")
            wire_segments.append((p1, p2, wlab))
            if wlab:
                wire_lab_at.setdefault(p1, []).append(wlab)
                wire_lab_at.setdefault(p2, []).append(wlab)
            continue
        mc = comp_re.match(s)
        if mc:
            sym, ox, oy, rot, mir, attr_s = (
                mc.group(1), int(mc.group(2)), int(mc.group(3)), int(mc.group(4)), int(mc.group(5)), mc.group(6)
            )
            attrs = _parse_attrs(attr_s)
            if sym in _ALL_PORT_SYMS:
                pt = (ox, oy)
                _find(pt)
                if attrs.get("lab"):
                    lab_pin_at.setdefault(pt, []).append(attrs["lab"])
            elif sym in inv_sym:
                orient = inv_rot_mir.get((rot, mir), "R0")
                raw_comps.append((sym, ox, oy, orient, attrs))

    # Connect T-junctions: wire endpoints of same net + device pins touching a wire segment
    wire_end_labs: dict[tuple[int, int], set[str]] = {}
    for p1, p2, wlab in wire_segments:
        wire_end_labs.setdefault(p1, set()).add(wlab)
        wire_end_labs.setdefault(p2, set()).add(wlab)
    dev_pin_pts: set[tuple[int, int]] = set()
    for sym, ox, oy, orient, _attrs in raw_comps:
        for dx, dy in XschemBackend._PIN_OFFSETS.get(sym, {}).values():
            tdx, tdy = apply_d4(dx, dy, orient)
            pt = (int(round(ox + tdx)), int(round(oy + tdy)))
            _find(pt)
            dev_pin_pts.add(pt)
    for (x1, y1), (x2, y2), wlab in wire_segments:
        lo_x, hi_x = (x1, x2) if x1 <= x2 else (x2, x1)
        lo_y, hi_y = (y1, y2) if y1 <= y2 else (y2, y1)
        for pt, pt_labs in wire_end_labs.items():
            px, py = pt
            if (x1 == x2 == px and lo_y <= py <= hi_y) or (y1 == y2 == py and lo_x <= px <= hi_x):
                if (not wlab) or (wlab in pt_labs):
                    _union((x1, y1), pt)
        for pt in dev_pin_pts:
            if pt in wire_end_labs or pt in lab_pin_at:
                continue
            px, py = pt
            if (x1 == x2 == px and lo_y <= py <= hi_y) or (y1 == y2 == py and lo_x <= px <= hi_x):
                _union((x1, y1), pt)

    # Merge explicit lab_pin symbols sharing the same port/rail name (Xschem global/port labels)
    by_port_label: dict[str, list[tuple[int, int]]] = {}
    for pt, labs in lab_pin_at.items():
        for lab in labs:
            by_port_label.setdefault(lab, []).append(pt)
    for pts in by_port_label.values():
        for pt in pts[1:]:
            _union(pts[0], pt)

    used_nets: set[str] = set()
    root_to_net: dict[tuple[int, int], str] = {}
    for is_wire, src in ((False, lab_pin_at), (True, wire_lab_at)):
        for pt, labs in src.items():
            if not labs:
                continue
            r = _find(pt)
            if r not in root_to_net:
                cand = f"{labs[0]}__split_{len(root_to_net)}" if (is_wire and labs[0] in used_nets) else labs[0]
                root_to_net[r] = cand
                used_nets.add(cand)

    anon_idx = 0
    devices: dict[str, Device] = {}
    for sym, ox, oy, orient, attrs in raw_comps:
        kind = inv_sym[sym]
        ref = attrs.get("name", f"X{len(devices)}")
        pins: dict[str, str] = {}
        for pname, (dx, dy) in XschemBackend._PIN_OFFSETS.get(sym, {}).items():
            tdx, tdy = apply_d4(dx, dy, orient)
            pt = (int(round(ox + tdx)), int(round(oy + tdy)))
            r = _find(pt)
            if r not in root_to_net:
                anon_idx += 1
                root_to_net[r] = f"N_SCH_{anon_idx}"
            pins[pname] = root_to_net[r]
        params: dict[str, str] = {}
        val: str | None = None
        if kind in ("nmos", "pmos"):
            if "model" in attrs and attrs["model"] not in ("nmos", "pmos"):
                params["md"] = attrs["model"]
            if "w" in attrs or "W" in attrs:
                params["w"] = attrs.get("w", attrs.get("W", ""))
            if "l" in attrs or "L" in attrs:
                params["l"] = attrs.get("l", attrs.get("L", ""))
            if "m" in attrs and attrs["m"] != "1":
                params["m"] = attrs["m"]
        elif kind in ("npn", "pnp", "diode"):
            if "model" in attrs and attrs["model"] != kind:
                params["md"] = attrs["model"]
            if "area" in attrs:
                params["area"] = attrs["area"]
            if kind in ("npn", "pnp") and "m" in attrs and attrs["m"] != "1":
                params["m"] = attrs["m"]
        else:
            if "value" in attrs:
                raw_v = attrs["value"]
                if module_params and raw_v.startswith("{") and raw_v.endswith("}") and raw_v[1:-1] in module_params:
                    val = module_params[raw_v[1:-1]]
                else:
                    val = raw_v
            if "m" in attrs and attrs["m"] != "1":
                params["m"] = attrs["m"]
        devices[ref] = Device(
            ref=ref, kind=kind, variant="svt" if kind in ("nmos", "pmos") else "",
            pins=pins, value=val, params=params,
        )

    ports = {lab: Port(name=lab, direction="inout") for lab in sorted(by_port_label)}
    mod = Module(name=module_name, kind="module", params=dict(module_params or {}), ports=ports, devices=devices, source_path=schematic)
    return Design(root=mod, modules={module_name: mod})

def verify_xschem_extraction(
    design: Design, schematic: Path, work_dir: Path, *, require_native: bool = False, allow_port_rename: bool = False,
) -> SvsResult:
    """Re-extract a saved Xschem .sch schematic and run 1-WL SVS (strict port identity by default)."""
    import shutil
    import subprocess

    from .import_spice import import_spice_file
    from .parser import load_design

    if not schematic.is_file():
        raise FileNotFoundError(f"Xschem schematic file not found: '{schematic}'.")
    ref_design = _norm_design_for_xschem_svs(design)
    work_dir.mkdir(parents=True, exist_ok=True)
    xschem_bin = shutil.which("xschem")

    if xschem_bin is not None:
        ext_dir = work_dir / "xschem_native"
        ext_dir.mkdir(parents=True, exist_ok=True)
        cmd = [xschem_bin, "-n", "-q", "-x", "--tcl", "set lvs_netlist 1", "-o", str(ext_dir), str(schematic.resolve())]
        cp = subprocess.run(cmd, cwd=str(ext_dir), capture_output=True, text=True, timeout=60, check=False)
        spice_files = sorted(ext_dir.glob("*.spice")) + sorted(ext_dir.glob("*.sp"))
        if cp.returncode not in (0, 10) or not spice_files:
            raise RuntimeError(f"Native xschem extraction failed (rc={cp.returncode}): {(cp.stderr or cp.stdout).strip()[:400]}")
        reimp_files = import_spice_file(spice_files[0], work_dir / "reimp_native")
        target = next((f for f in reimp_files if f.stem.startswith(design.root.name.lower())), reimp_files[0])
        res = check_svs(ref_design, load_design(target), allow_port_rename=allow_port_rename)
        if cp.returncode == 10 and res.equivalent:
            return SvsResult(False, "Native xschem ERC error (rc=10).", res.device_count_a, res.device_count_b,
                             res.net_count_a, res.net_count_b, ["Native xschem reported ERC failure (rc=10)."])
        return res
    if require_native:
        raise FileNotFoundError("Native 'xschem' binary not found on PATH; cannot perform strict native schematic extraction.")
    extracted = _extract_xschem_sch_design(schematic, design.root.name, module_params=design.root.params)
    return check_svs(ref_design, extracted, allow_port_rename=allow_port_rename)
