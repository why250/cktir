"""Layout constraint bridge (ALIGN .const.json, KLayout manifest, Netgen LVS deck) for CktIR."""
from __future__ import annotations

import stat
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .backend import emit_netlist
from .model import Design, Module
from .motifs import classify_rails, detect_motifs

ALIGN_VALID_CONSTRAINTS = frozenset(
    {
        "PowerPorts",
        "GroundPorts",
        "ClockPorts",
        "SymmetricBlocks",
        "SymmetricNets",
        "GroupBlocks",
        "Order",
        "AlignInOrder",
        "SameTemplate",
        "DoNotIdentify",
    }
)


def _select_module(design: Design, module_name: str = "") -> Module:
    if module_name:
        if module_name not in design.modules:
            raise KeyError(f"Module '{module_name}' not found in design (available: {sorted(design.modules)}).")
        return design.modules[module_name]
    return design.root


def _extract_symmetry_and_groups(
    mod: Module,
) -> tuple[list[list[str]], list[tuple[str, str]], list[dict[str, Any]]]:
    """Derive deduplicated SymmetricBlocks pairs, SymmetricNets pairs, and GroupBlocks from match + motifs."""
    power_rails, ground_rails = classify_rails(mod)
    all_rails = power_rails | ground_rails

    seen_pairs: set[tuple[str, str]] = set()
    sym_pairs: list[list[str]] = []
    seen_net_pairs: set[tuple[str, str]] = set()
    sym_nets: list[tuple[str, str]] = []
    groups: list[dict[str, Any]] = []
    group_counter: dict[str, int] = {}

    def _add_pair(a: str, b: str) -> None:
        if a == b or a not in mod.devices or b not in mod.devices:
            return
        key = (a, b) if a < b else (b, a)
        if key not in seen_pairs:
            seen_pairs.add(key)
            sym_pairs.append([key[0], key[1]])
            # Infer paired signal nets on matching pins (e.g. G/D of diff pair or cross-coupled pair)
            da, db = mod.devices[key[0]], mod.devices[key[1]]
            if da.kind == db.kind:
                for pin in ("G", "D", "S", "B", "P", "N", "N1", "N2"):
                    na, nb = da.pins.get(pin), db.pins.get(pin)
                    if na and nb and na != nb and na not in all_rails and nb not in all_rails:
                        nkey = (na, nb) if na < nb else (nb, na)
                        if nkey not in seen_net_pairs:
                            seen_net_pairs.add(nkey)
                            sym_nets.append(nkey)

    # 1. Explicit constraints.match groups
    raw_match = mod.constraints.get("match") if isinstance(mod.constraints, Mapping) else None
    if isinstance(raw_match, Sequence):
        for grp in raw_match:
            if not isinstance(grp, Sequence) or isinstance(grp, str):
                continue
            members = [str(m) for m in grp if str(m) in mod.devices]
            if len(members) == 2:
                _add_pair(members[0], members[1])
            elif len(members) > 2:
                # Pair sequentially (m0,m1), (m2,m3)... and group the matched bank
                for i in range(0, len(members) - 1, 2):
                    _add_pair(members[i], members[i + 1])
                idx = group_counter.get("MATCH", 0) + 1
                group_counter["MATCH"] = idx
                groups.append(
                    {
                        "constraint": "GroupBlocks",
                        "instances": members,
                        "instance_name": f"X_MATCH_{idx}",
                    }
                )

    # 2. Motif-detected analog symmetry (diff_pair, current_mirror, cross_coupled_pair)
    for motif in detect_motifs(mod):
        devs = [d for d in motif.devices if d in mod.devices]
        if motif.kind in ("diff_pair", "current_mirror", "cross_coupled_pair") and len(devs) >= 2:
            _add_pair(devs[0], devs[1])
            tag = motif.kind.upper()
            idx = group_counter.get(tag, 0) + 1
            group_counter[tag] = idx
            groups.append(
                {
                    "constraint": "GroupBlocks",
                    "instances": devs,
                    "instance_name": f"X_{tag}_{idx}",
                }
            )

    return sym_pairs, sym_nets, groups


def export_align_constraints(design: Design, *, module_name: str = "") -> list[dict[str, Any]]:
    """Translate CktIR constraints.match, analog motifs, and rails into ALIGN .const.json format."""
    mod = _select_module(design, module_name)
    power_rails, ground_rails = classify_rails(mod)
    port_names = set(mod.ports.keys())

    constraints: list[dict[str, Any]] = []
    power_ports = sorted(p for p in power_rails if p in port_names)
    ground_ports = sorted(g for g in ground_rails if g in port_names)
    clock_ports = sorted(
        p.name
        for p in mod.ports.values()
        if p.category == "clock" or p.name.upper().startswith(("CLK", "PHI"))
    )

    if power_ports:
        constraints.append({"constraint": "PowerPorts", "ports": power_ports})
    if ground_ports:
        constraints.append({"constraint": "GroundPorts", "ports": ground_ports})
    if clock_ports:
        constraints.append({"constraint": "ClockPorts", "ports": clock_ports})

    sym_pairs, sym_nets, groups = _extract_symmetry_and_groups(mod)
    if sym_pairs:
        constraints.append(
            {
                "constraint": "SymmetricBlocks",
                "direction": "V",
                "pairs": sym_pairs,
            }
        )
    for na, nb in sym_nets:
        constraints.append(
            {
                "constraint": "SymmetricNets",
                "direction": "V",
                "net1": na,
                "net2": nb,
            }
        )
    constraints.extend(groups)
    return constraints


def validate_align_constraints(constraints: Sequence[Mapping[str, Any]]) -> list[str]:
    """Validate an ALIGN .const.json list against ALIGN's structural schema. Returns error messages."""
    errors: list[str] = []
    for idx, item in enumerate(constraints):
        ctype = str(item.get("constraint") or "")
        if ctype not in ALIGN_VALID_CONSTRAINTS:
            errors.append(f"[{idx}] Unknown ALIGN constraint '{ctype}'.")
            continue
        if ctype in ("PowerPorts", "GroundPorts", "ClockPorts"):
            ports = item.get("ports")
            if not isinstance(ports, list) or not ports or not all(isinstance(p, str) and p for p in ports):
                errors.append(f"[{idx}] {ctype} requires a non-empty list of port strings.")
        elif ctype == "SymmetricBlocks":
            if item.get("direction") not in ("V", "H"):
                errors.append(f"[{idx}] SymmetricBlocks direction must be 'V' or 'H'.")
            pairs = item.get("pairs")
            if not isinstance(pairs, list) or not pairs:
                errors.append(f"[{idx}] SymmetricBlocks requires a non-empty 'pairs' list.")
            else:
                for p in pairs:
                    if not isinstance(p, list) or len(p) not in (1, 2) or not all(isinstance(x, str) and x for x in p):
                        errors.append(f"[{idx}] SymmetricBlocks pair {p!r} must be a 1- or 2-element string list.")
        elif ctype == "SymmetricNets":
            if item.get("direction") not in ("V", "H"):
                errors.append(f"[{idx}] SymmetricNets direction must be 'V' or 'H'.")
            if not isinstance(item.get("net1"), str) or not item.get("net1"):
                errors.append(f"[{idx}] SymmetricNets requires non-empty string 'net1'.")
            if not isinstance(item.get("net2"), str) or not item.get("net2"):
                errors.append(f"[{idx}] SymmetricNets requires non-empty string 'net2'.")
        elif ctype == "GroupBlocks":
            insts = item.get("instances")
            if not isinstance(insts, list) or len(insts) < 2 or not all(isinstance(x, str) and x for x in insts):
                errors.append(f"[{idx}] GroupBlocks requires >=2 instance names.")
            if not isinstance(item.get("instance_name"), str) or not item.get("instance_name"):
                errors.append(f"[{idx}] GroupBlocks requires non-empty 'instance_name'.")
    return errors


def export_klayout_constraints(design: Design, *, module_name: str = "") -> dict[str, Any]:
    """Export a KLayout-oriented physical constraint manifest from CktIR topology & match rules."""
    mod = _select_module(design, module_name)
    power_rails, ground_rails = classify_rails(mod)
    sym_pairs, sym_nets, groups = _extract_symmetry_and_groups(mod)
    clock_nets = sorted(
        p.name for p in mod.ports.values() if p.category == "clock" or p.name.upper().startswith(("CLK", "PHI"))
    )
    return {
        "$schema": "cktir/klayout-constraints/v0.1",
        "module": mod.name,
        "rails": {
            "power": sorted(power_rails),
            "ground": sorted(ground_rails),
            "clock": clock_nets,
        },
        "symmetry_pairs": [{"axis": "V", "devices": pair} for pair in sym_pairs],
        "symmetric_nets": [{"axis": "V", "net1": a, "net2": b} for a, b in sym_nets],
        "groups": [
            {"name": g["instance_name"], "devices": g["instances"]}
            for g in groups
        ],
        "device_count": len(mod.devices),
        "instance_count": len(mod.instances),
    }


def export_netgen_lvs_bundle(
    design: Design,
    out_dir: str | Path,
    *,
    module_name: str = "",
    layout_spice: str = "layout.spice",
    setup_file: str = "setup.tcl",
) -> dict[str, Path]:
    """Emit a Netgen LVS comparison bundle: schematic .sch.spice, lvs_compare.tcl, and lvs_compare.sh."""
    mod = _select_module(design, module_name)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    sch_path = out / f"{mod.name.lower()}.sch.spice"
    tcl_path = out / "lvs_compare.tcl"
    sh_path = out / "lvs_compare.sh"

    # Emit clean SPICE subcircuit netlist
    sch_netlist = emit_netlist(design, backend="spice")
    sch_path.write_text(sch_netlist, encoding="utf-8")

    report_path = f"{mod.name.lower()}_lvs_report.json"
    tcl_content = (
        f"# Netgen LVS comparison script generated by CktIR for {mod.name}\n"
        f"set layout_file \"{layout_spice}\"\n"
        f"set sch_file \"{sch_path.name}\"\n"
        f"set setup_file \"{setup_file}\"\n"
        f"lvs \"${{layout_file}} {mod.name}\" \"${{sch_file}} {mod.name}\" ${{setup_file}} \"{report_path}\" -json\n"
    )
    tcl_path.write_text(tcl_content, encoding="utf-8")

    sh_content = (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f"# Run Netgen LVS for {mod.name}\n"
        'SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
        'cd "${SCRIPT_DIR}"\n'
        'netgen -batch source lvs_compare.tcl\n'
    )
    sh_path.write_text(sh_content, encoding="utf-8")
    sh_path.chmod(sh_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    return {
        "schematic_spice": sch_path,
        "tcl": tcl_path,
        "shell": sh_path,
    }
