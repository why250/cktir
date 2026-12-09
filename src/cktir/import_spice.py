"""Lossless SPICE netlist importer with statement ledger & sandboxed include checks."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .fmt import format_ckt_dict
from .parser import _tokenize_args

_PREFIX_TO_KIND: dict[str, str] = {
    "R": "res",
    "C": "cap",
    "L": "ind",
    "D": "diode",
    "E": "vcvs",
    "G": "vccs",
    "V": "vsrc",
    "I": "isrc",
}


@dataclass(frozen=True)
class StatementEntry:
    """Audit record for a single logical SPICE statement."""

    line_no: int
    fate: str  # "instance" | "definition" | "declaration" | "preserved" | "unresolved" | "refused"
    text: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"line_no": self.line_no, "fate": self.fate, "text": self.text, "detail": self.detail}


@dataclass
class StatementLedger:
    """Lossless statement coverage ledger for SPICE import auditing."""

    entries: list[StatementEntry] = field(default_factory=list)
    warnings: list[dict[str, str]] = field(default_factory=list)

    def add(self, line_no: int, fate: str, text: str, detail: str = "") -> None:
        self.entries.append(StatementEntry(line_no=line_no, fate=fate, text=text, detail=detail))

    def warn(self, code: str, message: str, location: str = "") -> None:
        self.warnings.append({"code": code, "message": message, "location": location})

    def coverage_report(self) -> dict[str, Any]:
        counts: dict[str, int] = {
            "instance": 0,
            "definition": 0,
            "declaration": 0,
            "preserved": 0,
            "unresolved": 0,
            "refused": 0,
        }
        for e in self.entries:
            counts[e.fate] = counts.get(e.fate, 0) + 1
        return {
            "code": "SPICE_IMPORT_COVERAGE",
            "total_statements": len(self.entries),
            "counts": counts,
            "complete": counts["unresolved"] == 0 and counts["refused"] == 0,
            "warnings": list(self.warnings),
        }


def _preprocess_spice_lines(text: str) -> list[tuple[int, str]]:
    """Strip comments and join SPICE `+` continuation lines while preserving 1-based line numbers."""
    logical: list[tuple[int, str]] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("*"):
            continue
        if idx == 1 and not stripped.startswith(".") and stripped[0].upper() not in "MRCLDQVIEGFX":
            continue
        if ";" in stripped:
            stripped = stripped.split(";", 1)[0].strip()
        if not stripped:
            continue
        if stripped.startswith("+") and logical:
            prev_no, prev_text = logical[-1]
            logical[-1] = (prev_no, f"{prev_text} {stripped[1:].strip()}")
        else:
            logical.append((idx, stripped))
    return logical


def _is_sandbox_safe_include(raw_path: str) -> bool:
    cleaned = raw_path.strip().strip('"').strip("'")
    if not cleaned:
        return False
    if cleaned.startswith("/") or cleaned.startswith("\\") or re.match(r"^[A-Za-z]:", cleaned):
        return False
    parts = Path(cleaned).parts
    return ".." not in parts


def _resolve_mos_kind(
    model: str,
    declared_models: Mapping[str, str],
    caller_kinds: Mapping[str, str],
) -> tuple[str, bool]:
    """Resolve MOSFET polarity from declared .model cards or caller mapping; flag if inferred."""
    mlow = model.lower()
    if mlow in ("nmos", "pmos"):
        return mlow, True
    if mlow in declared_models and declared_models[mlow] in ("nmos", "pmos"):
        return declared_models[mlow], True
    if mlow in caller_kinds and caller_kinds[mlow] in ("nmos", "pmos"):
        return caller_kinds[mlow], True
    return ("pmos" if "p" in mlow else "nmos"), False


def _parse_spice_element_line(
    line: str,
    subckt_ports: dict[str, list[str]],
    *,
    declared_models: Mapping[str, str] | None = None,
    caller_kinds: Mapping[str, str] | None = None,
) -> tuple[str, str, str, bool] | None:
    """Convert a single SPICE element line into (section, ref, cktir_decl, model_resolved)."""
    tokens = _tokenize_args(line)
    if len(tokens) < 3:
        return None
    ref = tokens[0]
    prefix = ref[0].upper()
    dec_models = declared_models or {}
    cal_kinds = caller_kinds or {}

    if prefix == "M" and len(tokens) >= 6:
        d, g, s, b, model = tokens[1:6]
        kind, resolved = _resolve_mos_kind(model, dec_models, cal_kinds)
        kv = [t for t in tokens[6:] if "=" in t]
        if model.lower() not in ("nmos", "pmos"):
            kv.insert(0, f"md={model}")
        tail = " ".join(kv)
        return ("devices", ref, f"{kind} ({d} {g} {s} B={b}) {tail}".rstrip(), resolved)

    if prefix == "Q" and len(tokens) >= 5:
        c, b, e = tokens[1:4]
        rest = tokens[4:]
        sub_net = None
        if len(rest) >= 2 and "=" not in rest[1]:
            sub_net = rest[0]
            model = rest[1]
            kv = [t for t in rest[2:] if "=" in t]
        else:
            model = rest[0]
            kv = [t for t in rest[1:] if "=" in t]
        mlow = model.lower()
        resolved = mlow in ("npn", "pnp") or mlow in dec_models or mlow in cal_kinds
        kind = dec_models.get(mlow) or cal_kinds.get(mlow) or ("pnp" if "pnp" in mlow else "npn")
        if mlow not in ("npn", "pnp"):
            kv.insert(0, f"md={model}")
        pins = f"{c} {b} {e} SUB={sub_net}" if sub_net else f"{c} {b} {e}"
        return ("devices", ref, f"{kind} ({pins}) {' '.join(kv)}".rstrip(), resolved)

    if prefix in ("R", "C", "L") and len(tokens) >= 4:
        kind = _PREFIX_TO_KIND[prefix]
        p, n = tokens[1], tokens[2]
        rest = tokens[3:]
        val_toks = [t for t in rest if "=" not in t]
        kv = [t for t in rest if "=" in t]
        val = val_toks[0] if val_toks else ""
        parts = [f"{kind} ({p} {n})"]
        if val:
            parts.append(val)
        if kv:
            parts.append(" ".join(kv))
        return ("devices", ref, " ".join(parts), True)

    if prefix == "D" and len(tokens) >= 4:
        a, k, model = tokens[1:4]
        kv = [t for t in tokens[4:] if "=" in t]
        if model.lower() != "diode":
            kv.insert(0, f"md={model}")
        return ("devices", ref, f"diode ({a} {k}) {' '.join(kv)}".rstrip(), True)

    if prefix in ("V", "I") and len(tokens) >= 4:
        kind = _PREFIX_TO_KIND[prefix]
        p, n = tokens[1], tokens[2]
        rest = tokens[3:]
        dc_val = None
        ac_val = None
        i = 0
        while i < len(rest):
            up = rest[i].upper()
            if up == "DC" and i + 1 < len(rest):
                dc_val = rest[i + 1]
                i += 2
            elif up == "AC" and i + 1 < len(rest):
                ac_val = rest[i + 1]
                i += 2
            elif dc_val is None and "=" not in rest[i] and "(" not in rest[i]:
                dc_val = rest[i]
                i += 1
            else:
                i += 1
        variant = "ac" if ac_val is not None else "dc"
        attrs: list[str] = []
        if dc_val is not None and ac_val is not None:
            attrs.append(f"dc={dc_val}")
            attrs.append(f"ac={ac_val}")
        elif dc_val is not None:
            attrs.append(dc_val)
        elif ac_val is not None:
            attrs.append(f"ac={ac_val}")
        return ("devices", ref, f"{kind}.{variant} ({p} {n}) {' '.join(attrs)}".rstrip(), True)

    if prefix in ("E", "G") and len(tokens) >= 6:
        kind = _PREFIX_TO_KIND[prefix]
        p, n, cp, cn, gain = tokens[1:6]
        return ("devices", ref, f"{kind} ({p} {n} {cp} {cn}) {gain}", True)

    if prefix == "X" and len(tokens) >= 3:
        non_kv: list[str] = []
        kv: list[str] = []
        for t in tokens[1:]:
            if "=" in t and not t.startswith("{"):
                kv.append(t)
            else:
                non_kv.append(t)
        if not non_kv:
            return None
        mod_name = non_kv[-1]
        nets = non_kv[:-1]
        port_names = subckt_ports.get(mod_name) or [f"P{i + 1}" for i in range(len(nets))]
        bindings = " ".join(f"{p}={net}" for p, net in zip(port_names, nets, strict=False))
        param_str = " ".join(f"${t}" for t in kv)
        decl = f"{mod_name} ({bindings})"
        if param_str:
            decl = f"{decl} {param_str}"
        return ("instances", ref, decl, True)

    return None


def import_spice_with_ledger(
    text: str,
    *,
    top_name: str = "IMPORTED_TOP",
    model_kinds: Mapping[str, str] | None = None,
) -> tuple[dict[str, dict[str, Any]], StatementLedger]:
    """Parse a SPICE netlist into CktIR modules plus a lossless StatementLedger."""
    lines = _preprocess_spice_lines(text)
    subckt_ports: dict[str, list[str]] = {}
    declared_models: dict[str, str] = {}
    caller_kinds = {k.lower(): v.lower() for k, v in (model_kinds or {}).items()}
    ledger = StatementLedger()

    # First pass: collect .subckt port signatures & .model device types
    for _lineno, line in lines:
        low = line.lower()
        if low.startswith(".subckt "):
            toks = _tokenize_args(line)[1:]
            if not toks:
                continue
            name = toks[0]
            ports: list[str] = []
            for t in toks[1:]:
                if t.lower() == "params:" or "=" in t:
                    break
                ports.append(t)
            subckt_ports[name] = ports
        elif low.startswith(".model "):
            toks = _tokenize_args(line)[1:]
            if len(toks) >= 2:
                m_type = toks[1].split("(")[0].lower()
                if m_type in ("nmos", "pmos", "npn", "pnp", "d"):
                    declared_models[toks[0].lower()] = m_type

    modules: dict[str, dict[str, Any]] = {}
    cur_subckt: dict[str, Any] | None = None
    top_devices: dict[str, str] = {}
    top_instances: dict[str, str] = {}
    top_params: dict[str, str] = {}
    top_models: list[str] = []
    top_analyses: list[dict[str, Any]] = []
    in_control = False

    for lineno, line in lines:
        low = line.lower()
        if low.startswith(".control"):
            in_control = True
            ledger.add(lineno, "preserved", line, "ngspice control block")
            continue
        if low.startswith(".endc"):
            in_control = False
            ledger.add(lineno, "preserved", line, "end of control block")
            continue
        if in_control:
            ledger.add(lineno, "preserved", line, "control command")
            continue

        if low.startswith(".subckt "):
            toks = _tokenize_args(line)[1:]
            name = toks[0]
            ports_dict: dict[str, str] = {}
            params_dict: dict[str, str] = {}
            in_params = False
            for t in toks[1:]:
                if t.lower() == "params:":
                    in_params = True
                    continue
                if in_params or "=" in t:
                    k, _, v = t.partition("=")
                    params_dict[k.strip()] = v.strip()
                else:
                    up = t.upper()
                    cat = "power" if up in ("VDD", "VSS", "GND", "AVDD", "AVSS", "VCC") else "signal"
                    ports_dict[t] = f"inout {cat}"
            cur_subckt = {
                "$schema": "cktir/v0.1",
                "module": name,
                "kind": "module",
                "params": params_dict,
                "ports": ports_dict,
                "devices": {},
                "instances": {},
            }
            ledger.add(lineno, "definition", line, f"subckt {name}")
            continue

        if low.startswith(".ends"):
            if cur_subckt is not None:
                for opt_k in ("params", "instances"):
                    if not cur_subckt[opt_k]:
                        cur_subckt.pop(opt_k, None)
                modules[cur_subckt["module"]] = format_ckt_dict(cur_subckt, normalize_numbers=True)
                cur_subckt = None
            ledger.add(lineno, "definition", line, "ends")
            continue

        if low.startswith(".end"):
            ledger.add(lineno, "declaration", line, "end")
            break

        if low.startswith((".include ", ".incpslt ", ".lib ")):
            toks = _tokenize_args(line)
            inc_path = toks[1] if len(toks) >= 2 else ""
            if not _is_sandbox_safe_include(inc_path):
                ledger.add(lineno, "refused", line, "External or escaping include path denied")
                ledger.warn(
                    "SPICE_INCLUDE_SANDBOX_VIOLATION",
                    f"External or escaping include '{inc_path}' kept as refused reference.",
                    f"line {lineno}",
                )
            else:
                ledger.add(lineno, "preserved", line, "sandboxed include reference")
            continue

        if low.startswith(".param "):
            for tok in _tokenize_args(line)[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    if cur_subckt is not None:
                        cur_subckt["params"][k.strip()] = v.strip()
                    else:
                        top_params[k.strip()] = v.strip()
            ledger.add(lineno, "declaration", line, "param")
            continue

        if low.startswith(".model "):
            top_models.append(line[7:].strip())
            ledger.add(lineno, "declaration", line, "model")
            continue

        if low == ".op":
            top_analyses.append({"type": "op"})
            ledger.add(lineno, "declaration", line, "analysis op")
            continue

        m_ac = re.match(r"^\.ac\s+\S+\s+(\d+)\s+(\S+)\s+(\S+)", line, re.IGNORECASE)
        if m_ac:
            top_analyses.append({"type": "ac", "ppd": int(m_ac.group(1)), "start": m_ac.group(2), "stop": m_ac.group(3)})
            ledger.add(lineno, "declaration", line, "analysis ac")
            continue

        m_tran = re.match(r"^\.tran\s+(\S+)\s+(\S+)", line, re.IGNORECASE)
        if m_tran:
            top_analyses.append({"type": "tran", "step": m_tran.group(1), "stop": m_tran.group(2)})
            ledger.add(lineno, "declaration", line, "analysis tran")
            continue

        if line.startswith("."):
            ledger.add(lineno, "preserved", line, "dot directive")
            continue

        parsed = _parse_spice_element_line(
            line,
            subckt_ports,
            declared_models=declared_models,
            caller_kinds=caller_kinds,
        )
        if parsed is None:
            ledger.add(lineno, "unresolved", line, "Unsupported or malformed SPICE element")
            ledger.warn("SPICE_IMPORT_UNRESOLVED", f"Unrecognized statement: {line}", f"line {lineno}")
            continue

        sec, ref, decl, resolved = parsed
        if not resolved:
            ledger.warn(
                "SPICE_IMPORT_UNTYPED_DEVICE",
                f"Device '{ref}' model was not declared in .model or model_kinds; polarity inferred.",
                f"line {lineno}",
            )
        ledger.add(lineno, "instance", line, f"{sec}.{ref}")
        if cur_subckt is not None:
            cur_subckt[sec][ref] = decl
        elif sec == "devices":
            top_devices[ref] = decl
        else:
            top_instances[ref] = decl

    if top_devices or top_instances:
        top_obj: dict[str, Any] = {
            "$schema": "cktir/v0.1",
            "module": top_name,
            "kind": "testbench",
        }
        if top_params:
            top_obj["params"] = top_params
        if top_devices:
            top_obj["devices"] = top_devices
        if top_instances:
            top_obj["instances"] = top_instances
        if top_models or top_analyses:
            sim_block: dict[str, Any] = {}
            if top_models:
                sim_block["models"] = top_models
            if top_analyses:
                sim_block["analyses"] = top_analyses
            top_obj["sim"] = sim_block
        modules[top_name] = format_ckt_dict(top_obj, normalize_numbers=True)

    return modules, ledger


def import_spice_text(text: str, *, top_name: str = "IMPORTED_TOP") -> dict[str, dict[str, Any]]:
    """Parse a SPICE netlist string into canonical CktIR module/testbench dictionaries."""
    modules, _ledger = import_spice_with_ledger(text, top_name=top_name)
    return modules


def import_spice_file(path: str | Path, out_dir: str | Path) -> list[Path]:
    """Import a SPICE netlist file and write canonical .ckt.json file(s) into out_dir."""
    src = Path(path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    mods = import_spice_text(src.read_text(encoding="utf-8"), top_name=src.stem.upper())
    written: list[Path] = []
    for name, obj in mods.items():
        insts = obj.get("instances") or {}
        imports: dict[str, str] = {}
        for decl in insts.values():
            target_mod = str(decl).split("(")[0].strip()
            if target_mod in mods and target_mod != name:
                imports[target_mod] = f"./{target_mod.lower()}.ckt.json"
        if imports:
            obj["imports"] = imports
            obj = format_ckt_dict(obj, normalize_numbers=True)
        dest = out / f"{name.lower()}.ckt.json"
        dest.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(dest)
    return written


@dataclass(frozen=True)
class PartitionReport:
    """Summary of flat-SPICE-to-hierarchical module decomposition."""

    top_module: str
    total_devices: int
    num_blocks: int
    max_block_size: int
    cut_nets: int
    block_sizes: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "top_module": self.top_module,
            "total_devices": self.total_devices,
            "num_blocks": self.num_blocks,
            "max_block_size": self.max_block_size,
            "cut_nets": self.cut_nets,
            "block_sizes": dict(self.block_sizes),
        }


def _extract_device_nets(decl: str) -> list[str]:
    """Extract net tokens from a CktIR device declaration string '<kind> (<nets>) ...'."""
    m = re.search(r"\(([^)]*)\)", str(decl))
    if not m:
        return []
    nets: list[str] = []
    for tok in re.split(r"[\s,]+", m.group(1).strip()):
        t = tok.strip()
        if not t:
            continue
        if "=" in t:
            t = t.split("=", 1)[1].strip()
        if t:
            nets.append(t)
    return nets


def decompose_flat_spice_module(
    mod_doc: dict[str, Any],
    *,
    max_devices_per_block: int = 40,
    supply_nets: tuple[str, ...] = ("VDD", "VSS", "GND", "0", "AVDD", "AVSS", "DVDD", "DVSS", "VPWR", "VGND"),
) -> tuple[dict[str, dict[str, Any]], PartitionReport]:
    """Partition a large flat CktIR module into hierarchical sub-blocks with automatic boundary ports."""
    top_name = str(mod_doc.get("module") or "IMPORTED_TOP").strip()
    devices: dict[str, str] = dict(mod_doc.get("devices") or {})
    if max_devices_per_block < 1:
        raise ValueError("max_devices_per_block must be >= 1.")

    if len(devices) <= max_devices_per_block:
        rep = PartitionReport(
            top_module=top_name,
            total_devices=len(devices),
            num_blocks=1 if devices else 0,
            max_block_size=len(devices),
            cut_nets=0,
            block_sizes={top_name: len(devices)} if devices else {},
        )
        return {top_name: format_ckt_dict(dict(mod_doc), normalize_numbers=True)}, rep

    supply_upper = {s.upper() for s in supply_nets}
    dev_nets: dict[str, list[str]] = {ref: _extract_device_nets(decl) for ref, decl in devices.items()}
    net_to_devs: dict[str, list[str]] = {}
    for ref, nets in dev_nets.items():
        for net in set(nets):
            net_to_devs.setdefault(net, []).append(ref)

    # Build sparse inverse-degree weighted adjacency (skip supplies and high-fanout global buses)
    adj: dict[str, dict[str, float]] = {ref: {} for ref in devices}
    for net, refs in net_to_devs.items():
        if net.upper() in supply_upper:
            continue
        deg = len(refs)
        if deg < 2 or deg > 24:
            continue
        w = 1.0 / (deg - 1)
        for i in range(deg):
            u = refs[i]
            au = adj[u]
            for j in range(i + 1, deg):
                v = refs[j]
                au[v] = au.get(v, 0.0) + w
                adj[v][u] = adj[v].get(u, 0.0) + w

    # Deterministic affinity-guided greedy clustering capped at max_devices_per_block
    unassigned = set(devices.keys())
    clusters: list[list[str]] = []
    for seed in sorted(devices.keys()):
        if seed not in unassigned:
            continue
        cluster = [seed]
        unassigned.remove(seed)
        frontier: dict[str, float] = {}
        for nb, w in adj[seed].items():
            if nb in unassigned:
                frontier[nb] = frontier.get(nb, 0.0) + w
        while len(cluster) < max_devices_per_block and frontier:
            best_nb = min(frontier.keys(), key=lambda r: (-frontier[r], r))
            del frontier[best_nb]
            if best_nb not in unassigned:
                continue
            cluster.append(best_nb)
            unassigned.remove(best_nb)
            for nb, w in adj[best_nb].items():
                if nb in unassigned:
                    frontier[nb] = frontier.get(nb, 0.0) + w
        clusters.append(cluster)

    top_ports = dict(mod_doc.get("ports") or {})
    top_port_names = set(top_ports.keys())
    dev_to_cluster: dict[str, int] = {
        ref: cid for cid, cl in enumerate(clusters) for ref in cl
    }

    modules: dict[str, dict[str, Any]] = {}
    imports: dict[str, str] = {}
    instances: dict[str, str] = {}
    block_sizes: dict[str, int] = {}
    cut_net_set: set[str] = set()

    for cid, cl in enumerate(clusters):
        blk_name = f"{top_name}_BLK_{cid:02d}"
        blk_devs = {ref: devices[ref] for ref in sorted(cl)}
        blk_nets: set[str] = set()
        for ref in cl:
            blk_nets.update(dev_nets[ref])

        blk_ports: dict[str, str] = {}
        for net in sorted(blk_nets):
            owners = {dev_to_cluster[r] for r in net_to_devs.get(net, ())}
            is_boundary = (
                len(owners) > 1
                or net in top_port_names
                or net.upper() in supply_upper
            )
            if is_boundary:
                blk_ports[net] = str(top_ports.get(net, "inout"))
                if len(owners) > 1:
                    cut_net_set.add(net)

        blk_doc: dict[str, Any] = {
            "$schema": str(mod_doc.get("$schema") or "cktir/v0.2"),
            "module": blk_name,
            "kind": "module",
            "ports": blk_ports,
            "devices": blk_devs,
        }
        modules[blk_name] = format_ckt_dict(blk_doc, normalize_numbers=True)
        imports[blk_name] = f"./{blk_name.lower()}.ckt.json"
        bindings = " ".join(f"{pn}={pn}" for pn in sorted(blk_ports))
        instances[f"XBLK_{cid:02d}"] = f"{blk_name} ({bindings})"
        block_sizes[blk_name] = len(cl)

    new_top: dict[str, Any] = {
        "$schema": str(mod_doc.get("$schema") or "cktir/v0.2"),
        "module": top_name,
        "kind": str(mod_doc.get("kind") or "module"),
    }
    if mod_doc.get("desc"):
        new_top["desc"] = mod_doc["desc"]
    if mod_doc.get("params"):
        new_top["params"] = dict(mod_doc["params"])
    if top_ports:
        new_top["ports"] = top_ports
    new_top["imports"] = imports
    new_top["instances"] = instances
    if mod_doc.get("sim"):
        new_top["sim"] = dict(mod_doc["sim"])
    modules[top_name] = format_ckt_dict(new_top, normalize_numbers=True)

    rep = PartitionReport(
        top_module=top_name,
        total_devices=len(devices),
        num_blocks=len(clusters),
        max_block_size=max(len(c) for c in clusters),
        cut_nets=len(cut_net_set),
        block_sizes=block_sizes,
    )
    return modules, rep
