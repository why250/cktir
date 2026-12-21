"""Optional VLSIR (vlsir.circuit.Package) Protobuf & canonical dict bridge for CktIR.

Core CktIR maintains zero third-party runtime dependencies:
- ``design_to_vlsir_dict()`` and ``vlsir_dict_to_design()`` operate purely on Python stdlib dicts
  matching the canonical VLSIR ``vlsir.circuit.Package`` schema.
- ``design_to_vlsir_package()``, ``vlsir_package_to_design()``, ``export_vlsir_proto()``, and
  ``import_vlsir_proto()`` interoperate directly with ``vlsir.circuit_pb2.Package`` when the
  optional ``cktir[vlsir]`` extra is installed.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .model import Design, Device, Instance, Module, Port

VLSIR_PRIMITIVES_DOMAIN = "vlsir.primitives"

_CKTIR_KIND_TO_VLSIR_PRIM: dict[str, str] = {
    "res": "resistor", "cap": "capacitor", "ind": "inductor", "nmos": "mos", "pmos": "mos", "npn": "bipolar",
    "pnp": "bipolar", "diode": "diode", "vsrc": "vdc", "isrc": "isource", "vcvs": "vcvs", "vccs": "vccs",
    "ccvs": "ccvs", "cccs": "cccs",
}

_VLSIR_PRIM_TO_CKTIR_KIND: dict[str, str] = {
    "resistor": "res", "capacitor": "cap", "inductor": "ind", "mos": "nmos", "bipolar": "npn", "diode": "diode",
    "vdc": "vsrc", "vac": "vsrc", "vpulse": "vsrc", "vsin": "vsrc", "vpwl": "vsrc", "isource": "isrc", "vcvs": "vcvs",
    "vccs": "vccs", "ccvs": "ccvs", "cccs": "cccs",
}

_DIR_TO_VLSIR: dict[str, str] = {"in": "INPUT", "out": "OUTPUT", "inout": "INOUT"}

_VLSIR_TO_DIR: dict[str, str] = {
    "INPUT": "in", "OUTPUT": "out", "INOUT": "inout", "NONE": "inout", "0": "inout", "1": "in", "2": "out",
    "3": "inout",
}


class VlsirUnavailableError(ImportError):
    """Raised when Protobuf VLSIR export/import is requested without `cktir[vlsir]` installed."""


def _import_vlsir_circuit_pb2() -> Any:
    try:
        from vlsir import circuit_pb2  # type: ignore[import-not-found]
    except ImportError as exc:
        raise VlsirUnavailableError(
            "Optional VLSIR Protobuf package is not installed. "
            'Install it via `pip install "cktir[vlsir]"` or use `design_to_vlsir_dict()` / `vlsir_dict_to_design()`.'
        ) from exc
    return circuit_pb2


def _collect_module_signals(mod: Module) -> list[str]:
    nets: set[str] = set(mod.ports.keys())
    for dev in mod.devices.values():
        nets.update(dev.pins.values())
    for inst in mod.instances.values():
        nets.update(inst.pin_bindings.values())
    return sorted(nets)


def _device_to_vlsir_instance_dict(dev: Device) -> dict[str, Any]:
    prim_name = _CKTIR_KIND_TO_VLSIR_PRIM.get(dev.kind, dev.kind)
    if dev.kind == "vsrc" and dev.variant in ("ac", "pulse", "sin", "pwl"):
        prim_name = f"v{dev.variant}"

    params: list[dict[str, str]] = [{"name": "cktir_kind", "value": dev.kind}]
    if dev.variant:
        params.append({"name": "cktir_variant", "value": dev.variant})
    if dev.value is not None:
        params.append({"name": "value", "value": dev.value})
    params.extend({"name": k, "value": v} for k, v in dev.params.items())

    connections = [{"portname": pin_name, "target": {"sig": net_name}} for pin_name, net_name in dev.pins.items()]
    return {
        "name": dev.ref, "module": {"external": {"domain": VLSIR_PRIMITIVES_DOMAIN, "name": prim_name}},
        "parameters": params, "connections": connections,
    }


def _subinst_to_vlsir_instance_dict(inst: Instance) -> dict[str, Any]:
    return {
        "name": inst.name,
        "module": {"local": inst.module_name},
        "parameters": [{"name": k, "value": v} for k, v in inst.param_bindings.items()],
        "connections": [{"portname": p, "target": {"sig": n}} for p, n in inst.pin_bindings.items()],
    }


def _module_to_vlsir_dict(mod: Module) -> dict[str, Any]:
    signals = [{"name": s, "width": 1} for s in _collect_module_signals(mod)]
    ports = [
        {"direction": _DIR_TO_VLSIR.get(port.direction, "INOUT"), "signal": port.name, "category": port.category}
        for port in mod.ports.values()
    ]
    parameters = [{"name": k, "value": v} for k, v in mod.params.items()]
    instances = [_device_to_vlsir_instance_dict(d) for d in mod.devices.values()]
    instances.extend(_subinst_to_vlsir_instance_dict(i) for i in mod.instances.values())
    return {"name": mod.name, "ports": ports, "signals": signals, "parameters": parameters, "instances": instances}


def design_to_vlsir_dict(design: Design, *, domain: str = "cktir") -> dict[str, Any]:
    """Convert a validated CktIR Design into a canonical VLSIR Package dictionary."""
    if not design.ok:
        msgs = "; ".join(f"{d.code}: {d.message}" for d in design.diagnostics if d.severity == "error")
        raise ValueError(f"Cannot convert invalid design to VLSIR: {msgs}")
    ordered_names = [m for m in design.modules if m != design.root.name] + [design.root.name]
    return {
        "domain": domain,
        "top": design.root.name,
        "modules": [_module_to_vlsir_dict(design.modules[m]) for m in ordered_names],
    }


def _vlsir_conns(inst: Mapping[str, Any]) -> dict[str, str]:
    return {
        str(c["portname"]): str((c.get("target") or {}).get("sig") or (c.get("target") or {}).get("signal") or "")
        for c in (inst.get("connections") or [])
    }


def vlsir_dict_to_design(pkg_dict: Mapping[str, Any], *, top_module: str = "") -> Design:
    """Reconstruct a CktIR Design directly into AST objects from a canonical VLSIR Package dict."""
    raw_modules = list(pkg_dict.get("modules") or [])
    if not raw_modules:
        raise ValueError("VLSIR package contains no modules.")

    modules_map: dict[str, Module] = {}
    for m in raw_modules:
        mname = str(m["name"])
        ports = {
            str(p["signal"]): Port(
                name=str(p["signal"]),
                direction=_VLSIR_TO_DIR.get(str(p.get("direction", "INOUT")).upper(), "inout"),
                category=str(p.get("category") or "signal").strip() or "signal",
            )
            for p in (m.get("ports") or [])
        }
        params = {str(p["name"]): str(p["value"]) for p in (m.get("parameters") or [])}
        devices: dict[str, Device] = {}
        instances: dict[str, Instance] = {}
        for inst in m.get("instances") or []:
            ref, mod_ref = str(inst["name"]), inst.get("module") or {}
            conns = _vlsir_conns(inst)
            raw_params = {str(p["name"]): str(p["value"]) for p in (inst.get("parameters") or [])}
            if "external" in mod_ref:
                prim = str(mod_ref["external"]["name"]).lower()
                kind = raw_params.pop("cktir_kind", _VLSIR_PRIM_TO_CKTIR_KIND.get(prim, "res"))
                variant = raw_params.pop("cktir_variant", "")
                value = raw_params.pop("value", None)
                devices[ref] = Device(ref=ref, kind=kind, variant=variant, pins=conns, value=value, params=raw_params)
            elif "local" in mod_ref:
                instances[ref] = Instance(
                    name=ref, module_name=str(mod_ref["local"]), pin_bindings=conns, param_bindings=raw_params,
                )
        modules_map[mname] = Module(name=mname, kind="module", params=params, ports=ports, devices=devices, instances=instances)

    root_name = top_module or str(pkg_dict.get("top") or raw_modules[-1]["name"])
    if root_name not in modules_map:
        raise KeyError(f"Top module '{root_name}' not found in VLSIR package (available: {sorted(modules_map)}).")
    return Design(root=modules_map[root_name], modules=modules_map)


def design_to_vlsir_package(design: Design, *, domain: str = "cktir") -> Any:
    """Convert a CktIR Design into a live `vlsir.circuit_pb2.Package` Protobuf message."""
    circuit_pb2 = _import_vlsir_circuit_pb2()
    pkg_dict = design_to_vlsir_dict(design, domain=domain)
    pkg = circuit_pb2.Package(domain=pkg_dict["domain"])
    dir_enum = {
        "INPUT": circuit_pb2.Port.Direction.INPUT,
        "OUTPUT": circuit_pb2.Port.Direction.OUTPUT,
        "INOUT": circuit_pb2.Port.Direction.INOUT,
    }
    for m in pkg_dict["modules"]:
        pb_mod = pkg.modules.add(name=m["name"])
        for sig in m["signals"]:
            pb_mod.signals.add(name=sig["name"], width=sig["width"])
        for port in m["ports"]:
            pb_mod.ports.add(
                direction=dir_enum.get(port["direction"], circuit_pb2.Port.Direction.INOUT),
                signal=port["signal"],
            )
        for p in m["parameters"]:
            pb_mod.parameters.add(name=p["name"]).value.string_value = str(p["value"])
        for inst in m["instances"]:
            pb_inst = pb_mod.instances.add(name=inst["name"])
            if "external" in inst["module"]:
                pb_inst.module.external.domain = inst["module"]["external"]["domain"]
                pb_inst.module.external.name = inst["module"]["external"]["name"]
            else:
                pb_inst.module.local = inst["module"]["local"]
            for p in inst["parameters"]:
                pb_inst.parameters.add(name=p["name"]).value.string_value = str(p["value"])
            for conn in inst["connections"]:
                pb_inst.connections.add(portname=conn["portname"]).target.sig = conn["target"]["sig"]
    return pkg


def _pb_param_str(p: Any) -> str:
    return str(
        getattr(p.value, "string_value", "")
        or getattr(p.value, "literal", "")
        or getattr(p.value, "double_value", "")
    )


def vlsir_package_to_design(pkg: Any, *, top_module: str = "") -> Design:
    """Convert a live `vlsir.circuit_pb2.Package` Protobuf message into a CktIR Design."""
    modules_list: list[dict[str, Any]] = []
    for pb_mod in pkg.modules:
        ports = [{"direction": str(p.direction), "signal": str(p.signal)} for p in pb_mod.ports]
        signals = [{"name": str(s.name), "width": int(s.width or 1)} for s in pb_mod.signals]
        params = [{"name": str(p.name), "value": _pb_param_str(p)} for p in pb_mod.parameters]
        instances: list[dict[str, Any]] = []
        for pb_inst in pb_mod.instances:
            if pb_inst.module.WhichOneof("to") == "external":
                mod_ref: dict[str, Any] = {
                    "external": {"domain": str(pb_inst.module.external.domain), "name": str(pb_inst.module.external.name)}
                }
            else:
                mod_ref = {"local": str(pb_inst.module.local)}
            iparams = [{"name": str(p.name), "value": _pb_param_str(p)} for p in pb_inst.parameters]
            conns = [{"portname": str(c.portname), "target": {"sig": str(c.target.sig)}} for c in pb_inst.connections]
            instances.append({"name": str(pb_inst.name), "module": mod_ref, "parameters": iparams, "connections": conns})
        modules_list.append(
            {"name": str(pb_mod.name), "ports": ports, "signals": signals, "parameters": params, "instances": instances}
        )
    return vlsir_dict_to_design(
        {"domain": str(getattr(pkg, "domain", "cktir")), "modules": modules_list},
        top_module=top_module,
    )


def export_vlsir_proto(design: Design, out_path: str | Path, *, domain: str = "cktir") -> Path:
    """Serialize a CktIR Design to a binary VLSIR `.pb` file (requires `cktir[vlsir]`)."""
    pkg = design_to_vlsir_package(design, domain=domain)
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(pkg.SerializeToString())
    return target


def import_vlsir_proto(proto_path: str | Path, *, top_module: str = "") -> Design:
    """Load a binary VLSIR `.pb` file into a CktIR Design (requires `cktir[vlsir]`)."""
    circuit_pb2 = _import_vlsir_circuit_pb2()
    pkg = circuit_pb2.Package()
    pkg.ParseFromString(Path(proto_path).read_bytes())
    return vlsir_package_to_design(pkg, top_module=top_module)
