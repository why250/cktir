"""Clean-room SPICE netlist importer converting .sp/.cir files into canonical CktIR .ckt.json."""
from __future__ import annotations

import json
import re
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


def _preprocess_spice_lines(text: str) -> list[str]:
    """Strip comments and join SPICE `+` continuation lines."""
    logical: list[str] = []
    for idx, raw in enumerate(text.splitlines()):
        stripped = raw.strip()
        if not stripped or stripped.startswith("*"):
            continue
        # Skip first-line SPICE title if it's not a directive or device
        if idx == 0 and not stripped.startswith(".") and stripped[0].upper() not in "MRCLDQVIEGFX":
            continue
        # Strip inline semicolon comments
        if ";" in stripped:
            stripped = stripped.split(";", 1)[0].strip()
        if not stripped:
            continue
        if stripped.startswith("+") and logical:
            logical[-1] = f"{logical[-1]} {stripped[1:].strip()}"
        else:
            logical.append(stripped)
    return logical


def _parse_spice_element_line(
    line: str,
    subckt_ports: dict[str, list[str]],
) -> tuple[str, str, str] | None:
    """Convert a single SPICE element line into (section, ref, cktir_decl)."""
    tokens = _tokenize_args(line)
    if len(tokens) < 3:
        return None
    ref = tokens[0]
    prefix = ref[0].upper()

    if prefix == "M" and len(tokens) >= 6:
        d, g, s, b, model = tokens[1:6]
        kind = "pmos" if "p" in model.lower() else "nmos"
        kv = [t for t in tokens[6:] if "=" in t]
        if model.lower() not in ("nmos", "pmos"):
            kv.insert(0, f"md={model}")
        tail = " ".join(kv)
        return ("devices", ref, f"{kind} ({d} {g} {s} B={b}) {tail}".rstrip())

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
        kind = "pnp" if "pnp" in model.lower() else "npn"
        if model.lower() not in ("npn", "pnp"):
            kv.insert(0, f"md={model}")
        pins = f"{c} {b} {e} SUB={sub_net}" if sub_net else f"{c} {b} {e}"
        return ("devices", ref, f"{kind} ({pins}) {' '.join(kv)}".rstrip())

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
        return ("devices", ref, " ".join(parts))

    if prefix == "D" and len(tokens) >= 4:
        a, k, model = tokens[1:4]
        kv = [t for t in tokens[4:] if "=" in t]
        if model.lower() != "diode":
            kv.insert(0, f"md={model}")
        return ("devices", ref, f"diode ({a} {k}) {' '.join(kv)}".rstrip())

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
        return ("devices", ref, f"{kind}.{variant} ({p} {n}) {' '.join(attrs)}".rstrip())

    if prefix in ("E", "G") and len(tokens) >= 6:
        kind = _PREFIX_TO_KIND[prefix]
        p, n, cp, cn, gain = tokens[1:6]
        return ("devices", ref, f"{kind} ({p} {n} {cp} {cn}) {gain}")

    if prefix == "X" and len(tokens) >= 3:
        # Separate trailing k=v parameter overrides from nets + subckt_name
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
        return ("instances", ref, decl)

    return None


def import_spice_text(text: str, *, top_name: str = "IMPORTED_TOP") -> dict[str, dict[str, Any]]:
    """Parse a SPICE netlist string into canonical CktIR module/testbench dictionaries."""
    lines = _preprocess_spice_lines(text)
    subckt_ports: dict[str, list[str]] = {}

    # First pass: collect .subckt port signatures
    for line in lines:
        if line.lower().startswith(".subckt "):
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

    modules: dict[str, dict[str, Any]] = {}
    cur_subckt: dict[str, Any] | None = None
    top_devices: dict[str, str] = {}
    top_instances: dict[str, str] = {}
    top_params: dict[str, str] = {}
    top_models: list[str] = []
    top_analyses: list[dict[str, Any]] = []

    for line in lines:
        low = line.lower()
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
            continue

        if low.startswith(".ends"):
            if cur_subckt is not None:
                # Prune empty optional blocks
                for opt_k in ("params", "instances"):
                    if not cur_subckt[opt_k]:
                        cur_subckt.pop(opt_k, None)
                modules[cur_subckt["module"]] = format_ckt_dict(cur_subckt, normalize_numbers=True)
                cur_subckt = None
            continue

        if low.startswith(".end"):
            break

        if low.startswith(".param "):
            for tok in _tokenize_args(line)[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    if cur_subckt is not None:
                        cur_subckt["params"][k.strip()] = v.strip()
                    else:
                        top_params[k.strip()] = v.strip()
            continue

        if low.startswith(".model "):
            top_models.append(line[7:].strip())
            continue

        if low == ".op":
            top_analyses.append({"type": "op"})
            continue

        m_ac = re.match(r"^\.ac\s+\S+\s+(\d+)\s+(\S+)\s+(\S+)", line, re.IGNORECASE)
        if m_ac:
            top_analyses.append({"type": "ac", "ppd": int(m_ac.group(1)), "start": m_ac.group(2), "stop": m_ac.group(3)})
            continue

        m_tran = re.match(r"^\.tran\s+(\S+)\s+(\S+)", line, re.IGNORECASE)
        if m_tran:
            top_analyses.append({"type": "tran", "step": m_tran.group(1), "stop": m_tran.group(2)})
            continue

        if line.startswith("."):
            continue

        parsed = _parse_spice_element_line(line, subckt_ports)
        if parsed is None:
            continue
        sec, ref, decl = parsed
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

    return modules


def import_spice_file(path: str | Path, out_dir: str | Path) -> list[Path]:
    """Import a SPICE netlist file and write canonical .ckt.json file(s) into out_dir."""
    src = Path(path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    mods = import_spice_text(src.read_text(encoding="utf-8"), top_name=src.stem.upper())
    written: list[Path] = []
    for name, obj in mods.items():
        # Auto-wire relative imports for any instantiated submodules written to the same directory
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
