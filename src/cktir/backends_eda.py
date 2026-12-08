"""Reference open-source EDA backends: SKY130 SPICE, KiCad (.kicad_sch), and LTspice (.asc)."""
from __future__ import annotations

import uuid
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

    def _emit_device(self, dev: Device) -> list[str]:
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
                nets.append("VSS" if dev.kind == "nmos" else ("VDD" if dev.kind == "pmos" else "0"))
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
            for dev in mod.devices.values():
                for line in self._emit_device(dev):
                    lines.append(f"  {line}")
            for inst in mod.instances.values():
                lines.append(f"  {_format_spice_instance(inst, design.modules[inst.module_name])}")
            lines.append(f".ends {mod.name}")
            lines.append("")

        if design.root.kind == "testbench":
            for k, v in design.root.params.items():
                lines.append(f".param {k}={v}")
            for dev in design.root.devices.values():
                lines.extend(self._emit_device(dev))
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

    def render_kicad_sch(self, mod: Module) -> str:
        pos = _compute_grid_positions(mod)
        lines = [
            "(kicad_sch",
            "  (version 20231120)",
            '  (generator "cktir")',
            f'  (uuid "{_deterministic_uuid(mod.name)}")',
            '  (paper "A4")',
        ]
        for ref, dev in mod.devices.items():
            col, row = pos[ref]
            x_mm = round(50.8 + col * 38.1, 2)
            y_mm = round(40.64 + row * 30.48, 2)
            lib_id = self._LIB_MAP.get(dev.kind, "Device:R")
            val = dev.value or (f"{dev.params.get('w', '?')}/{dev.params.get('l', '?')}" if dev.kind in ("nmos", "pmos") else dev.variant)
            sym_uid = _deterministic_uuid(f"{mod.name}:{ref}")
            lines.extend(
                [
                    f'  (symbol (lib_id "{lib_id}") (at {x_mm} {y_mm} 0) (unit 1)',
                    f'    (uuid "{sym_uid}")',
                    f'    (property "Reference" "{ref}" (at {x_mm + 5.08:.2f} {y_mm - 2.54:.2f} 0))',
                    f'    (property "Value" "{val}" (at {x_mm + 5.08:.2f} {y_mm + 2.54:.2f} 0))',
                    "  )",
                ]
            )
            for p_idx, (_pin, net) in enumerate(dev.pins.items()):
                lx = round(x_mm - 7.62, 2)
                ly = round(y_mm - 5.08 + p_idx * 5.08, 2)
                lines.append(
                    f'  (label "{net}" (at {lx} {ly} 0) (uuid "{_deterministic_uuid(f"{mod.name}:{ref}:{_pin}")}"))'
                )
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

    def render_ltspice_asc(self, mod: Module) -> str:
        pos = _compute_grid_positions(mod)
        _power, ground = classify_rails(mod)
        lines = [
            "Version 4",
            "SHEET 1 1200 800",
        ]
        for ref, dev in mod.devices.items():
            col, row = pos[ref]
            x = 160 + col * 192
            y = 128 + row * 160
            sym = self._SYM_MAP.get(dev.kind, "res")
            val = dev.value or (f"W={dev.params.get('w', '1u')} L={dev.params.get('l', '180n')}" if dev.kind in ("nmos", "pmos") else dev.variant)
            lines.extend(
                [
                    f"SYMBOL {sym} {x} {y} R0",
                    f"SYMATTR InstName {ref}",
                    f"SYMATTR Value {val}",
                ]
            )
            for p_idx, (_pin, net) in enumerate(dev.pins.items()):
                fx = x - 32
                fy = y - 32 + p_idx * 32
                flag_net = "0" if net in ground else net
                lines.append(f"FLAG {fx} {fy} {flag_net}")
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


register_backend(Sky130SpiceBackend())
register_backend(KiCadBackend())
register_backend(LTspiceBackend())
