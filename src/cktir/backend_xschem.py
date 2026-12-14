"""D4 zero-jog Xschem schematic backend and cross-EDA SVS roundtrip verifier."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from ._eda_routing import ModuleGeometryPlan, reanchor_geometry_plan, route_nets_orthogonal
from .backend import SpiceBackend
from .model import Design, Device, Module
from .motifs import classify_rails, detect_motifs
from .svs import check_svs
from .xschem_extract import _extract_xschem_sch_design, _norm_design_for_xschem_svs, verify_xschem_extraction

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
            anchors[pin_name] = (sum(pt[0] for pt in pts) / len(pts), sum(pt[1] for pt in pts) / len(pts))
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
    if abs(ox_sol - base_ox) <= max_pull and abs(oy_sol - base_oy) <= max_pull and _clear(ox_sol, oy_sol):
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
    "R0": (0, 0), "R90": (1, 0), "R180": (2, 0), "R270": (3, 0),
    "MY": (0, 1), "MX": (2, 1), "MYR90": (1, 1), "MXR90": (3, 1),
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
        "devices/res.sym": {"P": (0.0, -30.0), "N": (0.0, 30.0)}, "devices/capa.sym": {"P": (0.0, -30.0), "N": (0.0, 30.0)},
        "devices/ind.sym": {"P": (0.0, -30.0), "N": (0.0, 30.0)}, "devices/diode.sym": {"A": (0.0, -30.0), "K": (0.0, 30.0)},
        "devices/npn.sym": {"C": (20.0, -30.0), "B": (-20.0, 0.0), "E": (20.0, 30.0)}, "devices/pnp.sym": {"E": (20.0, -30.0), "B": (-20.0, 0.0), "C": (20.0, 30.0)},
        "devices/vsource.sym": {"P": (0.0, -30.0), "N": (0.0, 30.0)}, "devices/isource.sym": {"P": (0.0, -30.0), "N": (0.0, 30.0)},
    }

    def emit_netlist(self, design: Design) -> str:
        return SpiceBackend().emit_netlist(design)

    def render_xschem_sch(self, mod: Module, *, geometry_plan: ModuleGeometryPlan | None = None) -> str:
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
        net_pins_f: dict[str, list[tuple[float, float]]] = {}
        all_pin_coords: dict[tuple[float, float], set[str]] = {}
        placed_origins: list[tuple[float, float]] = []
        placed_pins: dict[str, tuple[float, float]] = {}
        placed_port_pts: set[tuple[int, int]] = set()
        emitted_ports: set[str] = set()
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
                all_pin_coords.setdefault((float(px), float(py)), set()).add(net)
                if net not in all_rails:
                    net_pins_f.setdefault(net, []).append((float(px), float(py)))
            inst_y += max(160, len(inst.pin_bindings) * 40 + 60)

        def _xschem_allowed(r: str, d: object) -> tuple[str, ...]:
            if r in (mirror_right_refs | mirror_left_refs):
                return ("MY",)
            return ("R0", "R90", "R180", "R270") if getattr(d, "kind", "") in ("res", "cap", "ind", "diode") else ("R0", "MY")

        upstream = reanchor_geometry_plan(geometry_plan, mod.devices, 20.0, _xschem_allowed, scale=1.0, min_sep_x=80.0, min_sep_y=100.0) if geometry_plan is not None else {}
        for ref, dev in mod.devices.items():
            col, row = pos[ref]
            sym = self._SYM_MAP.get(dev.kind, "devices/res.sym")
            offsets = self._PIN_OFFSETS.get(sym, {"P": (0.0, -30.0), "N": (0.0, 30.0)})
            target_x = 160.0 + x_dev_offset + col * 180.0
            target_y = 120.0 + row * 160.0
            if ref in upstream:
                orient, ox, oy = upstream[ref]
            else:
                anchors = _build_neighbor_target_anchors(dev, placed_pins, net_pins_f, ignore_nets=all_rails)
                orient, ox, oy, _err = _place_with_d4_anchors(
                    offsets, anchors, target_x, target_y, placed_origins, grid_step=20.0, allowed_orients=_xschem_allowed(ref, dev),
                    min_sep_x=80.0, min_sep_y=100.0, max_pull=220.0,
                )
            for pn, net in dev.pins.items():
                if pn in offsets:
                    ddx, ddy = apply_d4(offsets[pn][0], offsets[pn][1], orient)
                    pt = (float(int(round(ox + ddx))), float(int(round(oy + ddy))))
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
                all_pin_coords.setdefault((float(px), float(py)), set()).add(net)
                if net in all_rails or net in port_names:
                    _emit_pin_sym(px, py, f"l_{ref}_{pin_name}", net)
                if net not in all_rails:
                    net_pins_f.setdefault(net, []).append((float(px), float(py)))

        plan = route_nets_orthogonal(
            net_pins_f, grid_step=20.0, all_pin_coords=all_pin_coords, avoid_collisions=True, max_tracks=60,
        )
        for w in plan.wires:
            lines.append(f"N {int(round(w.x1))} {int(round(w.y1))} {int(round(w.x2))} {int(round(w.y2))} {{lab={w.net}}}")
        for idx_s, (sx, sy, net) in enumerate(plan.stub_pins):
            if net not in port_names:
                _emit_pin_sym(int(round(sx)), int(round(sy)), f"l_route_{net}_{idx_s}", net)
        return "\n".join(lines) + "\n"

    def materialize(self, design: Design, out_dir: Path, *, geometry_plan: Mapping[str, ModuleGeometryPlan] | None = None) -> list[Path]:
        if not design.ok:
            raise ValueError("Cannot materialize Xschem files for invalid design.")
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        sp_path = out_dir / f"{design.root.name}.spice"
        sp_path.write_text(self.emit_netlist(design), encoding="utf-8")
        written.append(sp_path)
        for mod in design.modules.values():
            sch_path = out_dir / f"{mod.name}.sch"
            sch_path.write_text(self.render_xschem_sch(mod, geometry_plan=geometry_plan.get(mod.name) if geometry_plan else None), encoding="utf-8")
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
        svs_res = check_svs(_norm_design_for_xschem_svs(design), reimported, allow_port_rename=True)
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
        return {"ok": net_map == expected, "backend": backend_name, "files": [str(p) for p in written], "net_count": len(net_map)}

    raise ValueError(f"Roundtrip SVS verification not implemented for backend '{backend_name}'.")


__all__ = [
    "D4_ORIENTS", "XschemBackend", "_build_neighbor_target_anchors", "_extract_xschem_sch_design",
    "_place_with_d4_anchors", "apply_d4", "solve_d4_zero_jog_origin", "verify_eda_roundtrip_svs", "verify_xschem_extraction",
]
