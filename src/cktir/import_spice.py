"""Lossless SPICE netlist importer with statement ledger & sandboxed include checks."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .fmt import format_ckt_dict
from .import_spice_lex import (
    _NUMERIC_OR_EXPR_RE,
    _expand_spice_includes,
    _extract_xschem_port_dirs,
    _infer_subckt_port_roles,
    _is_pdk_stdcell_model,
    _is_sandbox_safe_include,
    _parse_source_terms,
    _preprocess_spice_lines,
)
from .import_spice_lex import (
    StatementEntry as StatementEntry,
)
from .import_spice_lex import (
    StatementLedger as StatementLedger,
)
from .import_spice_pdk import (
    _PDK_LIB_REF_RE as _PDK_LIB_REF_RE,
)
from .import_spice_pdk import (
    _PDK_PRIMITIVE_RULES as _PDK_PRIMITIVE_RULES,
)
from .import_spice_pdk import (
    _VALID_PDK_PROFILES,
    _format_pdk_primitive_decl,
    _is_known_pdk_lib_ref,
    _parse_pdk_passive_element,
    _resolve_pdk_primitive,
    parse_extended_spice_element,
)
from .parser import _tokenize_args

_PREFIX_TO_KIND: dict[str, str] = {
    "R": "res", "C": "cap", "L": "ind", "D": "diode",
    "E": "vcvs", "F": "cccs", "G": "vccs", "H": "ccvs", "V": "vsrc", "I": "isrc",
}


def _resolve_mos_kind(
    model: str, declared_models: Mapping[str, str], caller_kinds: Mapping[str, str], pdk_profile: str = "auto",
) -> tuple[str, bool]:
    """Resolve MOSFET polarity from declared .model cards, PDK tables, or token-safe inference."""
    mlow = model.lower()
    if mlow in ("nmos", "pmos"):
        return mlow, True
    if mlow in declared_models and declared_models[mlow] in ("nmos", "pmos"):
        return declared_models[mlow], True
    if mlow in caller_kinds and caller_kinds[mlow] in ("nmos", "pmos"):
        return caller_kinds[mlow], True
    prim = _resolve_pdk_primitive(model, pdk_profile)
    if prim is not None and prim[0] in ("nmos", "pmos"):
        return prim[0], True
    if re.search(r"(?:^|[_.-])(?:pmos|pfet|pch)", mlow):
        return "pmos", False
    if re.search(r"(?:^|[_.-])(?:nmos|nfet|nch)", mlow):
        return "nmos", False
    return ("pmos" if mlow.startswith("p") else "nmos"), False


def _parse_spice_element_line(
    line: str, subckt_ports: dict[str, list[str]], *, declared_models: Mapping[str, str] | None = None,
    caller_kinds: Mapping[str, str] | None = None, pdk_profile: str = "auto",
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
        kind, resolved = _resolve_mos_kind(model, dec_models, cal_kinds, pdk_profile=pdk_profile)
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
        prim = _resolve_pdk_primitive(model, pdk_profile)
        resolved = mlow in ("npn", "pnp") or mlow in dec_models or mlow in cal_kinds or (prim is not None and prim[0] in ("npn", "pnp"))
        kind = (
            dec_models.get(mlow)
            or cal_kinds.get(mlow)
            or (prim[0] if prim is not None and prim[0] in ("npn", "pnp") else None)
            or ("pnp" if "pnp" in mlow else "npn")
        )
        if mlow not in ("npn", "pnp"):
            kv.insert(0, f"md={model}")
        pins = f"{c} {b} {e} SUB={sub_net}" if sub_net else f"{c} {b} {e}"
        return ("devices", ref, f"{kind} ({pins}) {' '.join(kv)}".rstrip(), resolved)

    if prefix in ("R", "C", "L") and len(tokens) >= 4:
        kind = _PREFIX_TO_KIND[prefix]
        pdk_decl = _parse_pdk_passive_element(kind, tokens, pdk_profile=pdk_profile)
        if pdk_decl is not None:
            return ("devices", ref, pdk_decl, True)
        p, n = tokens[1], tokens[2]
        rest = tokens[3:]
        val_toks = [t for t in rest if "=" not in t]
        kv = [t for t in rest if "=" in t]
        val = ""
        if val_toks:
            first = val_toks[0]
            if not _NUMERIC_OR_EXPR_RE.match(first):
                kv.insert(0, f"md={first}")
                if len(val_toks) >= 2:
                    val = val_toks[1]
            else:
                val = first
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
        try:
            variant, attr_map = _parse_source_terms(tokens[3:])
        except ValueError:
            return None
        if variant == "dc" and list(attr_map.keys()) == ["dc"]:
            return ("devices", ref, f"{kind}.dc ({p} {n}) {attr_map['dc']}", True)
        attrs = [f'{k}="{v}"' if k == "points" else f"{k}={v}" for k, v in attr_map.items()]
        return ("devices", ref, f"{kind}.{variant} ({p} {n}) {' '.join(attrs)}".rstrip(), True)

    if prefix in ("E", "G") and len(tokens) >= 6:
        kind = _PREFIX_TO_KIND[prefix]
        p, n, cp, cn, gain = tokens[1:6]
        return ("devices", ref, f"{kind} ({p} {n} {cp} {cn}) {gain}", True)

    if prefix in ("F", "H") and len(tokens) >= 5:
        kind = _PREFIX_TO_KIND[prefix]
        p, n, vctrl, gain = tokens[1:5]
        return ("devices", ref, f"{kind} ({p} {n}) {gain} vctrl={vctrl}", True)

    ext = parse_extended_spice_element(prefix, ref, tokens, line)
    if ext is not None:
        return ext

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
        # Local .subckt definitions always take precedence over PDK primitive lowering
        if mod_name not in subckt_ports:
            prim = _resolve_pdk_primitive(mod_name, pdk_profile)
            if prim is not None:
                pkind, min_pins = prim
                if len(nets) >= min_pins:
                    decl = _format_pdk_primitive_decl(pkind, nets, mod_name, kv)
                    if decl is not None:
                        return ("devices", ref, decl, True)
        port_names = subckt_ports.get(mod_name) or [f"P{i + 1}" for i in range(len(nets))]
        bindings = " ".join(f"{p}={net}" for p, net in zip(port_names, nets, strict=False))
        param_str = " ".join(f"${t}" for t in kv)
        decl = f"{mod_name} ({bindings})"
        if param_str:
            decl = f"{decl} {param_str}"
        return ("instances", ref, decl, True)

    return None


def import_spice_with_ledger(
    text: str, *, top_name: str = "IMPORTED_TOP", model_kinds: Mapping[str, str] | None = None,
    pdk_profile: str = "auto", emit_pdk_stdcell_stubs: bool = True,
    source_path: str | Path | None = None, resolve_includes: bool = False,
    sandbox_root: str | Path | None = None, fold_arrays: bool = False,
) -> tuple[dict[str, dict[str, Any]], StatementLedger]:
    """Parse a SPICE netlist into CktIR modules plus a lossless StatementLedger."""
    if (pdk_profile or "auto").strip().lower() not in _VALID_PDK_PROFILES:
        raise ValueError(f"Unknown pdk_profile '{pdk_profile}'. Expected one of {sorted(_VALID_PDK_PROFILES)}.")
    ledger = StatementLedger()
    if resolve_includes and source_path is not None:
        text, inc_ledger = _expand_spice_includes(
            Path(source_path), sandbox_root=sandbox_root, pdk_profile=pdk_profile, is_pdk_lib_ref=_is_known_pdk_lib_ref,
        )
        ledger.entries.extend(inc_ledger.entries)
        ledger.warnings.extend(inc_ledger.warnings)
    xschem_port_dirs = _extract_xschem_port_dirs(text)
    lines = _preprocess_spice_lines(text)
    subckt_ports: dict[str, list[str]] = {}
    declared_models: dict[str, str] = {}
    caller_kinds = {k.lower(): v.lower() for k, v in (model_kinds or {}).items()}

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
    subckt_stack: list[dict[str, Any]] = []
    top_devices: dict[str, str] = {}
    top_instances: dict[str, str] = {}
    top_params: dict[str, str] = {}
    top_models: list[str] = []
    top_analyses: list[dict[str, Any]] = []
    top_options: dict[str, str] = {}
    in_control = False
    stdcell_calls: dict[str, tuple[int, set[str]]] = {}
    stdcell_arity_conflict: set[str] = set()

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
                    cat = "power" if up in ("VDD", "VSS", "GND", "AVDD", "AVSS", "VCC", "VPWR", "VGND") else "signal"
                    pdir = xschem_port_dirs.get(t, "inout")
                    ports_dict[t] = f"{pdir} {cat}"
            subckt_stack.append({
                "$schema": "cktir/v0.1", "module": name, "kind": "module", "params": params_dict, "ports": ports_dict,
                "devices": {}, "instances": {},
            })
            ledger.add(lineno, "definition", line, f"subckt {name}")
            continue

        if low.startswith(".ends"):
            if subckt_stack:
                done_subckt = subckt_stack.pop()
                for opt_k in ("params", "instances"):
                    if not done_subckt[opt_k]:
                        done_subckt.pop(opt_k, None)
                modules[done_subckt["module"]] = format_ckt_dict(done_subckt, normalize_numbers=True)
            ledger.add(lineno, "definition", line, "ends")
            continue

        if low.startswith(".end"):
            ledger.add(lineno, "declaration", line, "end")
            break

        if low.startswith((".include ", ".incpslt ", ".lib ")):
            toks = _tokenize_args(line)
            inc_path = toks[1] if len(toks) >= 2 else ""
            if _is_sandbox_safe_include(inc_path):
                ledger.add(lineno, "preserved", line, "sandboxed include reference")
            elif _is_known_pdk_lib_ref(inc_path, pdk_profile=pdk_profile):
                ledger.add(lineno, "pdk_lib_ref", line, "open-PDK model library reference")
            else:
                ledger.add(lineno, "refused", line, "External or escaping include path denied")
                ledger.warn(
                    "SPICE_INCLUDE_SANDBOX_VIOLATION",
                    f"External or escaping include '{inc_path}' kept as refused reference.",
                    f"line {lineno}",
                )
            continue

        if low.startswith(".param "):
            for tok in _tokenize_args(line)[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    if subckt_stack:
                        subckt_stack[-1]["params"][k.strip()] = v.strip()
                    else:
                        top_params[k.strip()] = v.strip()
            ledger.add(lineno, "declaration", line, "param")
            continue

        if low.startswith(".model "):
            top_models.append(line[7:].strip())
            ledger.add(lineno, "declaration", line, "model")
            continue

        if low.startswith((".options ", ".option ")):
            for opt_tok in _tokenize_args(line)[1:]:
                if "=" in opt_tok:
                    ok, ov = opt_tok.split("=", 1)
                    top_options[ok.strip().lower()] = ov.strip()
                elif opt_tok.strip():
                    top_options[opt_tok.strip().lower()] = "1"
            ledger.add(lineno, "declaration", line, "options")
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
            line, subckt_ports, declared_models=declared_models, caller_kinds=caller_kinds, pdk_profile=pdk_profile,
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
        if sec == "instances" and emit_pdk_stdcell_stubs:
            sc_head, _, sc_rest = decl.partition("(")
            sc_name = sc_head.strip()
            if sc_name not in subckt_ports and _is_pdk_stdcell_model(sc_name, pdk_profile):
                sc_pins_str, _, sc_tail = sc_rest.partition(")")
                arity = len(_tokenize_args(sc_pins_str))
                pkeys = {
                    tok[1:].split("=", 1)[0].strip()
                    for tok in _tokenize_args(sc_tail)
                    if tok.startswith("$") and "=" in tok
                }
                if sc_name in stdcell_calls:
                    prev_arity, prev_pkeys = stdcell_calls[sc_name]
                    if prev_arity != arity:
                        stdcell_arity_conflict.add(sc_name)
                        ledger.warn(
                            "SPICE_STDCELL_ARITY_MISMATCH",
                            f"PDK standard cell '{sc_name}' called with conflicting pin counts ({prev_arity} vs {arity}).",
                            f"line {lineno}",
                        )
                    else:
                        prev_pkeys.update(pkeys)
                else:
                    stdcell_calls[sc_name] = (arity, pkeys)
        if subckt_stack:
            subckt_stack[-1][sec][ref] = decl
        elif sec == "devices":
            top_devices[ref] = decl
        else:
            top_instances[ref] = decl

    if top_devices or top_instances:
        top_obj: dict[str, Any] = {"$schema": "cktir/v0.1", "module": top_name, "kind": "testbench"}
        if top_params:
            top_obj["params"] = top_params
        if top_devices:
            top_obj["devices"] = top_devices
        if top_instances:
            top_obj["instances"] = top_instances
        if top_models or top_analyses or top_options:
            sim_block: dict[str, Any] = {}
            if top_models:
                sim_block["models"] = top_models
            if top_options:
                sim_block["options"] = top_options
            if top_analyses:
                sim_block["analyses"] = top_analyses
            top_obj["sim"] = sim_block
        modules[top_name] = format_ckt_dict(top_obj, normalize_numbers=True)

    if emit_pdk_stdcell_stubs:
        for sc_name, (arity, pkeys) in sorted(stdcell_calls.items()):
            if sc_name in modules or sc_name in stdcell_arity_conflict:
                continue
            stub_doc: dict[str, Any] = {
                "$schema": "cktir/v0.1",
                "module": sc_name,
                "kind": "module",
                "ports": {f"P{i + 1}": "inout signal" for i in range(arity)},
                "devices": {},
                "hints": {"pdk_stdcell": True, "blackbox": True},
            }
            if pkeys:
                stub_doc["params"] = {k: "1" for k in sorted(pkeys)}
            modules[sc_name] = format_ckt_dict(stub_doc, normalize_numbers=True)

    child_roles: dict[str, dict[str, str]] = {
        mname: dict(mdoc.get("ports", {})) for mname, mdoc in modules.items() if mdoc.get("kind") == "module"
    }
    for _pass in range(2):
        for mname, mdoc in modules.items():
            if mdoc.get("kind") != "module" or not mdoc.get("ports") or mdoc.get("hints", {}).get("blackbox"):
                continue
            inferred = _infer_subckt_port_roles(
                mdoc["ports"], mdoc.get("devices") or {}, mdoc.get("instances") or {}, xschem_port_dirs, child_roles,
            )
            child_roles[mname] = inferred
            mdoc["ports"] = inferred
    if fold_arrays:
        for mname, mdoc in list(modules.items()):
            modules[mname] = format_ckt_dict(_fold_module_arrays(mdoc, modules), normalize_numbers=True)
    return modules, ledger


def import_spice_text(
    text: str, *, top_name: str = "IMPORTED_TOP", pdk_profile: str = "auto",
    emit_pdk_stdcell_stubs: bool = True, fold_arrays: bool = False,
) -> dict[str, dict[str, Any]]:
    """Parse a SPICE netlist string into canonical CktIR module/testbench dictionaries."""
    modules, _ledger = import_spice_with_ledger(
        text, top_name=top_name, pdk_profile=pdk_profile, emit_pdk_stdcell_stubs=emit_pdk_stdcell_stubs,
        fold_arrays=fold_arrays,
    )
    return modules


def import_spice_file(
    path: str | Path, out_dir: str | Path, *, pdk_profile: str = "auto",
    emit_pdk_stdcell_stubs: bool = True, resolve_includes: bool = True,
    sandbox_root: str | Path | None = None, fold_arrays: bool = False,
) -> list[Path]:
    """Import a SPICE netlist file and write canonical .ckt.json file(s) into out_dir."""
    src = Path(path)
    mods, ledger = import_spice_with_ledger(
        src.read_text(encoding="utf-8"),
        top_name=src.stem.upper(),
        pdk_profile=pdk_profile,
        emit_pdk_stdcell_stubs=emit_pdk_stdcell_stubs,
        source_path=src,
        resolve_includes=resolve_includes,
        sandbox_root=sandbox_root,
        fold_arrays=fold_arrays,
    )
    rep = ledger.coverage_report()
    if not rep["complete"]:
        bad = [f"line {e.line_no}: {e.text}" for e in ledger.entries if e.fate in ("unresolved", "refused")]
        warns = [f"[{w['code']}] {w['message']}" for w in ledger.warnings if w["code"].startswith("SPICE_INCLUDE_")]
        detail = "; ".join(warns[:3] or bad[:5])
        raise ValueError(f"SPICE import failed for {src.name}: {detail}")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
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

from .spice_partition import (  # noqa: E402, F401
    PartitionReport,
    _fold_module_arrays,
    decompose_flat_spice_module,
)
