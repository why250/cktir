"""Built-in SPICE-family EDA backends: SKY130 SPICE and RNL 0.4."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from . import backend as _b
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
_b.register_backend(Sky130SpiceBackend())
_b.register_backend(RNLBackend())
