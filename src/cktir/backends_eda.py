"""Reference open-source EDA backends: SKY130 SPICE, KiCad (.kicad_sch), and LTspice (.asc)."""
from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

from . import backend as _b
from ._eda_routing import ModuleGeometryPlan, reanchor_geometry_plan, route_nets_orthogonal
from .model import Design, Device, Module
from .motifs import classify_rails, detect_motifs
from .sdk import DomainManifest, sky130_manifest


class Sky130SpiceBackend:
    """Open-PDK SKY130 SPICE backend using declarative DeviceAlignment and envelope checks."""

    name = "sky130"

    def __init__(self, manifest: DomainManifest | None = None) -> None:
        self.manifest = manifest or sky130_manifest()

    def _emit_device(self, dev: Device, *, default_power: str = "VDD", default_ground: str = "VSS") -> list[str]:
        rule = self.manifest.resolve_device(dev)
        if rule is None or "md" in dev.params:
            return _b._format_spice_device(dev)
        prefix = rule.spice_prefix or "X"
        name = _b._spice_name(dev.ref, prefix)
        nets: list[str] = []
        for p in rule.pin_order:
            if p in dev.pins:
                nets.append(dev.pins[p])
            elif p == "B":
                nets.append(default_ground if dev.kind == "nmos" else (default_power if dev.kind == "pmos" else "0"))
        kv = [f"{k}={v}" for k, v in dev.params.items() if k not in ("md", "role") and not k.startswith("ext.")]
        tokens = [name, *nets, rule.target_model]
        if dev.value:
            tokens.append(f"value={dev.value}")
        tokens.extend(kv)
        return [" ".join(tokens)]

    def emit_netlist(self, design: Design) -> str:
        if not design.ok:
            raise ValueError(f"Cannot emit SKY130 netlist for invalid design: {'; '.join(f'{d.code}: {d.message}' for d in design.diagnostics if d.severity == 'error')}")
        errors = [d for d in self.manifest.validate_design(design) if d.severity == "error"]
        if errors:
            raise ValueError(f"SKY130 PDK envelope validation failed: {'; '.join(f'{d.code}: {d.message}' for d in errors)}")

        lines: list[str] = [f"* CktIR SKY130 ({self.manifest.contract.track}) netlist for {design.root.name}", ""]
        if design.root.kind == "testbench" and (preamble := _b._format_sim_preamble(design.root.sim)):
            lines.extend([*preamble, ""])

        for mod_name in _b._module_order(design):
            mod = design.modules[mod_name]
            if mod_name == design.root.name and mod.kind == "testbench":
                continue
            header = f".subckt {mod.name} {' '.join(mod.ports.keys())}".rstrip()
            if mod.params:
                header = f"{header} params: {' '.join(f'{k}={v}' for k, v in mod.params.items())}"
            lines.append(header)
            p_rails, g_rails = classify_rails(mod)
            def_pwr, def_gnd = sorted(p_rails)[0] if p_rails else "VDD", sorted(g_rails)[0] if g_rails else "VSS"
            for dev in mod.devices.values():
                lines.extend(f"  {line}" for line in self._emit_device(dev, default_power=def_pwr, default_ground=def_gnd))
            for inst in mod.instances.values():
                lines.append(f"  {_b._format_spice_instance(inst, design.modules[inst.module_name])}")
            lines.extend([f".ends {mod.name}", ""])

        if design.root.kind == "testbench":
            lines.extend(f".param {k}={v}" for k, v in design.root.params.items())
            p_rails, g_rails = classify_rails(design.root)
            def_pwr, def_gnd = sorted(p_rails)[0] if p_rails else "VDD", sorted(g_rails)[0] if g_rails else "VSS"
            for dev in design.root.devices.values():
                lines.extend(self._emit_device(dev, default_power=def_pwr, default_ground=def_gnd))
            for inst in design.root.instances.values():
                lines.append(_b._format_spice_instance(inst, design.modules[inst.module_name]))
            lines.extend([*_b._format_sim_directives(design.root.sim), "", ".end"])
        return "\n".join(lines) + "\n"


def _deterministic_uuid(seed: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, f"cktir:{seed}"))


def _compute_grid_positions(module: Module) -> dict[str, tuple[int, int]]:
    """Compute motif-aware deterministic grid coordinates (col, row) for native schematic export."""
    motifs = detect_motifs(module)
    pos: dict[str, tuple[int, int]] = {}
    diff = [m for m in motifs if m.kind == "diff_pair"]
    mirrors = [m for m in motifs if m.kind == "current_mirror"]
    tails = [m for m in motifs if m.kind == "tail_source"]

    next_col = 0
    if diff:
        pos[diff[0].devices[0]], pos[diff[0].devices[1]] = (1, 2), (3, 2)
        if mirrors and len(mirrors[0].devices) >= 2:
            pos[mirrors[0].devices[0]], pos[mirrors[0].devices[1]] = (1, 1), (3, 1)
        if tails:
            pos[tails[0].devices[0]] = (2, 3)
        next_col = 4
    rem_idx = 0
    for ref in module.devices:
        if ref not in pos:
            pos[ref] = (next_col + (rem_idx // 3), 1 + (rem_idx % 3))
            rem_idx += 1
    return pos


class KiCadBackend:
    """Reference open-source KiCad S-expression netlist (.net) and schematic (.kicad_sch) backend."""

    name = "kicad"

    _LIB_MAP: dict[str, str] = {
        "res": "Device:R", "cap": "Device:C", "ind": "Device:L", "diode": "Device:D", "nmos": "Device:Q_NMOS_DGS",
        "pmos": "Device:Q_PMOS_DGS", "npn": "Device:Q_NPN_CBE", "pnp": "Device:Q_PNP_CBE",
        "vsrc": "Simulation_SPICE:VDC", "isrc": "Simulation_SPICE:IDC",
    }

    def emit_netlist(self, design: Design) -> str:
        if not design.ok:
            raise ValueError("Cannot emit KiCad netlist for invalid design.")
        mod = design.root
        lines = ['(export (version "E")', f'  (design (source "{mod.name}.ckt.json") (tool "CktIR"))', "  (components"]
        for dev in mod.devices.values():
            val = dev.value or dev.params.get("w") or dev.variant
            lib, part = self._LIB_MAP.get(dev.kind, f"Device:{dev.kind}").split(":", 1)
            lines.append(f'    (comp (ref "{dev.ref}") (value "{val}") (libsource (lib "{lib}") (part "{part}")))')
        nets: dict[str, list[tuple[str, str]]] = {}
        for dev in mod.devices.values():
            for pin, net in dev.pins.items():
                nets.setdefault(net, []).append((dev.ref, pin))
        lines.extend(["  )", "  (nets"])
        for idx, (net_name, nodes) in enumerate(sorted(nets.items()), start=1):
            node_str = " ".join(f'(node (ref "{r}") (pin "{p}"))' for r, p in nodes)
            lines.append(f'    (net (code "{idx}") (name "{net_name}") {node_str})')
        lines.extend(["  )", ")"])
        return "\n".join(lines) + "\n"

    _PIN_OFFSETS_MM: dict[str, dict[str, tuple[float, float]]] = {
        "Device:Q_NMOS_DGS": {"D": (2.54, -5.08), "G": (-5.08, 0.0), "S": (2.54, 5.08)},
        "Device:Q_PMOS_DGS": {"S": (2.54, -5.08), "G": (-5.08, 0.0), "D": (2.54, 5.08)},
        "Device:Q_NPN_CBE": {"C": (2.54, -5.08), "B": (-5.08, 0.0), "E": (2.54, 5.08)},
        "Device:Q_PNP_CBE": {"E": (2.54, -5.08), "B": (-5.08, 0.0), "C": (2.54, 5.08)},
        "Device:R": {"P": (0.0, -3.81), "N": (0.0, 3.81)}, "Device:C": {"P": (0.0, -3.81), "N": (0.0, 3.81)},
        "Device:L": {"P": (0.0, -3.81), "N": (0.0, 3.81)}, "Device:D": {"A": (0.0, -3.81), "K": (0.0, 3.81)},
        "Simulation_SPICE:VDC": {"P": (0.0, -5.08), "N": (0.0, 5.08)}, "Simulation_SPICE:IDC": {"P": (0.0, -5.08), "N": (0.0, 5.08)},
    }

    def render_kicad_sch(self, mod: Module, *, geometry_plan: ModuleGeometryPlan | None = None) -> str:
        pos = _compute_grid_positions(mod)
        power, ground = classify_rails(mod)
        all_rails = power | ground
        lines = ["(kicad_sch", "  (version 20231120)", '  (generator "cktir")', f'  (uuid "{_deterministic_uuid(mod.name)}")', '  (paper "A4")']
        net_pins: dict[str, list[tuple[float, float]]] = {}
        all_pin_coords: dict[tuple[float, float], set[str]] = {}
        label_lines: list[str] = []
        sym_lines: list[str] = []
        sheet_lines: list[str] = []

        def _klabel(net: str, x: float, y: float, seed: str) -> None:
            label_lines.append(f'  (label "{net}" (at {x:.2f} {y:.2f} 0) (uuid "{_deterministic_uuid(seed)}"))')

        inst_x_mm, inst_y_mm, x_dev_offset = 38.1, 40.64, 63.5 if mod.instances else 0.0
        for inst in mod.instances.values():
            ports_list = list(inst.pin_bindings.items())
            sheet_w, sheet_h = 30.48, round(max(20.32, 10.16 + len(ports_list) * 5.08), 2)
            sheet_lines.extend([
                f'  (sheet (at {inst_x_mm:.2f} {inst_y_mm:.2f}) (size {sheet_w:.2f} {sheet_h:.2f})',
                '    (stroke (width 0.1524) (type solid))', '    (fill (color 0 0 0 0.0000))',
                f'    (uuid "{_deterministic_uuid(f"{mod.name}:sheet:{inst.name}")}")',
                f'    (property "Sheetname" "{inst.name}" (at {inst_x_mm:.2f} {inst_y_mm - 1.27:.2f} 0))',
                f'    (property "Sheetfile" "{inst.module_name}.kicad_sch" (at {inst_x_mm:.2f} {inst_y_mm + sheet_h + 2.54:.2f} 0))',
            ])
            for p_idx, (port_name, net) in enumerate(ports_list):
                is_out = port_name.upper().startswith(("OUT", "VO", "Y"))
                px, py = round(inst_x_mm + (sheet_w if is_out else 0.0), 2), round(inst_y_mm + 5.08 + p_idx * 5.08, 2)
                sheet_lines.append(
                    f'    (pin "{port_name}" {"output" if is_out else "input"} (at {px:.2f} {py:.2f} {0 if is_out else 180}) '
                    f'(uuid "{_deterministic_uuid(f"{mod.name}:sheet:{inst.name}:pin:{port_name}")}"))'
                )
                all_pin_coords.setdefault((px, py), set()).add(net)
                if net in all_rails:
                    _klabel(net, px, py, f"{mod.name}:{inst.name}:{port_name}")
                else:
                    net_pins.setdefault(net, []).append((px, py))
            sheet_lines.append("  )")
            inst_y_mm = round(inst_y_mm + sheet_h + 15.24, 2)

        placed_origins_mm: list[tuple[float, float]] = []
        placed_pins_mm: dict[str, tuple[float, float]] = {}
        upstream = reanchor_geometry_plan(geometry_plan, mod.devices, 2.54, lambda _r, _d: ("R0",), scale=0.127, min_sep_x=20.32, min_sep_y=15.24) if geometry_plan is not None else {}
        for ref, dev in mod.devices.items():
            col, row = pos[ref]
            lib_id = self._LIB_MAP.get(dev.kind, "Device:R")
            offsets = self._PIN_OFFSETS_MM.get(lib_id, {"P": (0.0, -3.81), "N": (0.0, 3.81)})
            if ref in upstream:
                _orient, ox_mm, oy_mm = upstream[ref]
            else:
                anchors = _build_neighbor_target_anchors(dev, placed_pins_mm, net_pins, ignore_nets=all_rails)
                _orient, ox_mm, oy_mm, _err = _place_with_d4_anchors(
                    offsets, anchors, round(50.8 + x_dev_offset + col * 38.1, 2), round(40.64 + row * 30.48, 2),
                    placed_origins_mm, grid_step=2.54, allowed_orients=("R0",), min_sep_x=20.32, min_sep_y=15.24, max_pull=38.1,
                )
            x_mm, y_mm = round(ox_mm, 2), round(oy_mm, 2)
            placed_origins_mm.append((x_mm, y_mm))
            val = dev.value or (f"{dev.params.get('w', '?')}/{dev.params.get('l', '?')}" if dev.kind in ("nmos", "pmos") else dev.variant)
            sym_lines.extend([
                f'  (symbol (lib_id "{lib_id}") (at {x_mm:.2f} {y_mm:.2f} 0) (unit 1)',
                f'    (uuid "{_deterministic_uuid(f"{mod.name}:{ref}")}")',
                f'    (property "Reference" "{ref}" (at {x_mm + 5.08:.2f} {y_mm - 2.54:.2f} 0))',
                f'    (property "Value" "{val}" (at {x_mm + 5.08:.2f} {y_mm + 2.54:.2f} 0))', "  )",
            ])
            for pin_name, net in dev.pins.items():
                if pin_name not in offsets:
                    continue
                px, py = round(x_mm + offsets[pin_name][0], 2), round(y_mm + offsets[pin_name][1], 2)
                all_pin_coords.setdefault((px, py), set()).add(net)
                if net in all_rails:
                    _klabel(net, px, py, f"{mod.name}:{ref}:{pin_name}")
                else:
                    net_pins.setdefault(net, []).append((px, py))

        for net, pts in sorted(net_pins.items()):
            if pts:
                _klabel(net, pts[0][0], pts[0][1], f"{mod.name}:lbl:{net}")
        plan = route_nets_orthogonal(net_pins, grid_step=2.54, all_pin_coords=all_pin_coords, avoid_collisions=True)
        wire_lines = [
            f'  (wire (pts (xy {w.x1:.2f} {w.y1:.2f}) (xy {w.x2:.2f} {w.y2:.2f})) (stroke (width 0) (type default)) (uuid "{_deterministic_uuid(f"{mod.name}:w:{w.net}:{idx}")}"))'
            for idx, w in enumerate(plan.wires)
        ]
        junc_lines = [
            f'  (junction (at {jx:.2f} {jy:.2f}) (diameter 0) (color 0 0 0 0) (uuid "{_deterministic_uuid(f"{mod.name}:j:{net}:{idx}")}"))'
            for idx, (jx, jy, net) in enumerate(plan.junctions)
        ]
        for idx, (sx, sy, net) in enumerate(plan.stub_pins):
            if len(net_pins.get(net, [])) > 1:
                _klabel(net, sx, sy, f"{mod.name}:stub:{net}:{idx}")
        lines.extend([*wire_lines, *junc_lines, *label_lines, *sheet_lines, *sym_lines, ")"])
        return "\n".join(lines) + "\n"

    def materialize(self, design: Design, out_dir: Path, *, geometry_plan: Mapping[str, ModuleGeometryPlan] | None = None) -> list[Path]:
        if not design.ok:
            raise ValueError("Cannot materialize KiCad files for invalid design.")
        out_dir.mkdir(parents=True, exist_ok=True)
        net_path = out_dir / f"{design.root.name}.net"
        net_path.write_text(self.emit_netlist(design), encoding="utf-8")
        written = [net_path]
        for mod in design.modules.values():
            sch_path = out_dir / f"{mod.name}.kicad_sch"
            sch_path.write_text(self.render_kicad_sch(mod, geometry_plan=geometry_plan.get(mod.name) if geometry_plan else None), encoding="utf-8")
            written.append(sch_path)
        return written


class LTspiceBackend:
    """Reference LTspice .cir netlist and native .asc schematic materializer."""

    name = "ltspice"

    _SYM_MAP: dict[str, str] = {"res": "res", "cap": "cap", "ind": "ind", "diode": "diode", "nmos": "nmos4", "pmos": "pmos4", "npn": "npn", "pnp": "pnp", "vsrc": "voltage", "isrc": "current"}

    def emit_netlist(self, design: Design) -> str:
        return _b.SpiceBackend().emit_netlist(design)

    # Calibrated LTspice standard library pin offsets on native 16px grid (R0 orientation)
    _PIN_OFFSETS: dict[str, dict[str, tuple[int, int]]] = {
        "nmos4": {"D": (48, 0), "G": (0, 80), "S": (48, 96), "B": (48, 48)}, "pmos4": {"S": (48, 0), "G": (0, 16), "D": (48, 96), "B": (48, 48)},
        "res": {"P": (16, 16), "N": (16, 96)}, "cap": {"P": (16, 0), "N": (16, 64)}, "ind": {"P": (16, 16), "N": (16, 96)},
        "diode": {"A": (16, 0), "K": (16, 64)}, "npn": {"C": (64, 0), "B": (0, 48), "E": (64, 96)}, "pnp": {"E": (64, 0), "B": (0, 48), "C": (64, 96)},
        "voltage": {"P": (0, 16), "N": (0, 96)}, "current": {"P": (0, 16), "N": (0, 96)},
    }

    def render_ltspice_asc(self, mod: Module, *, geometry_plan: ModuleGeometryPlan | None = None) -> str:
        pos = _compute_grid_positions(mod)
        power, ground = classify_rails(mod)
        lines = ["Version 4", "SHEET 1 1600 1000"]
        net_pins: dict[str, list[tuple[int, int]]] = {}
        all_pin_coords_lt: dict[tuple[float, float], set[str]] = {}
        flag_lines: list[str] = []
        sym_lines: list[str] = []

        def _record_lt_pin(px: int, py: int, net: str) -> None:
            all_pin_coords_lt.setdefault((float(px), float(py)), set()).add(net)
            if net in ground:
                flag_lines.append(f"FLAG {px} {py} 0")
            elif net in power:
                flag_lines.append(f"FLAG {px} {py} {net}")
            else:
                net_pins.setdefault(net, []).append((px, py))

        inst_x, inst_y, x_dev_offset = 128, 128, 320 if mod.instances else 0
        for inst in mod.instances.values():
            sym_lines.extend([f"SYMBOL {inst.module_name} {inst_x} {inst_y} R0", f"SYMATTR InstName {inst.name}"])
            for p_idx, (port_name, net) in enumerate(inst.pin_bindings.items()):
                _record_lt_pin(inst_x + (160 if port_name.upper().startswith(("OUT", "VO", "Y")) else 0), inst_y + 16 + p_idx * 32, net)
            inst_y += max(160, 48 + len(inst.pin_bindings) * 32)

        all_rails_lt = power | ground
        placed_origins_lt: list[tuple[float, float]] = []
        net_pins_f: dict[str, list[tuple[float, float]]] = {k: [(float(px), float(py)) for px, py in v] for k, v in net_pins.items()}
        upstream = reanchor_geometry_plan(geometry_plan, mod.devices, 16.0, lambda _r, _d: ("R0",), scale=0.8, min_sep_x=112.0, min_sep_y=112.0) if geometry_plan is not None else {}
        for ref, dev in mod.devices.items():
            col, row = pos[ref]
            sym = self._SYM_MAP.get(dev.kind, "res")
            offsets = self._PIN_OFFSETS.get(sym, {"P": (16, 0), "N": (16, 64)})
            offsets_f = {k: (float(vx), float(vy)) for k, (vx, vy) in offsets.items()}
            if ref in upstream:
                _orient, ox_lt, oy_lt = upstream[ref]
            else:
                anchors = _build_neighbor_target_anchors(dev, {}, net_pins_f, ignore_nets=all_rails_lt)
                _orient, ox_lt, oy_lt, _err = _place_with_d4_anchors(
                    offsets_f, anchors, float(160 + x_dev_offset + col * 224), float(112 + row * 192),
                    placed_origins_lt, grid_step=16.0, allowed_orients=("R0",), min_sep_x=112.0, min_sep_y=112.0, max_pull=224.0,
                )
            x, y = int(round(ox_lt)), int(round(oy_lt))
            placed_origins_lt.append((float(x), float(y)))
            val = dev.value or (f"W={dev.params.get('w', '1u')} L={dev.params.get('l', '180n')}" if dev.kind in ("nmos", "pmos") else dev.variant)
            sym_lines.extend([f"SYMBOL {sym} {x} {y} R0", f"SYMATTR InstName {ref}", f"SYMATTR Value {val}"])
            for pin_name, net in dev.pins.items():
                if pin_name in offsets:
                    px, py = x + offsets[pin_name][0], y + offsets[pin_name][1]
                    _record_lt_pin(px, py, net)
                    if net not in all_rails_lt:
                        net_pins_f.setdefault(net, []).append((float(px), float(py)))

        for net, pts in sorted(net_pins.items()):
            if pts:
                flag_lines.append(f"FLAG {pts[0][0]} {pts[0][1]} {net}")
        plan = route_nets_orthogonal(net_pins_f, grid_step=16.0, all_pin_coords=all_pin_coords_lt, avoid_collisions=True)
        wire_lines = [f"WIRE {int(round(w.x1))} {int(round(w.y1))} {int(round(w.x2))} {int(round(w.y2))}" for w in plan.wires]
        for sx, sy, net in plan.stub_pins:
            if len(net_pins.get(net, [])) > 1:
                flag_lines.append(f"FLAG {int(round(sx))} {int(round(sy))} {net}")
        lines.extend([*wire_lines, *flag_lines, *sym_lines])
        return "\n".join(lines) + "\n"

    def materialize(self, design: Design, out_dir: Path, *, geometry_plan: Mapping[str, ModuleGeometryPlan] | None = None) -> list[Path]:
        if not design.ok:
            raise ValueError("Cannot materialize LTspice files for invalid design.")
        out_dir.mkdir(parents=True, exist_ok=True)
        cir_path = out_dir / f"{design.root.name}.cir"
        cir_path.write_text(self.emit_netlist(design), encoding="utf-8")
        written = [cir_path]
        for mod in design.modules.values():
            asc_path = out_dir / f"{mod.name}.asc"
            asc_path.write_text(self.render_ltspice_asc(mod, geometry_plan=geometry_plan.get(mod.name) if geometry_plan else None), encoding="utf-8")
            written.append(asc_path)
        return written




class RNLBackend:
    """Cold-path SPICE+RNL 0.4 exporter combining _b.SpiceBackend netlists with motif roles & optional external geometry."""

    name = "rnl"

    def _module_rnl_comments(
        self, mod: Module, *, module_placements: Mapping[str, tuple[float, float, str]] | None = None,
        wire_segments: Sequence[tuple[float, float, float, float]] | None = None,
    ) -> list[str]:
        pos = _compute_grid_positions(mod)
        motifs = detect_motifs(mod)
        role_map: dict[str, str] = {}
        for m in motifs:
            for idx, ref in enumerate(m.devices):
                if m.kind == "diff_pair":
                    role_map[ref] = "diff_pair.left" if idx == 0 else "diff_pair.right"
                elif m.kind == "current_mirror":
                    role_map[ref] = "current_mirror.ref" if idx == 0 else f"current_mirror.out_{idx}"
                else:
                    role_map[ref] = m.kind

        lines = [f'*# @CELL("{mod.name}")']
        max_row = max((r for _, r in pos.values()), default=0)
        for ref, dev in mod.devices.items():
            role = dev.params.get("role") or role_map.get(ref, "general")
            if module_placements and ref in module_placements:
                px, py, orient = module_placements[ref]
                x, y = round(px), round(py)
            else:
                col, row = pos.get(ref, (0, 0))
                x, y = 120 + col * 120, 120 + row * 120
                orient = "MY" if role in ("diff_pair.right", "current_mirror.ref") else "R0"
            lines.append(f'*# @PLACE("{ref}", x={x}, y={y}, orient="{orient}", role="{role}")')
        for idx, iname in enumerate(sorted(mod.instances)):
            if module_placements and iname in module_placements:
                px, py, orient = module_placements[iname]
                x, y = round(px), round(py)
            else:
                x, y, orient = 120 + (idx % 4) * 200, 120 + (max_row + 1 + idx // 4) * 160, "R0"
            lines.append(f'*# @PLACE("{iname}", x={x}, y={y}, orient="{orient}", role="instance")')
        lines.extend(f"*# @WIRE(x1={round(x1)}, y1={round(y1)}, x2={round(x2)}, y2={round(y2)})" for x1, y1, x2, y2 in wire_segments or ())
        return lines

    def emit_netlist(
        self, design: Design, *, placements: Mapping[str, Mapping[str, tuple[float, float, str]]] | None = None,
        wires: Mapping[str, Sequence[tuple[float, float, float, float]]] | None = None,
        generator: str = "cktir-rnl-cold-export",
    ) -> str:
        spice_text = _b.SpiceBackend().emit_netlist(design)
        header = ['*# @VERSION("0.4")', f'*# @GENERATOR("{generator}")']
        rnl_blocks: list[str] = []
        for mod_name in _b._module_order(design):
            mod = design.modules[mod_name]
            rnl_blocks.extend(
                self._module_rnl_comments(
                    mod,
                    module_placements=placements.get(mod_name) if placements else None,
                    wire_segments=wires.get(mod_name) if wires else None,
                )
            )
        return "\n".join(header) + "\n" + spice_text + "\n" + "\n".join(rnl_blocks) + "\n"

    def materialize(self, design: Design, out_dir: Path) -> list[Path]:
        if not design.ok:
            raise ValueError("Cannot materialize RNL file for invalid design.")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{design.root.name}.rnl.sp"
        out_path.write_text(self.emit_netlist(design), encoding="utf-8")
        return [out_path]


_b.register_backend(Sky130SpiceBackend())
_b.register_backend(KiCadBackend())
_b.register_backend(LTspiceBackend())
_b.register_backend(RNLBackend())

from .backend_xschem import (  # noqa: E402, F401
    D4_ORIENTS,
    XschemBackend,
    _build_neighbor_target_anchors,
    _place_with_d4_anchors,
    apply_d4,
    solve_d4_zero_jog_origin,
    verify_eda_roundtrip_svs,
    verify_xschem_extraction,
)

_b.register_backend(XschemBackend())
