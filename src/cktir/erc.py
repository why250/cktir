"""Static Electrical Rules Check (ERC) and semantic linter for CktIR designs."""
from __future__ import annotations

import re
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter

from .model import Design, Diagnostic, Module

_EXPR_BLOCK_RE = re.compile(r"\{([^{}]+)\}")
_IDENT_RE = re.compile(r"(?<![A-Za-z0-9_.])([A-Za-z_][A-Za-z0-9_]*)")
_GROUND_NETS = frozenset({"0", "GND", "gnd"})
_SAFE_EXPR_BUILTINS = frozenset(
    {
        "abs", "acos", "asin", "atan", "atan2", "ceil", "cos", "cosh", "e", "exp", "floor", "int", "ln", "log",
        "log10", "max", "min", "pi", "pow", "pwr", "round", "sgn", "sin", "sinh", "sqrt", "tan", "tanh",
    }
)


def _referenced_params(raw_val: str) -> list[str]:
    """Extract parameter identifiers referenced inside `{...}` expressions."""
    refs: list[str] = []
    for expr in _EXPR_BLOCK_RE.findall(raw_val):
        for ident in _IDENT_RE.findall(expr):
            if ident.lower() not in _SAFE_EXPR_BUILTINS:
                refs.append(ident)
    return refs


def _check_params(mod: Module, design: Design, diagnostics: list[Diagnostic]) -> None:
    defined = set(mod.params.keys())

    # Check internal parameter cross-references and dependency cycles
    param_sorter: TopologicalSorter[str] = TopologicalSorter()
    for pname, pval in mod.params.items():
        deps: list[str] = []
        for ident in _referenced_params(pval):
            if ident not in defined:
                diagnostics.append(
                    Diagnostic(
                        "UNDEFINED_PARAM", "error", f"Parameter '{pname}' references undefined parameter '{ident}'.",
                        f"{mod.name}.params.{pname}",
                    )
                )
            else:
                deps.append(ident)
        param_sorter.add(pname, *deps)
    try:
        param_sorter.prepare()
    except CycleError as exc:
        cycle_nodes = exc.args[1] if len(exc.args) > 1 else []
        cycle_str = " -> ".join(str(n) for n in cycle_nodes)
        diagnostics.append(
            Diagnostic(
                "CYCLIC_PARAM", "error", f"Cyclic parameter dependency detected: {cycle_str}.", f"{mod.name}.params",
            )
        )

    # Check parameter references in devices
    for dev in mod.devices.values():
        loc = f"{mod.name}.devices.{dev.ref}"
        values_to_scan: list[str] = []
        if dev.value is not None:
            values_to_scan.append(dev.value)
        values_to_scan.extend(dev.params.values())
        for val in values_to_scan:
            for ident in _referenced_params(val):
                if ident not in defined:
                    diagnostics.append(
                        Diagnostic(
                            "UNDEFINED_PARAM", "error",
                            f"Device '{dev.ref}' references undefined parameter '{ident}'.", loc,
                        )
                    )

    # Check parameter references & overrides in instances
    for inst in mod.instances.values():
        loc = f"{mod.name}.instances.{inst.name}"
        target = design.modules.get(inst.module_name)
        for pkey, pval in inst.param_bindings.items():
            for ident in _referenced_params(pval):
                if ident not in defined:
                    diagnostics.append(
                        Diagnostic(
                            "UNDEFINED_PARAM",
                            "error",
                            f"Instance '{inst.name}' binding '${pkey}' references undefined parameter '{ident}'.",
                            loc,
                        )
                    )
            if target is not None and pkey not in target.params:
                diagnostics.append(
                    Diagnostic(
                        "UNKNOWN_INSTANCE_PARAM",
                        "error",
                        f"Instance '{inst.name}' overrides parameter '{pkey}' not declared in module '{target.name}'.",
                        loc,
                    )
                )


def _check_constraints(mod: Module, diagnostics: list[Diagnostic]) -> None:
    match_groups = mod.constraints.get("match")
    if not isinstance(match_groups, list):
        return
    for idx, group in enumerate(match_groups):
        loc = f"{mod.name}.constraints.match[{idx}]"
        if not isinstance(group, list) or len(group) < 2:
            diagnostics.append(
                Diagnostic(
                    "INVALID_MATCH_GROUP", "warning",
                    f"Match group at index {idx} should contain at least 2 device references.", loc,
                )
            )
            continue
        kinds: set[str] = set()
        for ref in group:
            ref_str = str(ref)
            dev = mod.devices.get(ref_str)
            if dev is None:
                diagnostics.append(
                    Diagnostic(
                        "MATCH_UNKNOWN_DEVICE", "error", f"Match constraint references unknown device '{ref_str}'.",
                        loc,
                    )
                )
            else:
                kinds.add(dev.kind)
        if len(kinds) > 1:
            diagnostics.append(
                Diagnostic(
                    "MATCH_KIND_MISMATCH", "warning",
                    f"Match group {group} mixes different device kinds: {sorted(kinds)}.", loc,
                )
            )


def _check_connectivity(mod: Module, design: Design, diagnostics: list[Diagnostic]) -> None:
    # Map net -> list of (endpoint_label, is_instance_out_port)
    net_endpoints: dict[str, list[tuple[str, bool]]] = defaultdict(list)

    ind_refs = {d.ref.lower() for d in mod.devices.values() if d.kind == "ind"}
    for dev in mod.devices.values():
        if dev.kind == "mutual":
            for key in ("l1", "l2"):
                lref = dev.params.get(key, "").strip()
                if not lref:
                    diagnostics.append(Diagnostic("MUTUAL_MISSING_INDUCTOR", "error", f"Mutual '{dev.ref}' missing '{key}'.", f"{mod.name}.devices.{dev.ref}"))
                elif ind_refs and lref.lower() not in ind_refs:
                    diagnostics.append(Diagnostic("MUTUAL_UNKNOWN_INDUCTOR", "warning", f"Mutual '{dev.ref}' references unknown inductor '{lref}'.", f"{mod.name}.devices.{dev.ref}"))
        for pin, net in dev.pins.items():
            net_endpoints[net].append((f"{dev.ref}.{pin}", False))

    for inst in mod.instances.values():
        target = design.modules.get(inst.module_name)
        for port_name, net in inst.pin_bindings.items():
            is_out = bool(target and port_name in target.ports and target.ports[port_name].direction == "out")
            net_endpoints[net].append((f"{inst.name}.{port_name}", is_out))

    if mod.kind == "blackbox" and (mod.devices or mod.instances):
        diagnostics.append(
            Diagnostic(
                "NONEMPTY_BLACKBOX", "error",
                f"Blackbox module '{mod.name}' must not declare devices or instances.", mod.name,
            )
        )
    # Unused declared ports (modules only; skip empty external blackbox/stdcell stubs)
    is_blackbox_stub = (
        mod.kind == "blackbox"
        or (bool(mod.hints.get("pdk_stdcell") or mod.hints.get("blackbox")) and not mod.devices and not mod.instances)
    )
    if mod.kind == "module" and not is_blackbox_stub:
        for port_name in mod.ports:
            if port_name not in net_endpoints:
                diagnostics.append(
                    Diagnostic(
                        "UNUSED_PORT",
                        "warning",
                        f"Port '{port_name}' is declared but not connected to any device or instance.",
                        f"{mod.name}.ports.{port_name}",
                    )
                )

    # Dangling single-endpoint internal nets
    for net, endpoints in sorted(net_endpoints.items()):
        if net in mod.ports or net in _GROUND_NETS:
            continue
        if len(endpoints) == 1:
            ep_label, is_inst_out = endpoints[0]
            # Open-loop testbenches commonly leave a DUT output port unconnected for probing
            if mod.kind == "testbench" and is_inst_out:
                continue
            diagnostics.append(
                Diagnostic(
                    "DANGLING_NET",
                    "warning",
                    f"Net '{net}' is connected to only one terminal ({ep_label}); possible typo or floating node.",
                    f"{mod.name}.nets.{net}",
                )
            )

    # Implicit MOSFET bulk rail check
    known_nets = set(net_endpoints.keys()) | set(mod.ports.keys())
    for dev in mod.devices.values():
        if dev.kind in ("nmos", "pmos") and "B" not in dev.pins and "SUB" not in dev.pins:
            default_rail = "VSS" if dev.kind == "nmos" else "VDD"
            if default_rail not in known_nets:
                diagnostics.append(
                    Diagnostic(
                        "IMPLICIT_BULK_RAIL",
                        "warning",
                        f"MOSFET '{dev.ref}' omits bulk pin 'B='; default rail '{default_rail}' does not exist in module '{mod.name}'.",
                        f"{mod.name}.devices.{dev.ref}",
                    )
                )


def lint_design(design: Design, *, max_devices_per_module: int = 100) -> list[Diagnostic]:
    """Run static ERC, parameter-scope, constraint, and package-size checks on all modules."""
    new_diags: list[Diagnostic] = []
    for mod in design.modules.values():
        _check_params(mod, design, new_diags)
        _check_constraints(mod, new_diags)
        _check_connectivity(mod, design, new_diags)
        if mod.semantics:
            from .semantics import audit_semantics
            new_diags.extend(audit_semantics(mod, include_advisories=False).diagnostics)
        if mod.kind == "module" and len(mod.devices) > max_devices_per_module:
            new_diags.append(
                Diagnostic(
                    "MODULE_TOO_LARGE",
                    "warning",
                    f"Module '{mod.name}' has {len(mod.devices)} devices (limit {max_devices_per_module}); consider splitting into submodules.",
                    f"{mod.name}.devices",
                )
            )
    return new_diags
