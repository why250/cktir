"""D4 zero-jog Xschem schematic backend and cross-EDA SVS roundtrip verifier."""
from __future__ import annotations

from pathlib import Path

from .backend import SpiceBackend
from .model import Design, Device, Module
from .motifs import classify_rails, detect_motifs
from .svs import check_svs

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
    pin_offsets: dict[str, tuple[float, float]],
    target_anchors: dict[str, tuple[float, float]],
    *,
    grid_step: float = 20.0,
    allowed_orients: tuple[str, ...] = ("R0", "MY"),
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
    dev: Device,
    placed_pins: dict[str, tuple[float, float]],
    net_to_pins: dict[str, list[tuple[float, float]]],
    *,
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
    offsets: dict[str, tuple[float, float]],
    anchors: dict[str, tuple[float, float]],
    base_x: float,
    base_y: float,
    placed_origins: list[tuple[float, float]],
    *,
    grid_step: float,
    allowed_orients: tuple[str, ...],
    min_sep_x: float,
    min_sep_y: float,
    max_pull: float,
) -> tuple[str, float, float, float]:
    """Solve D4 orientation & origin using neighbor anchors while preventing symbol overlap."""
    base_ox = _snap_grid(base_x, grid_step)
    base_oy = _snap_grid(base_y, grid_step)
    if not anchors:
        return allowed_orients[0], base_ox, base_oy, 0.0

    orient, ox_sol, oy_sol, err = solve_d4_zero_jog_origin(
        offsets,
        anchors,
        grid_step=grid_step,
        allowed_orients=allowed_orients,
    )

    def _clear(cx: float, cy: float) -> bool:
        return all(
            abs(cx - px) >= min_sep_x - 1e-4 or abs(cy - py) >= min_sep_y - 1e-4
            for px, py in placed_origins
        )

    if (
        abs(ox_sol - base_ox) <= max_pull
        and abs(oy_sol - base_oy) <= max_pull
        and _clear(ox_sol, oy_sol)
    ):
        return orient, ox_sol, oy_sol, err

    candidates = (
        [(ox_sol, base_oy), (base_ox, oy_sol)]
        if abs(base_oy - oy_sol) >= abs(base_ox - ox_sol)
        else [(base_ox, oy_sol), (ox_sol, base_oy)]
    )
    for cx, cy in candidates:
        if _clear(cx, cy):
            return orient, cx, cy, err

    return orient, base_ox, base_oy, err


_XSCHEM_D4_ROT_MIR: dict[str, tuple[int, int]] = {
    "R0": (0, 0),
    "R90": (1, 0),
    "R180": (2, 0),
    "R270": (3, 0),
    "MY": (0, 1),
    "MX": (2, 1),
    "MYR90": (1, 1),
    "MXR90": (3, 1),
}


class XschemBackend:
    """Open-source Xschem (.sch) schematic and companion SPICE (.spice) materializer using D4 grid alignment."""

    name = "xschem"

    _SYM_MAP: dict[str, str] = {
        "nmos": "devices/nmos.sym",
        "pmos": "devices/pmos.sym",
        "res": "devices/res.sym",
        "cap": "devices/capa.sym",
        "ind": "devices/ind.sym",
        "diode": "devices/diode.sym",
        "npn": "devices/npn.sym",
        "pnp": "devices/pnp.sym",
        "vsrc": "devices/vsource.sym",
        "isrc": "devices/isource.sym",
    }

    _PIN_OFFSETS: dict[str, dict[str, tuple[float, float]]] = {
        "devices/nmos.sym": {"D": (20.0, -40.0), "G": (-20.0, 0.0), "S": (20.0, 40.0), "B": (20.0, 0.0)},
        "devices/pmos.sym": {"S": (20.0, -40.0), "G": (-20.0, 0.0), "D": (20.0, 40.0), "B": (20.0, 0.0)},
        "devices/res.sym": {"P": (0.0, -40.0), "N": (0.0, 40.0)},
        "devices/capa.sym": {"P": (0.0, -40.0), "N": (0.0, 40.0)},
        "devices/ind.sym": {"P": (0.0, -40.0), "N": (0.0, 40.0)},
        "devices/diode.sym": {"A": (0.0, -40.0), "K": (0.0, 40.0)},
        "devices/npn.sym": {"C": (20.0, -40.0), "B": (-20.0, 0.0), "E": (20.0, 40.0)},
        "devices/pnp.sym": {"E": (20.0, -40.0), "B": (-20.0, 0.0), "C": (20.0, 40.0)},
        "devices/vsource.sym": {"P": (0.0, -40.0), "N": (0.0, 40.0)},
        "devices/isource.sym": {"P": (0.0, -40.0), "N": (0.0, 40.0)},
    }

    def emit_netlist(self, design: Design) -> str:
        return SpiceBackend().emit_netlist(design)

    def render_xschem_sch(self, mod: Module) -> str:
        from .backends_eda import _compute_grid_positions

        pos = _compute_grid_positions(mod)
        motifs = detect_motifs(mod)
        power, ground = classify_rails(mod)
        all_rails = power | ground
        port_names = set(mod.ports.keys())
        mirror_right_refs = {m.devices[1] for m in motifs if m.kind == "diff_pair" and len(m.devices) == 2}
        mirror_left_refs = {m.devices[0] for m in motifs if m.kind == "current_mirror" and len(m.devices) >= 2}

        lines = [
            "v {xschem version=3.4.5 file_version=1.2}",
            "G {}",
            "K {}",
            "V {}",
            "S {}",
            "E {}",
        ]
        net_pins: dict[str, list[tuple[int, int]]] = {}
        net_pins_f: dict[str, list[tuple[float, float]]] = {}
        all_pin_coords: dict[tuple[int, int], set[str]] = {}
        placed_origins: list[tuple[float, float]] = []
        placed_pins: dict[str, tuple[float, float]] = {}
        x_dev_offset = 240 if mod.instances else 0

        inst_y = 120
        for inst in mod.instances.values():
            lines.append(f"C {{{inst.module_name}.sym}} 120 {inst_y} 0 0 {{name={inst.name}}}")
            placed_origins.append((120.0, float(inst_y)))
            for p_idx, (pname, net) in enumerate(inst.pin_bindings.items()):
                px, py = 200, inst_y + p_idx * 40
                lines.append(f"C {{devices/lab_pin.sym}} {px} {py} 0 0 {{name=p_{inst.name}_{pname} lab={net}}}")
                all_pin_coords.setdefault((px, py), set()).add(net)
                if net not in all_rails:
                    net_pins.setdefault(net, []).append((px, py))
                    net_pins_f.setdefault(net, []).append((float(px), float(py)))
            inst_y += max(160, len(inst.pin_bindings) * 40 + 60)

        for ref, dev in mod.devices.items():
            col, row = pos[ref]
            sym = self._SYM_MAP.get(dev.kind, "devices/res.sym")
            offsets = self._PIN_OFFSETS.get(sym, {"P": (0.0, -40.0), "N": (0.0, 40.0)})
            target_x = 160.0 + x_dev_offset + col * 180.0
            target_y = 120.0 + row * 160.0

            if ref in (mirror_right_refs | mirror_left_refs):
                allowed: tuple[str, ...] = ("MY",)
            elif dev.kind in ("res", "cap", "ind", "diode"):
                allowed = ("R0", "R90", "R180", "R270")
            else:
                allowed = ("R0", "MY")

            anchors = _build_neighbor_target_anchors(
                dev, placed_pins, net_pins_f, ignore_nets=all_rails
            )
            orient, ox, oy, _err = _place_with_d4_anchors(
                offsets,
                anchors,
                target_x,
                target_y,
                placed_origins,
                grid_step=20.0,
                allowed_orients=allowed,
                min_sep_x=80.0,
                min_sep_y=80.0,
                max_pull=220.0,
            )
            placed_origins.append((ox, oy))
            rot, mir = _XSCHEM_D4_ROT_MIR.get(orient, (0, 0))

            attrs = [f"name={ref}"]
            if dev.kind in ("nmos", "pmos"):
                attrs.append(f"W={dev.params.get('w', '1u')}")
                attrs.append(f"L={dev.params.get('l', '180n')}")
                attrs.append(f"m={dev.params.get('m', '1')}")
            elif dev.value:
                attrs.append(f"value={dev.value}")
            lines.append(f"C {{{sym}}} {int(round(ox))} {int(round(oy))} {rot} {mir} {{{' '.join(attrs)}}}")

            for pin_name, net in dev.pins.items():
                if pin_name not in offsets:
                    continue
                dx, dy = apply_d4(offsets[pin_name][0], offsets[pin_name][1], orient)
                px, py = int(round(ox + dx)), int(round(oy + dy))
                all_pin_coords.setdefault((px, py), set()).add(net)
                if net in all_rails or net in port_names:
                    lines.append(
                        f"C {{devices/lab_pin.sym}} {px} {py} 0 0 {{name=l_{ref}_{pin_name} lab={net}}}"
                    )
                if net not in all_rails:
                    net_pins.setdefault(net, []).append((px, py))
                    net_pins_f.setdefault(net, []).append((float(px), float(py)))

        def _seg_hits_other_pin(x1: int, y1: int, x2: int, y2: int, net: str) -> bool:
            if x1 == x2:
                lo_y, hi_y = (y1, y2) if y1 <= y2 else (y2, y1)
                for (px, py), pnets in all_pin_coords.items():
                    if px == x1 and lo_y <= py <= hi_y and net not in pnets:
                        return True
                return False
            if y1 == y2:
                lo_x, hi_x = (x1, x2) if x1 <= x2 else (x2, x1)
                for (px, py), pnets in all_pin_coords.items():
                    if py == y1 and lo_x <= px <= hi_x and net not in pnets:
                        return True
                return False
            return False

        def _pick_clear_trunk_y(
            min_x: int,
            max_x: int,
            base_y: int,
            net: str,
            drops: list[tuple[int, int]] = (),
        ) -> int:
            best_ty: int | None = None
            best_score: tuple[int, int] | None = None
            for k in range(16):
                offsets_y = (0,) if k == 0 else (20 * k, -20 * k)
                for dy in offsets_y:
                    ty = base_y + dy
                    if _seg_hits_other_pin(min_x, ty, max_x, ty, net):
                        continue
                    drop_hits = sum(
                        1 for px, py in drops if py != ty and _seg_hits_other_pin(px, py, px, ty, net)
                    )
                    if drop_hits == 0:
                        return ty
                    score = (drop_hits, abs(dy))
                    if best_score is None or score < best_score:
                        best_score = score
                        best_ty = ty
            return best_ty if best_ty is not None else base_y

        def _emit_wire(x1: int, y1: int, x2: int, y2: int, net: str) -> None:
            if x1 == x2 and y1 == y2:
                return
            lines.append(f"N {x1} {y1} {x2} {y2} {{lab={net}}}")

        def _emit_clear_vertical_drop(px: int, py: int, ty: int, net: str) -> None:
            if py == ty:
                return
            if not _seg_hits_other_pin(px, py, px, ty, net):
                _emit_wire(px, py, px, ty, net)
                return
            for k in range(1, 10):
                for dx in (20 * k, -20 * k):
                    nx = px + dx
                    if (
                        not _seg_hits_other_pin(px, py, nx, py, net)
                        and not _seg_hits_other_pin(nx, py, nx, ty, net)
                        and not _seg_hits_other_pin(nx, ty, px, ty, net)
                    ):
                        _emit_wire(px, py, nx, py, net)
                        _emit_wire(nx, py, nx, ty, net)
                        _emit_wire(nx, ty, px, ty, net)
                        return
            _emit_wire(px, py, px, ty, net)

        for net, pts in sorted(net_pins.items()):
            uniq = list(dict.fromkeys(pts))
            if not uniq:
                continue
            if len(uniq) == 1:
                # Single coordinate (either 1-pin stub or exact D4 zero-jog abutment); ensure labeled if not already a port
                if net not in port_names and len(pts) == 1:
                    px, py = uniq[0]
                    lines.append(f"C {{devices/lab_pin.sym}} {px} {py} 0 0 {{name=l_stub_{net} lab={net}}}")
                continue

            if len(uniq) == 2:
                (x1, y1), (x2, y2) = uniq
                if (x1 == x2 or y1 == y2) and not _seg_hits_other_pin(x1, y1, x2, y2, net):
                    _emit_wire(x1, y1, x2, y2, net)
                elif x1 != x2 and y1 != y2:
                    if not _seg_hits_other_pin(x1, y1, x1, y2, net) and not _seg_hits_other_pin(x1, y2, x2, y2, net):
                        _emit_wire(x1, y1, x1, y2, net)
                        _emit_wire(x1, y2, x2, y2, net)
                    elif not _seg_hits_other_pin(x1, y1, x2, y1, net) and not _seg_hits_other_pin(x2, y1, x2, y2, net):
                        _emit_wire(x1, y1, x2, y1, net)
                        _emit_wire(x2, y1, x2, y2, net)
                    else:
                        ty = _pick_clear_trunk_y(min(x1, x2), max(x1, x2), y1, net, uniq)
                        _emit_clear_vertical_drop(x1, y1, ty, net)
                        _emit_wire(x1, ty, x2, ty, net)
                        _emit_clear_vertical_drop(x2, y2, ty, net)
                elif y1 == y2:
                    ty = _pick_clear_trunk_y(min(x1, x2), max(x1, x2), y1 + 20, net, uniq)
                    _emit_clear_vertical_drop(x1, y1, ty, net)
                    _emit_wire(x1, ty, x2, ty, net)
                    _emit_clear_vertical_drop(x2, y2, ty, net)
                else:
                    _emit_clear_vertical_drop(x1, y1, y2, net)
            else:
                ys = sorted(pt[1] for pt in uniq)
                base_ty = int(_snap_grid(float(ys[len(ys) // 2]), 20.0))
                min_x, max_x = min(pt[0] for pt in uniq), max(pt[0] for pt in uniq)
                trunk_y = _pick_clear_trunk_y(min_x, max_x, base_ty, net, uniq)
                _emit_wire(min_x, trunk_y, max_x, trunk_y, net)
                for px, py in uniq:
                    _emit_clear_vertical_drop(px, py, trunk_y, net)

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
                    norm_devs[dref] = replace(
                        dev,
                        pins={k: v for k, v in dev.pins.items() if k not in ("B", "SUB")},
                    )
                else:
                    norm_devs[dref] = dev
            norm_modules[mname] = replace(mod, devices=norm_devs)
        ref_design = replace(design, root=norm_modules[design.root.name], modules=norm_modules)
        svs_res = check_svs(ref_design, reimported, allow_port_rename=True)
        return {
            "ok": svs_res.equivalent,
            "backend": backend_name,
            "files": [str(p) for p in written],
            "svs": svs_res.to_dict(),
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
        return {
            "ok": ok,
            "backend": backend_name,
            "files": [str(p) for p in written],
            "net_count": len(net_map),
        }

    raise ValueError(f"Roundtrip SVS verification not implemented for backend '{backend_name}'.")

