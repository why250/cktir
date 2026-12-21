"""Pluggable backend protocol and built-in SPICE/ngspice netlist compiler."""
from __future__ import annotations

from graphlib import TopologicalSorter
from importlib.metadata import entry_points
from typing import Protocol

from .model import DEVICE_SPECS, Design, Device, Instance, Module

BACKEND_ENTRY_POINT_GROUP = "cktir.backends"


class BackendPlugin(Protocol):
    """Protocol implemented by any CktIR simulator or EDA backend plugin."""

    name: str

    def emit_netlist(self, design: Design) -> str:
        """Compile a validated Design into target netlist text."""


_BACKENDS: dict[str, BackendPlugin] = {}
_DISCOVERED = False


def register_backend(plugin: BackendPlugin) -> None:
    """Register a backend plugin under its lowercase name."""
    _BACKENDS[plugin.name.strip().lower()] = plugin


def discover_backends(*, force: bool = False, strict: bool = False) -> list[str]:
    """Discover and register external backends declared via Python entry_points."""
    import sys

    global _DISCOVERED
    if _DISCOVERED and not force:
        return sorted(_BACKENDS)
    _DISCOVERED = True
    for ep in entry_points(group=BACKEND_ENTRY_POINT_GROUP):
        key = ep.name.strip().lower()
        if key in _BACKENDS and not force:
            continue
        try:
            loaded = ep.load()
            plugin = loaded() if isinstance(loaded, type) or (callable(loaded) and not hasattr(loaded, "emit_netlist")) else loaded
            register_backend(plugin)
        except Exception as exc:
            dist_name = getattr(getattr(ep, "dist", None), "name", ep.value)
            msg = f"Failed to load cktir.backends entry point '{ep.name}' from '{dist_name}': {exc}"
            if strict:
                raise RuntimeError(msg) from exc
            print(f"WARNING: {msg}", file=sys.stderr)
    return sorted(_BACKENDS)


def get_backend(name: str) -> BackendPlugin:
    """Retrieve a registered backend plugin by name (auto-discovering entry_points if needed)."""
    discover_backends()
    key = name.strip().lower()
    if key not in _BACKENDS:
        raise KeyError(f"Unknown backend '{name}'. Available: {sorted(_BACKENDS)}")
    return _BACKENDS[key]


def list_backends() -> list[str]:
    """Return sorted names of registered backends."""
    discover_backends()
    return sorted(_BACKENDS)


def _spice_name(ref: str, prefix: str) -> str:
    return ref if ref.upper().startswith(prefix.upper()) else f"{prefix}_{ref}"


def _format_spice_device(dev: Device) -> list[str]:
    spec = DEVICE_SPECS[dev.kind]
    name = _spice_name(dev.ref, spec.spice_prefix)
    pos_nets = [dev.pins[p] for p in spec.positional_pins if p in dev.pins]
    body_pin = next((dev.pins[p] for p in ("B", "SUB") if p in spec.optional_pins and p in dev.pins), None)

    if dev.kind in ("res", "cap", "ind"):
        val = dev.value or ""
        model_tok = dev.params.get("md") or ""
        kv = [f"{k}={v}" for k, v in dev.params.items() if k not in ("md", "role") and not k.startswith("ext.")]
        if "CTRL" in dev.pins and "SUB" in dev.pins and model_tok:
            p_name = dev.ref if dev.ref.upper().startswith("X") else name
            tokens = [p_name, pos_nets[0], dev.pins["CTRL"], pos_nets[1], dev.pins["SUB"], model_tok]
        elif "SUB" in dev.pins and model_tok:
            p_name = dev.ref if dev.ref.upper().startswith("X") else name
            tokens = [p_name, *pos_nets, dev.pins["SUB"], model_tok]
        else:
            p_name = dev.ref if (dev.ref.upper().startswith("X") and model_tok and not val) else name
            tokens = [p_name, *pos_nets]
            if model_tok:
                tokens.append(model_tok)
        if val:
            tokens.append(val)
        tokens.extend(kv)
        return [" ".join(tokens)]

    if dev.kind in ("nmos", "pmos"):
        bulk = body_pin or ("VSS" if dev.kind == "nmos" else "VDD")
        model = dev.params.get("md") or dev.kind
        kv = [f"{k}={v}" for k, v in dev.params.items() if k not in ("md", "role") and not k.startswith("ext.")]
        mos_name = dev.ref if (dev.ref.upper().startswith("X") and model != dev.kind) else name
        return [" ".join([mos_name, *pos_nets, bulk, model, *kv])]

    if dev.kind in ("npn", "pnp", "diode"):
        model = dev.params.get("md") or dev.kind
        extra = [body_pin] if body_pin else []
        kv = [f"{k}={v}" for k, v in dev.params.items() if k not in ("md", "role") and not k.startswith("ext.")]
        return [" ".join([name, *pos_nets, *extra, model, *kv])]

    if dev.kind in ("vsrc", "isrc"):
        dc_val = dev.value or dev.params.get("dc")
        ac_val = dev.params.get("ac")
        tokens = [name, *pos_nets]
        if dc_val is not None:
            tokens.extend(["DC", dc_val])
        if ac_val is not None:
            ac_phase = dev.params.get("ac_phase")
            tokens.extend(["AC", ac_val] + ([ac_phase] if ac_phase is not None else []))
        if dev.variant == "pulse":
            pulse_args = [dev.params.get(k, "0") for k in ("v0", "v1", "td", "tr", "tf", "pw", "per")]
            tokens.append(f"PULSE({' '.join(pulse_args)})")
        elif dev.variant == "sin":
            sin_args = [dev.params.get(k, "0") for k in ("vo", "va", "freq", "td", "theta")]
            tokens.append(f"SIN({' '.join(sin_args)})")
        elif dev.variant == "pwl":
            pts = dev.params.get("points", "").strip().strip("\"'")
            tokens.append(f"PWL({pts})")
        return [" ".join(tokens)]

    if dev.kind in ("cccs", "ccvs"):
        gain = dev.value or "1"
        vctrl = dev.params.get("vctrl")
        if vctrl:
            return [f"{name} {pos_nets[0]} {pos_nets[1]} {vctrl} {gain}"]
        vsense = f"V_SENSE_{dev.ref}"
        return [f"{vsense} {pos_nets[2]} {pos_nets[3]} DC 0", f"{name} {pos_nets[0]} {pos_nets[1]} {vsense} {gain}"]

    if dev.kind == "mutual":
        k_val = dev.value or dev.params.get("k", "0")
        return [f"{name} {dev.params.get('l1', '')} {dev.params.get('l2', '')} {k_val}"]

    if dev.kind == "vswitch":
        model = dev.params.get("md") or "vswitch"
        kv = [f"{k}={v}" for k, v in dev.params.items() if k not in ("md", "role") and not k.startswith("ext.")]
        return [" ".join([name, *pos_nets, model, *kv])]

    if dev.kind == "bsrc":
        for bkey in ("V", "v", "I", "i"):
            if bkey in dev.params:
                expr = dev.params[bkey].strip().strip('"')
                return [f"{name} {pos_nets[0]} {pos_nets[1]} {bkey.upper()}={expr}"]
        return [f"{name} {pos_nets[0]} {pos_nets[1]} V={dev.value or '0'}"]

    # vcvs / vccs
    gain = dev.value or "1"
    return [f"{name} {' '.join(pos_nets)} {gain}"]


def _format_spice_instance(inst: Instance, target: Module) -> str:
    xname = _spice_name(inst.name, "X")
    ordered_nets = [inst.pin_bindings[p] for p in target.ports]
    param_tokens = [f"{k}={v}" for k, v in inst.param_bindings.items()]
    return " ".join([xname, *ordered_nets, target.name, *param_tokens])


def _format_sim_preamble(sim: dict) -> list[str]:
    lines: list[str] = []
    for inc in sim.get("includes") or []:
        lines.append(f'.include "{inc}"')
    for lib in sim.get("libs") or []:
        if isinstance(lib, dict):
            path = lib.get("path", "")
            corner = lib.get("corner") or lib.get("section") or ""
            lines.append(f'.lib "{path}" {corner}'.rstrip())
        else:
            lines.append(f'.lib "{lib}"')
    for model_line in sim.get("models") or []:
        text = str(model_line).strip()
        lines.append(text if text.lower().startswith(".model") else f".model {text}")
    opts = sim.get("options")
    if isinstance(opts, dict) and opts:
        opt_tokens = " ".join(f"{k}={v}" for k, v in opts.items())
        lines.append(f".options {opt_tokens}")
    return lines


def _format_sim_directives(sim: dict) -> list[str]:
    lines: list[str] = []
    for item in sim.get("analyses") or []:
        if not isinstance(item, dict):
            continue
        atype = str(item.get("type") or "").lower()
        if atype == "op":
            lines.append(".op")
        elif atype == "ac":
            ppd = item.get("ppd", 20)
            lines.append(f".ac dec {ppd} {item.get('start', '1')} {item.get('stop', '1G')}")
        elif atype == "tran":
            lines.append(f".tran {item.get('step', '1n')} {item.get('stop', '1u')}")
        elif atype == "dc":
            lines.append(
                f".dc {item.get('src', 'VIN')} {item.get('start', '0')} {item.get('stop', '1.8')} {item.get('step', '0.01')}"
            )
    return lines


def _module_order(design: Design) -> list[str]:
    sorter: TopologicalSorter[str] = TopologicalSorter()
    for name, mod in design.modules.items():
        deps = [inst.module_name for inst in mod.instances.values() if inst.module_name in design.modules]
        sorter.add(name, *deps)
    return list(sorter.static_order())


class SpiceBackend:
    """Built-in SPICE / ngspice hierarchical netlist emitter."""

    name = "spice"

    def emit_netlist(self, design: Design) -> str:
        if not design.ok:
            msgs = "; ".join(f"{d.code}: {d.message}" for d in design.diagnostics if d.severity == "error")
            raise ValueError(f"Cannot emit netlist for invalid design: {msgs}")

        lines: list[str] = [f"* CktIR generated SPICE netlist for {design.root.name}", ""]

        if design.root.kind == "testbench":
            preamble = _format_sim_preamble(design.root.sim)
            if preamble:
                lines.extend(preamble)
                lines.append("")

        order = _module_order(design)
        root_name = design.root.name

        for mod_name in order:
            mod = design.modules[mod_name]
            is_top_tb = mod_name == root_name and mod.kind == "testbench"
            if is_top_tb:
                continue
            if (mod.kind == "blackbox" or mod.hints.get("pdk_stdcell") is True or mod.hints.get("blackbox") is True) and not mod.devices and not mod.instances:
                label = "External PDK standard cell" if mod.hints.get("pdk_stdcell") is True else "External blackbox"
                lines.append(f"* {label}: {mod.name}")
                lines.append("")
                continue

            port_list = " ".join(mod.ports.keys())
            param_str = " ".join(f"{k}={v}" for k, v in mod.params.items())
            header = f".subckt {mod.name} {port_list}".rstrip()
            if param_str:
                header = f"{header} params: {param_str}"
            lines.append(header)
            for dev in mod.devices.values():
                for dev_line in _format_spice_device(dev):
                    lines.append(f"  {dev_line}")
            for inst in mod.instances.values():
                lines.append(f"  {_format_spice_instance(inst, design.modules[inst.module_name])}")
            lines.append(f".ends {mod.name}")
            lines.append("")

        if design.root.kind == "testbench":
            for k, v in design.root.params.items():
                lines.append(f".param {k}={v}")
            for dev in design.root.devices.values():
                lines.extend(_format_spice_device(dev))
            for inst in design.root.instances.values():
                lines.append(_format_spice_instance(inst, design.modules[inst.module_name]))
            lines.extend(_format_sim_directives(design.root.sim))
            lines.extend(["", ".end"])
        else:
            lines.append("* Standalone module .subckt (instantiate inside a testbench to simulate)")

        return "\n".join(lines) + "\n"


register_backend(SpiceBackend())


def emit_netlist(design: Design, backend: str = "spice") -> str:
    """Compile a Design using the named backend plugin."""
    return get_backend(backend).emit_netlist(design)
