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

from .model import DEVICE_SPECS, Design, Device, Instance, Module
from .parser import parse_design_dict

VLSIR_PRIMITIVES_DOMAIN = "vlsir.primitives"

_CKTIR_KIND_TO_VLSIR_PRIM: dict[str, str] = {
    "res": "resistor",
    "cap": "capacitor",
    "ind": "inductor",
    "nmos": "mos",
    "pmos": "mos",
    "npn": "bipolar",
    "pnp": "bipolar",
    "diode": "diode",
    "vsrc": "vdc",
    "isrc": "isource",
    "vcvs": "vcvs",
    "vccs": "vccs",
    "ccvs": "ccvs",
    "cccs": "cccs",
}

_VLSIR_PRIM_TO_CKTIR_KIND: dict[str, str] = {
    "resistor": "res",
    "capacitor": "cap",
    "inductor": "ind",
    "mos": "nmos",
    "bipolar": "npn",
    "diode": "diode",
    "vdc": "vsrc",
    "vac": "vsrc",
    "vpulse": "vsrc",
    "vsin": "vsrc",
    "vpwl": "vsrc",
    "isource": "isrc",
    "vcvs": "vcvs",
    "vccs": "vccs",
    "ccvs": "ccvs",
    "cccs": "cccs",
}

_DIR_TO_VLSIR: dict[str, str] = {
    "in": "INPUT",
    "out": "OUTPUT",
    "inout": "INOUT",
}

_VLSIR_TO_DIR: dict[str, str] = {
    "INPUT": "in",
    "OUTPUT": "out",
    "INOUT": "inout",
    "NONE": "inout",
    "0": "inout",
    "1": "in",
    "2": "out",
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

    params: list[dict[str, str]] = [
        {"name": "cktir_kind", "value": dev.kind},
    ]
    if dev.variant:
        params.append({"name": "cktir_variant", "value": dev.variant})
    if dev.value is not None:
        params.append({"name": "value", "value": dev.value})
    for k, v in dev.params.items():
        params.append({"name": k, "value": v})

    connections = [
        {"portname": pin_name, "target": {"sig": net_name}}
        for pin_name, net_name in dev.pins.items()
    ]
    return {
        "name": dev.ref,
        "module": {"external": {"domain": VLSIR_PRIMITIVES_DOMAIN, "name": prim_name}},
        "parameters": params,
        "connections": connections,
    }


def _subinst_to_vlsir_instance_dict(inst: Instance) -> dict[str, Any]:
    params = [{"name": k, "value": v} for k, v in inst.param_bindings.items()]
    connections = [
        {"portname": port_name, "target": {"sig": net_name}}
        for port_name, net_name in inst.pin_bindings.items()
    ]
    return {
        "name": inst.name,
        "module": {"local": inst.module_name},
        "parameters": params,
        "connections": connections,
    }


def _module_to_vlsir_dict(mod: Module) -> dict[str, Any]:
    signals = [{"name": s, "width": 1} for s in _collect_module_signals(mod)]
    ports = [
        {
            "direction": _DIR_TO_VLSIR.get(port.direction, "INOUT"),
            "signal": port.name,
            "category": port.category,
        }
        for port in mod.ports.values()
    ]
    parameters = [{"name": k, "value": v} for k, v in mod.params.items()]
    instances = [_device_to_vlsir_instance_dict(d) for d in mod.devices.values()]
    instances.extend(_subinst_to_vlsir_instance_dict(i) for i in mod.instances.values())
    return {
        "name": mod.name,
        "ports": ports,
        "signals": signals,
        "parameters": parameters,
        "instances": instances,
    }


def design_to_vlsir_dict(design: Design, *, domain: str = "cktir") -> dict[str, Any]:
    """Convert a validated CktIR Design into a canonical VLSIR Package dictionary."""
    if not design.ok:
        msgs = "; ".join(f"{d.code}: {d.message}" for d in design.diagnostics if d.severity == "error")
        raise ValueError(f"Cannot convert invalid design to VLSIR: {msgs}")
    # Order submodules bottom-up with root last
    ordered_names = [m for m in design.modules if m != design.root.name] + [design.root.name]
    return {
        "domain": domain,
        "top": design.root.name,
        "modules": [_module_to_vlsir_dict(design.modules[m]) for m in ordered_names],
    }


def _format_cktir_device_from_vlsir(inst_dict: Mapping[str, Any]) -> tuple[str, str]:
    ref = str(inst_dict["name"])
    ext = inst_dict["module"]["external"]
    prim_name = str(ext["name"]).lower()
    raw_params = {str(p["name"]): str(p["value"]) for p in (inst_dict.get("parameters") or [])}

    kind = raw_params.pop("cktir_kind", _VLSIR_PRIM_TO_CKTIR_KIND.get(prim_name, "res"))
    variant = raw_params.pop("cktir_variant", "")
    value = raw_params.pop("value", None)

    pin_map: dict[str, str] = {}
    for conn in inst_dict.get("connections") or []:
        pname = str(conn["portname"])
        target = conn.get("target") or {}
        net = str(target.get("sig") or target.get("signal") or "")
        pin_map[pname] = net

    spec = DEVICE_SPECS[kind]
    pos_tokens = [pin_map[p] for p in spec.positional_pins if p in pin_map]
    opt_tokens = [f"{p}={pin_map[p]}" for p in spec.optional_pins if p in pin_map]
    # Also include any non-standard pin names if present
    known = set(spec.positional_pins) | set(spec.optional_pins)
    extra_tokens = [f"{p}={n}" for p, n in pin_map.items() if p not in known]

    head = f"{kind}.{variant}" if variant else kind
    pins_str = " ".join([*pos_tokens, *opt_tokens, *extra_tokens])
    tail_tokens: list[str] = []
    if value is not None:
        tail_tokens.append(value)
    for k, v in raw_params.items():
        tail_tokens.append(f"{k}={v}")
    decl = f"{head} ({pins_str})" + (f" {' '.join(tail_tokens)}" if tail_tokens else "")
    return ref, decl


def _format_cktir_instance_from_vlsir(inst_dict: Mapping[str, Any]) -> tuple[str, str]:
    ref = str(inst_dict["name"])
    mod_name = str(inst_dict["module"]["local"])
    conn_tokens: list[str] = []
    for conn in inst_dict.get("connections") or []:
        pname = str(conn["portname"])
        target = conn.get("target") or {}
        net = str(target.get("sig") or target.get("signal") or "")
        conn_tokens.append(f"{pname}={net}")
    param_tokens = [f"${p['name']}={p['value']}" for p in (inst_dict.get("parameters") or [])]
    decl = f"{mod_name} ({' '.join(conn_tokens)})" + (f" {' '.join(param_tokens)}" if param_tokens else "")
    return ref, decl


def vlsir_dict_to_design(pkg_dict: Mapping[str, Any], *, top_module: str = "") -> Design:
    """Reconstruct a CktIR Design from a canonical VLSIR Package dictionary."""
    raw_modules = list(pkg_dict.get("modules") or [])
    if not raw_modules:
        raise ValueError("VLSIR package contains no modules.")

    mod_docs: dict[str, dict[str, Any]] = {}
    for m in raw_modules:
        mname = str(m["name"])
        ports_doc: dict[str, str] = {}
        for p in m.get("ports") or []:
            pname = str(p["signal"])
            pdir = _VLSIR_TO_DIR.get(str(p.get("direction", "INOUT")).upper(), "inout")
            cat = str(p.get("category") or "").strip()
            ports_doc[pname] = f"{pdir} {cat}".strip()

        params_doc = {str(p["name"]): str(p["value"]) for p in (m.get("parameters") or [])}
        devices_doc: dict[str, str] = {}
        instances_doc: dict[str, str] = {}
        for inst in m.get("instances") or []:
            mod_ref = inst.get("module") or {}
            if "external" in mod_ref:
                ref, decl = _format_cktir_device_from_vlsir(inst)
                devices_doc[ref] = decl
            elif "local" in mod_ref:
                ref, decl = _format_cktir_instance_from_vlsir(inst)
                instances_doc[ref] = decl

        mod_docs[mname] = {
            "$schema": "cktir/v0.2",
            "module": mname,
            "kind": "module",
            "params": params_doc,
            "ports": ports_doc,
            "devices": devices_doc,
            "instances": instances_doc,
        }

    root_name = top_module or str(pkg_dict.get("top") or raw_modules[-1]["name"])
    if root_name not in mod_docs:
        raise KeyError(f"Top module '{root_name}' not found in VLSIR package (available: {sorted(mod_docs)}).")

    # Build Design directly via parse_design_dict for each module and stitch hierarchy
    if len(mod_docs) == 1:
        return parse_design_dict(mod_docs[root_name])

    # Multi-module: parse each module and assemble Design cleanly via temporary virtual resolver
    modules_map: dict[str, Module] = {}
    diagnostics = []
    for mname, mdoc in mod_docs.items():
        # Strip cross-module instances temporarily to parse devices/ports/params, then attach Instance ASTs
        solo = dict(mdoc)
        solo["instances"] = {}
        sub_design = parse_design_dict(solo)
        mod = sub_design.root
        # Parse instances directly from mdoc
        for iref, idecl in mdoc["instances"].items():
            # Parse "<MOD> (P1=N1 ...) [$K=V ...]"
            head_part, rest = idecl.split("(", 1)
            conns_part, tail_part = rest.split(")", 1)
            conns = {}
            for tok in conns_part.split():
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    conns[k] = v
            iparams = {}
            for tok in tail_part.split():
                if tok.startswith("$") and "=" in tok:
                    k, v = tok[1:].split("=", 1)
                    iparams[k] = v
            mod.instances[iref] = Instance(name=iref, module_name=head_part.strip(), pin_bindings=conns, param_bindings=iparams)
        modules_map[mname] = mod
        diagnostics.extend(sub_design.diagnostics)

    return Design(root=modules_map[root_name], modules=modules_map, diagnostics=diagnostics)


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
            param_msg = pb_mod.parameters.add(name=p["name"])
            param_msg.value.string_value = str(p["value"])
        for inst in m["instances"]:
            pb_inst = pb_mod.instances.add(name=inst["name"])
            if "external" in inst["module"]:
                pb_inst.module.external.domain = inst["module"]["external"]["domain"]
                pb_inst.module.external.name = inst["module"]["external"]["name"]
            else:
                pb_inst.module.local = inst["module"]["local"]
            for p in inst["parameters"]:
                pm = pb_inst.parameters.add(name=p["name"])
                pm.value.string_value = str(p["value"])
            for conn in inst["connections"]:
                cm = pb_inst.connections.add(portname=conn["portname"])
                cm.target.sig = conn["target"]["sig"]
    return pkg


def vlsir_package_to_design(pkg: Any, *, top_module: str = "") -> Design:
    """Convert a live `vlsir.circuit_pb2.Package` Protobuf message into a CktIR Design."""
    modules_list: list[dict[str, Any]] = []
    for pb_mod in pkg.modules:
        ports = [
            {"direction": str(p.direction), "signal": str(p.signal)}
            for p in pb_mod.ports
        ]
        signals = [{"name": str(s.name), "width": int(s.width or 1)} for s in pb_mod.signals]
        params = [
            {
                "name": str(p.name),
                "value": str(
                    getattr(p.value, "string_value", "")
                    or getattr(p.value, "literal", "")
                    or getattr(p.value, "double_value", "")
                ),
            }
            for p in pb_mod.parameters
        ]
        instances: list[dict[str, Any]] = []
        for pb_inst in pb_mod.instances:
            if pb_inst.module.WhichOneof("to") == "external":
                mod_ref: dict[str, Any] = {
                    "external": {
                        "domain": str(pb_inst.module.external.domain),
                        "name": str(pb_inst.module.external.name),
                    }
                }
            else:
                mod_ref = {"local": str(pb_inst.module.local)}
            iparams = [
                {
                    "name": str(p.name),
                    "value": str(
                        getattr(p.value, "string_value", "")
                        or getattr(p.value, "literal", "")
                        or getattr(p.value, "double_value", "")
                    ),
                }
                for p in pb_inst.parameters
            ]
            conns = [
                {"portname": str(c.portname), "target": {"sig": str(c.target.sig)}}
                for c in pb_inst.connections
            ]
            instances.append(
                {"name": str(pb_inst.name), "module": mod_ref, "parameters": iparams, "connections": conns}
            )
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
