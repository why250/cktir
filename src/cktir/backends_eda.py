"""Reference open-source EDA backends: SKY130 SPICE, KiCad (.kicad_sch), and LTspice (.asc)."""
from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

from .backend import (
    SpiceBackend,
    _format_sim_directives,
    _format_sim_preamble,
    _format_spice_device,
    _format_spice_instance,
    _module_order,
    _spice_name,
    register_backend,
)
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
            return _format_spice_device(dev)
        prefix = rule.spice_prefix or "X"
        name = _spice_name(dev.ref, prefix)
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
            msgs = "; ".join(f"{d.code}: {d.message}" for d in design.diagnostics if d.severity == "error")
            raise ValueError(f"Cannot emit SKY130 netlist for invalid design: {msgs}")
        env_diags = self.manifest.validate_design(design)
        errors = [d for d in env_diags if d.severity == "error"]
        if errors:
            msgs = "; ".join(f"{d.code}: {d.message}" for d in errors)
            raise ValueError(f"SKY130 PDK envelope validation failed: {msgs}")

        lines: list[str] = [
            f"* CktIR SKY130 ({self.manifest.contract.track}) netlist for {design.root.name}",
            "",
        ]
        if design.root.kind == "testbench":
            preamble = _format_sim_preamble(design.root.sim)
            if preamble:
                lines.extend(preamble)
                lines.append("")

        order = _module_order(design)
        for mod_name in order:
            mod = design.modules[mod_name]
            if mod_name == design.root.name and mod.kind == "testbench":
                continue
            port_list = " ".join(mod.ports.keys())
            param_str = " ".join(f"{k}={v}" for k, v in mod.params.items())
            header = f".subckt {mod.name} {port_list}".rstrip()
            if param_str:
                header = f"{header} params: {param_str}"
            lines.append(header)
            p_rails, g_rails = classify_rails(mod)
            def_pwr = sorted(p_rails)[0] if p_rails else "VDD"
            def_gnd = sorted(g_rails)[0] if g_rails else "VSS"
            for dev in mod.devices.values():
                for line in self._emit_device(dev, default_power=def_pwr, default_ground=def_gnd):
                    lines.append(f"  {line}")
            for inst in mod.instances.values():
                lines.append(f"  {_format_spice_instance(inst, design.modules[inst.module_name])}")
            lines.append(f".ends {mod.name}")
            lines.append("")

        if design.root.kind == "testbench":
            for k, v in design.root.params.items():
                lines.append(f".param {k}={v}")
            p_rails, g_rails = classify_rails(design.root)
            def_pwr = sorted(p_rails)[0] if p_rails else "VDD"
            def_gnd = sorted(g_rails)[0] if g_rails else "VSS"
            for dev in design.root.devices.values():
                lines.extend(self._emit_device(dev, default_power=def_pwr, default_ground=def_gnd))
            for inst in design.root.instances.values():
                lines.append(_format_spice_instance(inst, design.modules[inst.module_name]))
            lines.extend(_format_sim_directives(design.root.sim))
            lines.extend(["", ".end"])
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
        d_l, d_r = diff[0].devices
        pos[d_l] = (1, 2)
        pos[d_r] = (3, 2)
        if mirrors and len(mirrors[0].devices) >= 2:
            pos[mirrors[0].devices[0]] = (1, 1)
            pos[mirrors[0].devices[1]] = (3, 1)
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
        "res": "Device:R",
        "cap": "Device:C",
        "ind": "Device:L",
        "diode": "Device:D",
        "nmos": "Device:Q_NMOS_DGS",
        "pmos": "Device:Q_PMOS_DGS",
        "npn": "Device:Q_NPN_CBE",
        "pnp": "Device:Q_PNP_CBE",
        "vsrc": "Simulation_SPICE:VDC",
        "isrc": "Simulation_SPICE:IDC",
    }

    def emit_netlist(self, design: Design) -> str:
        if not design.ok:
            raise ValueError("Cannot emit KiCad netlist for invalid design.")
        mod = design.root
        lines = [
            '(export (version "E")',
            f'  (design (source "{mod.name}.ckt.json") (tool "CktIR"))',
            "  (components",
        ]
        for dev in mod.devices.values():
            val = dev.value or dev.params.get("w") or dev.variant
            lib_id = self._LIB_MAP.get(dev.kind, f"Device:{dev.kind}")
            lines.append(f'    (comp (ref "{dev.ref}") (value "{val}") (libsource (lib "{lib_id.split(":")[0]}") (part "{lib_id.split(":")[1]}")))')
        lines.append("  )")
        # Group nets
        nets: dict[str, list[tuple[str, str]]] = {}
        for dev in mod.devices.values():
            for pin, net in dev.pins.items():
                nets.setdefault(net, []).append((dev.ref, pin))
        lines.append("  (nets")
        for idx, (net_name, nodes) in enumerate(sorted(nets.items()), start=1):
            node_str = " ".join(f'(node (ref "{r}") (pin "{p}"))' for r, p in nodes)
            lines.append(f'    (net (code "{idx}") (name "{net_name}") {node_str})')
        lines.append("  )")
        lines.append(")")
        return "\n".join(lines) + "\n"

    # Calibrated KiCad 7/8 standard library pin offsets in mm on 1.27mm/2.54mm grid
    _PIN_OFFSETS_MM: dict[str, dict[str, tuple[float, float]]] = {
        "Device:Q_NMOS_DGS": {"D": (2.54, -5.08), "G": (-5.08, 0.0), "S": (2.54, 5.08)},
        "Device:Q_PMOS_DGS": {"S": (2.54, -5.08), "G": (-5.08, 0.0), "D": (2.54, 5.08)},
        "Device:Q_NPN_CBE": {"C": (2.54, -5.08), "B": (-5.08, 0.0), "E": (2.54, 5.08)},
        "Device:Q_PNP_CBE": {"E": (2.54, -5.08), "B": (-5.08, 0.0), "C": (2.54, 5.08)},
        "Device:R": {"P": (0.0, -3.81), "N": (0.0, 3.81)},
        "Device:C": {"P": (0.0, -3.81), "N": (0.0, 3.81)},
        "Device:L": {"P": (0.0, -3.81), "N": (0.0, 3.81)},
        "Device:D": {"A": (0.0, -3.81), "K": (0.0, 3.81)},
        "Simulation_SPICE:VDC": {"P": (0.0, -5.08), "N": (0.0, 5.08)},
        "Simulation_SPICE:IDC": {"P": (0.0, -5.08), "N": (0.0, 5.08)},
    }

    def render_kicad_sch(self, mod: Module) -> str:
        pos = _compute_grid_positions(mod)
        power, ground = classify_rails(mod)
        all_rails = power | ground
        lines = [
            "(kicad_sch",
            "  (version 20231120)",
            '  (generator "cktir")',
            f'  (uuid "{_deterministic_uuid(mod.name)}")',
            '  (paper "A4")',
        ]
        net_pins: dict[str, list[tuple[float, float]]] = {}
        label_lines: list[str] = []
        sym_lines: list[str] = []
        sheet_lines: list[str] = []

        # Emit hierarchical (sheet ...) blocks for submodule instances
        inst_x_mm = 38.1
        inst_y_mm = 40.64
        x_dev_offset = 63.5 if mod.instances else 0.0
        for inst in mod.instances.values():
            ports_list = list(inst.pin_bindings.items())
            sheet_w = 30.48
            sheet_h = round(max(20.32, 10.16 + len(ports_list) * 5.08), 2)
            sheet_uid = _deterministic_uuid(f"{mod.name}:sheet:{inst.name}")
            sheet_lines.extend(
                [
                    f'  (sheet (at {inst_x_mm:.2f} {inst_y_mm:.2f}) (size {sheet_w:.2f} {sheet_h:.2f})',
                    '    (stroke (width 0.1524) (type solid))',
                    '    (fill (color 0 0 0 0.0000))',
                    f'    (uuid "{sheet_uid}")',
                    f'    (property "Sheetname" "{inst.name}" (at {inst_x_mm:.2f} {inst_y_mm - 1.27:.2f} 0))',
                    f'    (property "Sheetfile" "{inst.module_name}.kicad_sch" (at {inst_x_mm:.2f} {inst_y_mm + sheet_h + 2.54:.2f} 0))',
                ]
            )
            for p_idx, (port_name, net) in enumerate(ports_list):
                is_out = port_name.upper().startswith(("OUT", "VO", "Y"))
                px = round(inst_x_mm + (sheet_w if is_out else 0.0), 2)
                py = round(inst_y_mm + 5.08 + p_idx * 5.08, 2)
                angle = 0 if is_out else 180
                pin_dir = "output" if is_out else "input"
                pin_uid = _deterministic_uuid(f"{mod.name}:sheet:{inst.name}:pin:{port_name}")
                sheet_lines.append(
                    f'    (pin "{port_name}" {pin_dir} (at {px:.2f} {py:.2f} {angle}) (uuid "{pin_uid}"))'
                )
                if net in all_rails:
                    label_lines.append(
                        f'  (label "{net}" (at {px:.2f} {py:.2f} 0) (uuid "{_deterministic_uuid(f"{mod.name}:{inst.name}:{port_name}")}"))'
                    )
                else:
                    net_pins.setdefault(net, []).append((px, py))
            sheet_lines.append("  )")
            inst_y_mm = round(inst_y_mm + sheet_h + 15.24, 2)

        placed_origins_mm: list[tuple[float, float]] = []
        placed_pins_mm: dict[str, tuple[float, float]] = {}
        for ref, dev in mod.devices.items():
            col, row = pos[ref]
            base_x_mm = round(50.8 + x_dev_offset + col * 38.1, 2)
            base_y_mm = round(40.64 + row * 30.48, 2)
            lib_id = self._LIB_MAP.get(dev.kind, "Device:R")
            offsets = self._PIN_OFFSETS_MM.get(lib_id, {"P": (0.0, -3.81), "N": (0.0, 3.81)})
            anchors = _build_neighbor_target_anchors(
                dev, placed_pins_mm, net_pins, ignore_nets=all_rails
            )
            _orient, ox_mm, oy_mm, _err = _place_with_d4_anchors(
                offsets,
                anchors,
                base_x_mm,
                base_y_mm,
                placed_origins_mm,
                grid_step=2.54,
                allowed_orients=("R0",),
                min_sep_x=20.32,
                min_sep_y=15.24,
                max_pull=38.1,
            )
            x_mm, y_mm = round(ox_mm, 2), round(oy_mm, 2)
            placed_origins_mm.append((x_mm, y_mm))
            val = dev.value or (
                f"{dev.params.get('w', '?')}/{dev.params.get('l', '?')}"
                if dev.kind in ("nmos", "pmos")
                else dev.variant
            )
            sym_uid = _deterministic_uuid(f"{mod.name}:{ref}")
            sym_lines.extend(
                [
                    f'  (symbol (lib_id "{lib_id}") (at {x_mm:.2f} {y_mm:.2f} 0) (unit 1)',
                    f'    (uuid "{sym_uid}")',
                    f'    (property "Reference" "{ref}" (at {x_mm + 5.08:.2f} {y_mm - 2.54:.2f} 0))',
                    f'    (property "Value" "{val}" (at {x_mm + 5.08:.2f} {y_mm + 2.54:.2f} 0))',
                    "  )",
                ]
            )
            for pin_name, net in dev.pins.items():
                if pin_name not in offsets:
                    continue
                dx, dy = offsets[pin_name]
                px, py = round(x_mm + dx, 2), round(y_mm + dy, 2)
                if net in all_rails:
                    label_lines.append(
                        f'  (label "{net}" (at {px:.2f} {py:.2f} 0) (uuid "{_deterministic_uuid(f"{mod.name}:{ref}:{pin_name}")}"))'
                    )
                else:
                    net_pins.setdefault(net, []).append((px, py))

        wire_lines: list[str] = []
        junc_lines: list[str] = []

        def _add_wire(x1: float, y1: float, x2: float, y2: float, tag: str) -> None:
            if abs(x1 - x2) < 0.01 and abs(y1 - y2) < 0.01:
                return
            wire_lines.append(
                f"  (wire (pts (xy {x1:.2f} {y1:.2f}) (xy {x2:.2f} {y2:.2f})) "
                f'(stroke (width 0) (type default)) (uuid "{_deterministic_uuid(tag)}"))'
            )

        for net, pts in sorted(net_pins.items()):
            uniq = list(dict.fromkeys(pts))
            if not uniq:
                continue
            label_lines.append(
                f'  (label "{net}" (at {uniq[0][0]:.2f} {uniq[0][1]:.2f} 0) '
                f'(uuid "{_deterministic_uuid(f"{mod.name}:lbl:{net}")}"))'
            )
            if len(uniq) == 2:
                (x1, y1), (x2, y2) = uniq
                if abs(x1 - x2) < 0.01 or abs(y1 - y2) < 0.01:
                    _add_wire(x1, y1, x2, y2, f"{mod.name}:w:{net}:0")
                else:
                    _add_wire(x1, y1, x1, y2, f"{mod.name}:w:{net}:0")
                    _add_wire(x1, y2, x2, y2, f"{mod.name}:w:{net}:1")
            elif len(uniq) > 2:
                ys = sorted(pt[1] for pt in uniq)
                trunk_y = ys[len(ys) // 2]
                xs = [pt[0] for pt in uniq]
                min_x, max_x = min(xs), max(xs)
                _add_wire(min_x, trunk_y, max_x, trunk_y, f"{mod.name}:w:{net}:trunk")
                for idx, (px, py) in enumerate(uniq):
                    _add_wire(px, py, px, trunk_y, f"{mod.name}:w:{net}:b{idx}")
                    if min_x + 0.01 < px < max_x - 0.01 and abs(py - trunk_y) >= 0.01:
                        junc_lines.append(
                            f'  (junction (at {px:.2f} {trunk_y:.2f}) (diameter 0) (color 0 0 0 0) '
                            f'(uuid "{_deterministic_uuid(f"{mod.name}:j:{net}:{idx}")}"))'
                        )

        lines.extend(wire_lines)
        lines.extend(junc_lines)
        lines.extend(label_lines)
        lines.extend(sheet_lines)
        lines.extend(sym_lines)
        lines.append(")")
        return "\n".join(lines) + "\n"

    def materialize(self, design: Design, out_dir: Path) -> list[Path]:
        if not design.ok:
            raise ValueError("Cannot materialize KiCad files for invalid design.")
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        net_path = out_dir / f"{design.root.name}.net"
        net_path.write_text(self.emit_netlist(design), encoding="utf-8")
        written.append(net_path)
        for mod in design.modules.values():
            sch_path = out_dir / f"{mod.name}.kicad_sch"
            sch_path.write_text(self.render_kicad_sch(mod), encoding="utf-8")
            written.append(sch_path)
        return written


class LTspiceBackend:
    """Reference LTspice .cir netlist and native .asc schematic materializer."""

    name = "ltspice"

    _SYM_MAP: dict[str, str] = {
        "res": "res",
        "cap": "cap",
        "ind": "ind",
        "diode": "diode",
        "nmos": "nmos4",
        "pmos": "pmos4",
        "npn": "npn",
        "pnp": "pnp",
        "vsrc": "voltage",
        "isrc": "current",
    }

    def emit_netlist(self, design: Design) -> str:
        return SpiceBackend().emit_netlist(design)

    # Calibrated LTspice standard library pin offsets on native 16px grid (R0 orientation)
    _PIN_OFFSETS: dict[str, dict[str, tuple[int, int]]] = {
        "nmos4": {"D": (48, 0), "G": (0, 80), "S": (48, 96), "B": (48, 48)},
        "pmos4": {"S": (48, 0), "G": (0, 16), "D": (48, 96), "B": (48, 48)},
        "res": {"P": (16, 16), "N": (16, 96)},
        "cap": {"P": (16, 0), "N": (16, 64)},
        "ind": {"P": (16, 16), "N": (16, 96)},
        "diode": {"A": (16, 0), "K": (16, 64)},
        "npn": {"C": (64, 0), "B": (0, 48), "E": (64, 96)},
        "pnp": {"E": (64, 0), "B": (0, 48), "C": (64, 96)},
        "voltage": {"P": (0, 16), "N": (0, 96)},
        "current": {"P": (0, 16), "N": (0, 96)},
    }

    def render_ltspice_asc(self, mod: Module) -> str:
        pos = _compute_grid_positions(mod)
        power, ground = classify_rails(mod)
        lines = [
            "Version 4",
            "SHEET 1 1600 1000",
        ]
        net_pins: dict[str, list[tuple[int, int]]] = {}
        flag_lines: list[str] = []
        sym_lines: list[str] = []

        # Emit hierarchical submodule block symbols and pin-aligned stubs
        inst_x = 128
        inst_y = 128
        x_dev_offset = 320 if mod.instances else 0
        for inst in mod.instances.values():
            sym_lines.extend(
                [
                    f"SYMBOL {inst.module_name} {inst_x} {inst_y} R0",
                    f"SYMATTR InstName {inst.name}",
                ]
            )
            for p_idx, (port_name, net) in enumerate(inst.pin_bindings.items()):
                is_out = port_name.upper().startswith(("OUT", "VO", "Y"))
                px = inst_x + (160 if is_out else 0)
                py = inst_y + 16 + p_idx * 32
                if net in ground:
                    flag_lines.append(f"FLAG {px} {py} 0")
                elif net in power:
                    flag_lines.append(f"FLAG {px} {py} {net}")
                else:
                    net_pins.setdefault(net, []).append((px, py))
            inst_y += max(160, 48 + len(inst.pin_bindings) * 32)

        all_rails_lt = power | ground
        placed_origins_lt: list[tuple[float, float]] = []
        placed_pins_lt: dict[str, tuple[float, float]] = {}
        net_pins_f: dict[str, list[tuple[float, float]]] = {
            k: [(float(px), float(py)) for px, py in v] for k, v in net_pins.items()
        }
        for ref, dev in mod.devices.items():
            col, row = pos[ref]
            base_x = float(160 + x_dev_offset + col * 224)
            base_y = float(112 + row * 192)
            sym = self._SYM_MAP.get(dev.kind, "res")
            offsets = self._PIN_OFFSETS.get(sym, {"P": (16, 0), "N": (16, 64)})
            offsets_f = {k: (float(vx), float(vy)) for k, (vx, vy) in offsets.items()}
            anchors = _build_neighbor_target_anchors(
                dev, placed_pins_lt, net_pins_f, ignore_nets=all_rails_lt
            )
            _orient, ox_lt, oy_lt, _err = _place_with_d4_anchors(
                offsets_f,
                anchors,
                base_x,
                base_y,
                placed_origins_lt,
                grid_step=16.0,
                allowed_orients=("R0",),
                min_sep_x=112.0,
                min_sep_y=112.0,
                max_pull=224.0,
            )
            x, y = int(round(ox_lt)), int(round(oy_lt))
            placed_origins_lt.append((float(x), float(y)))
            val = dev.value or (
                f"W={dev.params.get('w', '1u')} L={dev.params.get('l', '180n')}"
                if dev.kind in ("nmos", "pmos")
                else dev.variant
            )
            sym_lines.extend(
                [
                    f"SYMBOL {sym} {x} {y} R0",
                    f"SYMATTR InstName {ref}",
                    f"SYMATTR Value {val}",
                ]
            )
            for pin_name, net in dev.pins.items():
                if pin_name not in offsets:
                    continue
                dx, dy = offsets[pin_name]
                px, py = x + dx, y + dy
                if net in ground:
                    flag_lines.append(f"FLAG {px} {py} 0")
                elif net in power:
                    flag_lines.append(f"FLAG {px} {py} {net}")
                else:
                    net_pins.setdefault(net, []).append((px, py))
                    net_pins_f.setdefault(net, []).append((float(px), float(py)))

        # Emit real orthogonal WIRE segments connecting all pins of each signal net
        wire_lines: list[str] = []
        for net, pts in sorted(net_pins.items()):
            uniq = list(dict.fromkeys(pts))
            if not uniq:
                continue
            # Anchor net FLAG directly on first pin coordinate
            flag_lines.append(f"FLAG {uniq[0][0]} {uniq[0][1]} {net}")
            if len(uniq) == 2:
                (x1, y1), (x2, y2) = uniq
                if x1 == x2 or y1 == y2:
                    wire_lines.append(f"WIRE {x1} {y1} {x2} {y2}")
                else:
                    wire_lines.append(f"WIRE {x1} {y1} {x1} {y2}")
                    wire_lines.append(f"WIRE {x1} {y2} {x2} {y2}")
            elif len(uniq) > 2:
                ys = sorted(pt[1] for pt in uniq)
                trunk_y = ys[len(ys) // 2]
                xs = [pt[0] for pt in uniq]
                min_x, max_x = min(xs), max(xs)
                if min_x != max_x:
                    wire_lines.append(f"WIRE {min_x} {trunk_y} {max_x} {trunk_y}")
                for px, py in uniq:
                    if py != trunk_y:
                        wire_lines.append(f"WIRE {px} {py} {px} {trunk_y}")

        lines.extend(wire_lines)
        lines.extend(flag_lines)
        lines.extend(sym_lines)
        return "\n".join(lines) + "\n"

    def materialize(self, design: Design, out_dir: Path) -> list[Path]:
        if not design.ok:
            raise ValueError("Cannot materialize LTspice files for invalid design.")
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        cir_path = out_dir / f"{design.root.name}.cir"
        cir_path.write_text(self.emit_netlist(design), encoding="utf-8")
        written.append(cir_path)
        for mod in design.modules.values():
            asc_path = out_dir / f"{mod.name}.asc"
            asc_path.write_text(self.render_ltspice_asc(mod), encoding="utf-8")
            written.append(asc_path)
        return written




class RNLBackend:
    """Cold-path SPICE+RNL 0.4 exporter combining SpiceBackend netlists with motif roles & optional external geometry."""

    name = "rnl"

    def _module_rnl_comments(
        self,
        mod: Module,
        *,
        module_placements: Mapping[str, tuple[float, float, str]] | None = None,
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
                x = 120 + col * 120
                y = 120 + row * 120
                orient = "MY" if role in ("diff_pair.right", "current_mirror.ref") else "R0"
            lines.append(f'*# @PLACE("{ref}", x={x}, y={y}, orient="{orient}", role="{role}")')
        for idx, iname in enumerate(sorted(mod.instances)):
            if module_placements and iname in module_placements:
                px, py, orient = module_placements[iname]
                x, y = round(px), round(py)
            else:
                x = 120 + (idx % 4) * 200
                y = 120 + (max_row + 1 + idx // 4) * 160
                orient = "R0"
            lines.append(f'*# @PLACE("{iname}", x={x}, y={y}, orient="{orient}", role="instance")')
        for x1, y1, x2, y2 in wire_segments or ():
            lines.append(f"*# @WIRE(x1={round(x1)}, y1={round(y1)}, x2={round(x2)}, y2={round(y2)})")
        return lines

    def emit_netlist(
        self,
        design: Design,
        *,
        placements: Mapping[str, Mapping[str, tuple[float, float, str]]] | None = None,
        wires: Mapping[str, Sequence[tuple[float, float, float, float]]] | None = None,
        generator: str = "cktir-rnl-cold-export",
    ) -> str:
        spice_text = SpiceBackend().emit_netlist(design)
        header = [
            '*# @VERSION("0.4")',
            f'*# @GENERATOR("{generator}")',
        ]
        rnl_blocks: list[str] = []
        for mod_name in _module_order(design):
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


register_backend(Sky130SpiceBackend())
register_backend(KiCadBackend())
register_backend(LTspiceBackend())
register_backend(RNLBackend())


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
    from .svs import check_svs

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


register_backend(XschemBackend())
