"""Lossless SPICE netlist importer with statement ledger & sandboxed include checks."""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .fmt import format_ckt_dict
from .motifs import detect_motifs
from .parser import _tokenize_args, parse_design_dict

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
            "pdk_lib_ref": 0,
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


_VALID_PDK_PROFILES = frozenset({"auto", "sky130", "gf180mcu", "ihp_sg13g2", "none"})

_PDK_PRIMITIVE_RULES: dict[str, tuple[tuple[re.Pattern[str], str, int], ...]] = {
    "sky130": (
        (re.compile(r"^sky130_fd_pr__(?:special_)?nfet_", re.I), "nmos", 4),
        (re.compile(r"^sky130_fd_pr__(?:special_)?pfet_", re.I), "pmos", 4),
        (re.compile(r"^sky130_fd_pr__res_", re.I), "res", 2),
        (re.compile(r"^sky130_fd_pr__cap_", re.I), "cap", 2),
        (re.compile(r"^sky130_fd_pr__pnp_", re.I), "pnp", 3),
        (re.compile(r"^sky130_fd_pr__npn_", re.I), "npn", 3),
        (re.compile(r"^sky130_fd_pr__(?:diode|esd)_", re.I), "diode", 2),
        (re.compile(r"^sky130_fd_pr__ind_", re.I), "ind", 2),
    ),
    "gf180mcu": (
        (re.compile(r"^(?:nfet|nmos)_(?:03v3|05v0|06v0|10v0)", re.I), "nmos", 4),
        (re.compile(r"^(?:pfet|pmos)_(?:03v3|05v0|06v0|10v0)", re.I), "pmos", 4),
        (re.compile(r"^(?:ppolyf|npolyf|nplus_u|pplus_u|nwell_u|high_res)_", re.I), "res", 2),
        (re.compile(r"^cap_(?:mim|nmos|pmos)_", re.I), "cap", 2),
        (re.compile(r"^pnp_(?:\d+p\d+|\d+x\d+)", re.I), "pnp", 3),
        (re.compile(r"^npn_(?:\d+p\d+|\d+x\d+)", re.I), "npn", 3),
        (re.compile(r"^diode_(?:nd2ps|pd2nw|nw2ps|pw2dw)", re.I), "diode", 2),
    ),
    "ihp_sg13g2": (
        (re.compile(r"^sg13_(?:lv|hv)_nmos", re.I), "nmos", 4),
        (re.compile(r"^sg13_(?:lv|hv)_pmos", re.I), "pmos", 4),
        (re.compile(r"^(?:rhigh|rppd|rsil)$", re.I), "res", 2),
        (re.compile(r"^(?:cmim|cap_cmim|rfcmim)$", re.I), "cap", 2),
        (re.compile(r"^npn13g2", re.I), "npn", 3),
        (re.compile(r"^pnpmpa", re.I), "pnp", 3),
        (re.compile(r"^(?:dantenna|dpantenna|diodenw)$", re.I), "diode", 2),
    ),
}

_PDK_LIB_REF_RE = re.compile(
    r"(?:sky130|gf180mcu|sg13g2|ihp[-_]?sg13|pdk_root|skywater_models|"
    r"cornermos|cornerres|cornercap|cornerdio|cornerhbt|mos_tt|design\.ngspice)",
    re.I,
)
_NUMERIC_OR_EXPR_RE = re.compile(r"^(?:[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[a-zA-Z]*|\{.+\})$")
_XSCHEM_PIN_RE = re.compile(r"^\*\.(ipin|opin|iopin)\s+(\S+)", re.I)


def _resolve_pdk_primitive(model: str, pdk_profile: str = "auto") -> tuple[str, int] | None:
    """Resolve a known open-PDK primitive model name to (cktir_kind, min_pins)."""
    prof = (pdk_profile or "auto").strip().lower()
    if prof == "none":
        return None
    families = tuple(_PDK_PRIMITIVE_RULES.keys()) if prof == "auto" else (prof,)
    for fam in families:
        for pat, kind, min_pins in _PDK_PRIMITIVE_RULES.get(fam, ()):
            if pat.match(model):
                return kind, min_pins
    return None


def _strip_inline_spice_comment(line: str) -> str:
    """Strip `;` or ngspice/HSPICE ` $ ` inline comments outside quotes and `{...}`."""
    quote: str | None = None
    brace = 0
    n = len(line)
    for i, ch in enumerate(line):
        if quote is not None:
            if ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "{":
            brace += 1
        elif ch == "}":
            brace = max(0, brace - 1)
        elif brace == 0:
            if ch == ";":
                return line[:i].strip()
            if ch == "$" and i > 0 and line[i - 1].isspace():
                nxt = line[i + 1] if i + 1 < n else ""
                if nxt == "" or nxt.isspace() or nxt in ("$", "*"):
                    return line[:i].strip()
    return line.strip()


def _normalize_spaced_kv(line: str) -> str:
    """Collapse spaces around `=` outside quotes and `{...}` (e.g. `w = 1u` -> `w=1u`)."""
    out: list[str] = []
    quote: str | None = None
    brace = 0
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if quote is not None:
            out.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
        elif ch == "{":
            brace += 1
            out.append(ch)
            i += 1
        elif ch == "}":
            brace = max(0, brace - 1)
            out.append(ch)
            i += 1
        elif ch == "=" and brace == 0:
            while out and out[-1] == " ":
                out.pop()
            out.append("=")
            i += 1
            while i < n and line[i] == " ":
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _extract_xschem_port_dirs(text: str) -> dict[str, str]:
    """Extract Xschem `*.ipin` / `*.opin` / `*.iopin` port direction hints."""
    dir_map = {"ipin": "in", "opin": "out", "iopin": "inout"}
    hints: dict[str, str] = {}
    for raw in text.splitlines():
        m = _XSCHEM_PIN_RE.match(raw.strip())
        if m:
            hints[m.group(2).strip()] = dir_map[m.group(1).lower()]
    return hints


def _preprocess_spice_lines(text: str) -> list[tuple[int, str]]:
    """Strip comments and join SPICE `+` continuation lines while preserving 1-based line numbers."""
    logical: list[tuple[int, str]] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("*"):
            continue
        if idx == 1 and not stripped.startswith(".") and stripped[0].upper() not in "MRCLDQVIEGFX":
            continue
        stripped = _strip_inline_spice_comment(stripped)
        if not stripped:
            continue
        if stripped.startswith("+") and logical:
            prev_no, prev_text = logical[-1]
            logical[-1] = (prev_no, f"{prev_text} {stripped[1:].strip()}")
        else:
            logical.append((idx, stripped))
    return [(no, _normalize_spaced_kv(ln) if not ln.startswith(".") else ln) for no, ln in logical]


def _is_sandbox_safe_include(raw_path: str) -> bool:
    cleaned = raw_path.strip().strip('"').strip("'")
    if not cleaned:
        return False
    if cleaned.startswith("/") or cleaned.startswith("\\") or re.match(r"^[A-Za-z]:", cleaned):
        return False
    parts = Path(cleaned).parts
    return ".." not in parts


def _is_known_pdk_lib_ref(raw_path: str, pdk_profile: str = "auto") -> bool:
    """Return True if raw_path is a recognized open-PDK model library reference without `..` traversal."""
    if (pdk_profile or "auto").strip().lower() == "none":
        return False
    cleaned = raw_path.strip().strip('"').strip("'")
    if not cleaned or ".." in Path(cleaned).parts:
        return False
    return bool(_PDK_LIB_REF_RE.search(cleaned))


def _resolve_mos_kind(
    model: str,
    declared_models: Mapping[str, str],
    caller_kinds: Mapping[str, str],
    pdk_profile: str = "auto",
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


def _format_pdk_primitive_decl(
    kind: str,
    nets: list[str],
    model: str,
    kv: list[str],
) -> str | None:
    """Format a PDK X-prefixed primitive call as a canonical CktIR device declaration."""
    kv_out = list(kv)
    if not any(t.lower().startswith("md=") for t in kv_out):
        kv_out.insert(0, f"md={model}")
    tail = " ".join(kv_out)
    if kind in ("nmos", "pmos") and len(nets) >= 4:
        d, g, s, b = nets[:4]
        return f"{kind} ({d} {g} {s} B={b}) {tail}".rstrip()
    if kind in ("res", "cap", "ind") and len(nets) >= 2:
        pins = f"{nets[0]} {nets[1]} SUB={nets[2]}" if len(nets) >= 3 else f"{nets[0]} {nets[1]}"
        return f"{kind} ({pins}) {tail}".rstrip()
    if kind in ("npn", "pnp") and len(nets) >= 3:
        pins = f"{nets[0]} {nets[1]} {nets[2]} SUB={nets[3]}" if len(nets) >= 4 else f"{nets[0]} {nets[1]} {nets[2]}"
        return f"{kind} ({pins}) {tail}".rstrip()
    if kind == "diode" and len(nets) >= 2:
        pins = f"{nets[0]} {nets[1]} SUB={nets[2]}" if len(nets) >= 3 else f"{nets[0]} {nets[1]}"
        return f"{kind} ({pins}) {tail}".rstrip()
    return None


def _parse_spice_element_line(
    line: str,
    subckt_ports: dict[str, list[str]],
    *,
    declared_models: Mapping[str, str] | None = None,
    caller_kinds: Mapping[str, str] | None = None,
    pdk_profile: str = "auto",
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
    text: str,
    *,
    top_name: str = "IMPORTED_TOP",
    model_kinds: Mapping[str, str] | None = None,
    pdk_profile: str = "auto",
) -> tuple[dict[str, dict[str, Any]], StatementLedger]:
    """Parse a SPICE netlist into CktIR modules plus a lossless StatementLedger."""
    if (pdk_profile or "auto").strip().lower() not in _VALID_PDK_PROFILES:
        raise ValueError(f"Unknown pdk_profile '{pdk_profile}'. Expected one of {sorted(_VALID_PDK_PROFILES)}.")
    xschem_port_dirs = _extract_xschem_port_dirs(text)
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
                    cat = "power" if up in ("VDD", "VSS", "GND", "AVDD", "AVSS", "VCC", "VPWR", "VGND") else "signal"
                    pdir = xschem_port_dirs.get(t, "inout")
                    ports_dict[t] = f"{pdir} {cat}"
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
            pdk_profile=pdk_profile,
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


def import_spice_text(
    text: str,
    *,
    top_name: str = "IMPORTED_TOP",
    pdk_profile: str = "auto",
) -> dict[str, dict[str, Any]]:
    """Parse a SPICE netlist string into canonical CktIR module/testbench dictionaries."""
    modules, _ledger = import_spice_with_ledger(text, top_name=top_name, pdk_profile=pdk_profile)
    return modules


def import_spice_file(
    path: str | Path,
    out_dir: str | Path,
    *,
    pdk_profile: str = "auto",
) -> list[Path]:
    """Import a SPICE netlist file and write canonical .ckt.json file(s) into out_dir."""
    src = Path(path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    mods = import_spice_text(src.read_text(encoding="utf-8"), top_name=src.stem.upper(), pdk_profile=pdk_profile)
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
    super_node_count: int = 0
    split_motif_count: int = 0
    diagnostics: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "top_module": self.top_module,
            "total_devices": self.total_devices,
            "num_blocks": self.num_blocks,
            "max_block_size": self.max_block_size,
            "cut_nets": self.cut_nets,
            "block_sizes": dict(self.block_sizes),
            "super_node_count": self.super_node_count,
            "split_motif_count": self.split_motif_count,
            "diagnostics": list(self.diagnostics),
        }


_ATOMIC_MOTIF_PRIORITY: tuple[str, ...] = (
    "cross_coupled_pair",
    "diff_pair",
    "transmission_gate",
    "current_mirror",
    "cascode",
)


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


def _extract_match_groups(mod_doc: Mapping[str, Any], valid_refs: set[str]) -> list[tuple[str, ...]]:
    """Extract explicit device matching groups from constraints.match."""
    constraints = mod_doc.get("constraints")
    if not isinstance(constraints, Mapping):
        return []
    raw_match = constraints.get("match")
    if not isinstance(raw_match, list):
        return []
    groups: list[tuple[str, ...]] = []
    for item in raw_match:
        refs_raw: list[Any] | None = None
        if isinstance(item, (list, tuple)):
            refs_raw = list(item)
        elif isinstance(item, Mapping) and isinstance(item.get("devices"), (list, tuple)):
            refs_raw = list(item["devices"])
        if not refs_raw:
            continue
        cleaned = tuple(dict.fromkeys(str(r).strip() for r in refs_raw if str(r).strip() in valid_refs))
        if len(cleaned) >= 2:
            groups.append(cleaned)
    return groups


def _collect_motif_groups(
    mod_doc: Mapping[str, Any],
    valid_refs: set[str],
) -> tuple[list[tuple[str, ...]], list[tuple[str, ...]], list[tuple[str, tuple[str, ...]]]]:
    """Return (match_groups, atomic_motif_groups, tail_links) for a flat CktIR module dict."""
    match_groups = _extract_match_groups(mod_doc, valid_refs)
    atomic_by_kind: dict[str, list[tuple[str, ...]]] = {k: [] for k in _ATOMIC_MOTIF_PRIORITY}
    diff_by_tail: dict[str, tuple[str, ...]] = {}
    tail_links: list[tuple[str, tuple[str, ...]]] = []

    try:
        design = parse_design_dict(mod_doc, resolve_imports=False)
        detected = detect_motifs(design.root)
    except Exception:
        detected = []

    for motif in detected:
        refs = tuple(r for r in motif.devices if r in valid_refs)
        if motif.kind in atomic_by_kind and len(refs) >= 2:
            atomic_by_kind[motif.kind].append(refs)
            if motif.kind == "diff_pair":
                tail_net = motif.nets.get("tail", "")
                if tail_net:
                    diff_by_tail[tail_net] = refs

    for motif in detected:
        if motif.kind == "tail_source" and motif.devices:
            tail_ref = motif.devices[0]
            tail_net = motif.nets.get("tail", "")
            dp_refs = diff_by_tail.get(tail_net)
            if tail_ref in valid_refs and dp_refs:
                tail_links.append((tail_ref, dp_refs))

    atomic_groups: list[tuple[str, ...]] = []
    for kind in _ATOMIC_MOTIF_PRIORITY:
        atomic_groups.extend(atomic_by_kind[kind])

    return match_groups, atomic_groups, tail_links


class _UnionFind:
    """Deterministic Union-Find keyed by device reference."""

    def __init__(self, items: list[str]) -> None:
        self.parent: dict[str, str] = {x: x for x in items}
        self.size: dict[str, int] = {x: 1 for x in items}

    def find(self, x: str) -> str:
        root = x
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[x] != root:
            nxt = self.parent[x]
            self.parent[x] = root
            x = nxt
        return root

    def union(self, a: str, b: str) -> str:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return ra
        # Deterministic canonical root: lexicographically smaller ref
        if rb < ra:
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.size[ra] += self.size[rb]
        return ra


def _build_super_nodes(
    device_refs: list[str],
    match_groups: list[tuple[str, ...]],
    atomic_motif_groups: list[tuple[str, ...]],
    tail_links: list[tuple[str, tuple[str, ...]]],
    *,
    max_devices_per_block: int,
    preserve_motifs: bool,
) -> tuple[dict[str, tuple[str, ...]], dict[str, str], int]:
    """Contract motifs and match groups into atomic super-nodes via Union-Find.

    Returns (super_nodes_map, dev_to_sn, multi_device_super_node_count).
    """
    if not preserve_motifs:
        sn_map = {ref: (ref,) for ref in device_refs}
        dev_to_sn = {ref: ref for ref in device_refs}
        return sn_map, dev_to_sn, 0

    uf = _UnionFind(device_refs)
    # 1. Highest priority: explicit constraints.match groups (always kept atomic)
    for grp in match_groups:
        head = grp[0]
        for ref in grp[1:]:
            uf.union(head, ref)

    # 2. Structural analog motifs in deterministic priority order
    for grp in atomic_motif_groups:
        head = grp[0]
        for ref in grp[1:]:
            uf.union(head, ref)

    # 3. Link tail current sources to their differential pairs if combined component stays within cap
    for tail_ref, dp_refs in tail_links:
        r_tail = uf.find(tail_ref)
        r_dp = uf.find(dp_refs[0])
        if r_tail != r_dp and (uf.size[r_tail] + uf.size[r_dp]) <= max_devices_per_block:
            uf.union(r_tail, r_dp)

    grouped: dict[str, list[str]] = {}
    for ref in sorted(device_refs):
        root = uf.find(ref)
        grouped.setdefault(root, []).append(ref)

    sn_map: dict[str, tuple[str, ...]] = {}
    dev_to_sn: dict[str, str] = {}
    multi_count = 0
    for root in sorted(grouped.keys()):
        members = tuple(sorted(grouped[root]))
        sn_id = members[0]
        sn_map[sn_id] = members
        if len(members) > 1:
            multi_count += 1
        for ref in members:
            dev_to_sn[ref] = sn_id

    return sn_map, dev_to_sn, multi_count


def decompose_flat_spice_module(
    mod_doc: dict[str, Any],
    *,
    max_devices_per_block: int = 40,
    supply_nets: tuple[str, ...] = ("VDD", "VSS", "GND", "0", "AVDD", "AVSS", "DVDD", "DVSS", "VPWR", "VGND"),
    preserve_motifs: bool = True,
) -> tuple[dict[str, dict[str, Any]], PartitionReport]:
    """Partition a large flat CktIR module into hierarchical sub-blocks with automatic boundary ports."""
    top_name = str(mod_doc.get("module") or "IMPORTED_TOP").strip()
    devices: dict[str, str] = dict(mod_doc.get("devices") or {})
    if max_devices_per_block < 1:
        raise ValueError("max_devices_per_block must be >= 1.")

    valid_refs = set(devices.keys())
    match_groups, atomic_motif_groups, tail_links = _collect_motif_groups(mod_doc, valid_refs)
    tracked_groups = match_groups + atomic_motif_groups

    if len(devices) <= max_devices_per_block:
        _, _, sn_count = _build_super_nodes(
            list(devices.keys()),
            match_groups,
            atomic_motif_groups,
            tail_links,
            max_devices_per_block=max_devices_per_block,
            preserve_motifs=preserve_motifs,
        )
        rep = PartitionReport(
            top_module=top_name,
            total_devices=len(devices),
            num_blocks=1 if devices else 0,
            max_block_size=len(devices),
            cut_nets=0,
            block_sizes={top_name: len(devices)} if devices else {},
            super_node_count=sn_count,
            split_motif_count=0,
            diagnostics=(),
        )
        return {top_name: format_ckt_dict(dict(mod_doc), normalize_numbers=True)}, rep

    supply_upper = {s.upper() for s in supply_nets}
    dev_nets: dict[str, list[str]] = {ref: _extract_device_nets(decl) for ref, decl in devices.items()}
    net_to_devs: dict[str, list[str]] = {}
    for ref, nets in dev_nets.items():
        for net in set(nets):
            net_to_devs.setdefault(net, []).append(ref)

    super_nodes, dev_to_sn, sn_count = _build_super_nodes(
        list(devices.keys()),
        match_groups,
        atomic_motif_groups,
        tail_links,
        max_devices_per_block=max_devices_per_block,
        preserve_motifs=preserve_motifs,
    )

    # Build sparse inverse-degree weighted adjacency over super-nodes (skip supplies & high-fanout buses)
    sn_adj: dict[str, dict[str, float]] = {sn_id: {} for sn_id in super_nodes}
    for net, refs in net_to_devs.items():
        if net.upper() in supply_upper:
            continue
        sn_set = sorted({dev_to_sn[r] for r in refs})
        deg = len(sn_set)
        if deg < 2 or deg > 24:
            continue
        w = 1.0 / (deg - 1)
        for i in range(deg):
            u = sn_set[i]
            au = sn_adj[u]
            for j in range(i + 1, deg):
                v = sn_set[j]
                au[v] = au.get(v, 0.0) + w
                sn_adj[v][u] = sn_adj[v].get(u, 0.0) + w

    # Deterministic affinity-guided greedy clustering over atomic super-nodes
    unassigned = set(super_nodes.keys())
    clusters: list[list[str]] = []
    diagnostics: list[str] = []

    # Handle any single oversized super-node intact rather than tearing a matched pair/motif
    for sn_id in sorted(super_nodes.keys()):
        members = super_nodes[sn_id]
        if len(members) > max_devices_per_block:
            unassigned.remove(sn_id)
            clusters.append(list(members))
            preview = ", ".join(members[:4]) + ("..." if len(members) > 4 else "")
            diagnostics.append(
                f"OVERSIZED_SUPER_NODE: super-node ({len(members)} devices: {preview}) "
                f"exceeds max_devices_per_block={max_devices_per_block}; kept intact to preserve motif/match integrity."
            )

    for seed in sorted(super_nodes.keys()):
        if seed not in unassigned:
            continue
        cluster = list(super_nodes[seed])
        unassigned.remove(seed)
        frontier: dict[str, float] = {}
        for nb, w in sn_adj[seed].items():
            if nb in unassigned:
                frontier[nb] = frontier.get(nb, 0.0) + w
        while len(cluster) < max_devices_per_block and frontier:
            remaining_cap = max_devices_per_block - len(cluster)
            fitting = [
                nb
                for nb in frontier
                if nb in unassigned and len(super_nodes[nb]) <= remaining_cap
            ]
            if not fitting:
                break
            best_nb = min(fitting, key=lambda r: (-frontier[r], r))
            del frontier[best_nb]
            if best_nb not in unassigned:
                continue
            cluster.extend(super_nodes[best_nb])
            unassigned.remove(best_nb)
            for nb, w in sn_adj[best_nb].items():
                if nb in unassigned:
                    frontier[nb] = frontier.get(nb, 0.0) + w
        clusters.append(cluster)

    top_ports = dict(mod_doc.get("ports") or {})
    top_port_names = set(top_ports.keys())
    dev_to_cluster: dict[str, int] = {
        ref: cid for cid, cl in enumerate(clusters) for ref in cl
    }

    split_motif_count = 0
    for grp in tracked_groups:
        owners = {dev_to_cluster[r] for r in grp if r in dev_to_cluster}
        if len(owners) > 1:
            split_motif_count += 1

    modules: dict[str, dict[str, Any]] = {}
    imports: dict[str, str] = {}
    instances: dict[str, str] = {}
    block_sizes: dict[str, int] = {}
    cut_net_set: set[str] = set()

    for cid, cl in enumerate(clusters):
        blk_name = f"{top_name}_BLK_{cid:02d}"
        cl_set = set(cl)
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
        blk_matches = [list(grp) for grp in match_groups if all(r in cl_set for r in grp)]
        if blk_matches:
            blk_doc["constraints"] = {"match": blk_matches}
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
        super_node_count=sn_count,
        split_motif_count=split_motif_count,
        diagnostics=tuple(diagnostics),
    )
    return modules, rep
