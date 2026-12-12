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
    "R": "res", "C": "cap", "L": "ind", "D": "diode", "E": "vcvs", "G": "vccs", "V": "vsrc", "I": "isrc",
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
            "instance": 0, "definition": 0, "declaration": 0, "preserved": 0, "pdk_lib_ref": 0, "unresolved": 0,
            "refused": 0,
        }
        for e in self.entries:
            counts[e.fate] = counts.get(e.fate, 0) + 1
        return {
            "code": "SPICE_IMPORT_COVERAGE", "total_statements": len(self.entries), "counts": counts,
            "complete": counts["unresolved"] == 0 and counts["refused"] == 0, "warnings": list(self.warnings),
        }


_VALID_PDK_PROFILES = frozenset({"auto", "sky130", "gf180mcu", "ihp_sg13g2", "none"})

_PDK_PRIMITIVE_RULES: dict[str, tuple[tuple[re.Pattern[str], str, int], ...]] = {
    "sky130": (
        (re.compile(r"^sky130_fd_pr__(?:special_)?nfet_", re.I), "nmos", 4),
        (re.compile(r"^sky130_fd_pr__(?:special_)?pfet_", re.I), "pmos", 4),
        (re.compile(r"^sky130_fd_pr__res_", re.I), "res", 2), (re.compile(r"^sky130_fd_pr__cap_", re.I), "cap", 2),
        (re.compile(r"^sky130_fd_pr__pnp_", re.I), "pnp", 3), (re.compile(r"^sky130_fd_pr__npn_", re.I), "npn", 3),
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
        (re.compile(r"^(?:cmim|cap_cmim|rfcmim)$", re.I), "cap", 2), (re.compile(r"^npn13g2", re.I), "npn", 3),
        (re.compile(r"^pnpmpa", re.I), "pnp", 3), (re.compile(r"^(?:dantenna|dpantenna|diodenw)$", re.I), "diode", 2),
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


def _format_pdk_primitive_decl(kind: str, nets: list[str], model: str, kv: list[str]) -> str | None:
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


_SIN_KEYS = ("vo", "va", "freq", "td", "theta")
_PULSE_KEYS = ("v0", "v1", "td", "tr", "tf", "pw", "per")


def _split_source_parens(tokens: list[str]) -> list[str]:
    out: list[str] = []
    for tok in tokens:
        if tok.startswith("{") and tok.endswith("}"):
            out.append(tok)
            continue
        buf: list[str] = []
        depth = 0
        for ch in tok:
            if ch == "{":
                depth += 1
                buf.append(ch)
            elif ch == "}":
                depth = max(0, depth - 1)
                buf.append(ch)
            elif depth == 0 and ch in ("(", ")", ","):
                if buf:
                    out.append("".join(buf))
                    buf = []
                if ch in ("(", ")"):
                    out.append(ch)
            else:
                buf.append(ch)
        if buf:
            out.append("".join(buf))
    return out


def _parse_source_terms(tokens: list[str]) -> tuple[str, dict[str, str]]:
    """Parse SPICE V/I source terms (DC, AC, SIN, PULSE, PWL) into (variant, attrs).

    Raises ValueError on unsupported or malformed waveforms instead of guessing DC.
    """
    stream = _split_source_parens(tokens)
    if not stream:
        raise ValueError("Empty source specification")
    attrs: dict[str, str] = {}
    waveform: str | None = None
    i = 0
    n = len(stream)
    while i < n:
        tok = stream[i]
        up = tok.upper()
        if up == "DC":
            if i + 1 >= n or stream[i + 1] in ("(", ")"):
                raise ValueError("Missing value after DC keyword")
            attrs["dc"] = stream[i + 1]
            i += 2
        elif up == "AC":
            if i + 1 >= n or stream[i + 1] in ("(", ")"):
                raise ValueError("Missing value after AC keyword")
            attrs["ac"] = stream[i + 1]
            i += 2
            if i < n and _NUMERIC_OR_EXPR_RE.match(stream[i]):
                attrs["ac_phase"] = stream[i]
                i += 1
        elif up in ("SIN", "PULSE", "PWL"):
            if waveform is not None:
                raise ValueError(f"Multiple transient waveforms in source: {waveform} and {up.lower()}")
            if i + 1 >= n or stream[i + 1] != "(":
                raise ValueError(f"Expected '(' after {up}")
            j = i + 2
            depth = 1
            inner: list[str] = []
            while j < n and depth > 0:
                if stream[j] == "(":
                    depth += 1
                elif stream[j] == ")":
                    depth -= 1
                    if depth == 0:
                        break
                inner.append(stream[j])
                j += 1
            if depth != 0:
                raise ValueError(f"Unbalanced parentheses in {up} source")
            if up == "SIN":
                if not (3 <= len(inner) <= len(_SIN_KEYS)):
                    raise ValueError(f"SIN expects 3..{len(_SIN_KEYS)} args, got {len(inner)}")
                for k, v in zip(_SIN_KEYS, inner, strict=False):
                    attrs[k] = v
            elif up == "PULSE":
                if not (2 <= len(inner) <= len(_PULSE_KEYS)):
                    raise ValueError(f"PULSE expects 2..{len(_PULSE_KEYS)} args, got {len(inner)}")
                for k, v in zip(_PULSE_KEYS, inner, strict=False):
                    attrs[k] = v
            else:
                if len(inner) < 2 or len(inner) % 2 != 0:
                    raise ValueError(f"PWL expects an even number (>=2) of time/value args, got {len(inner)}")
                attrs["points"] = " ".join(inner)
            waveform = up.lower()
            i = j + 1
        elif _NUMERIC_OR_EXPR_RE.match(tok) and "dc" not in attrs and waveform is None:
            attrs["dc"] = tok
            i += 1
        else:
            raise ValueError(f"Unsupported or malformed source term '{tok}'")
    if not attrs:
        raise ValueError("Source specification contains no recognized terms")
    variant = waveform or ("ac" if "ac" in attrs else "dc")
    return variant, attrs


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
    top_options: dict[str, str] = {}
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
                "$schema": "cktir/v0.1", "module": name, "kind": "module", "params": params_dict, "ports": ports_dict,
                "devices": {}, "instances": {},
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
        if cur_subckt is not None:
            cur_subckt[sec][ref] = decl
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

    return modules, ledger


def import_spice_text(
    text: str, *, top_name: str = "IMPORTED_TOP", pdk_profile: str = "auto",
) -> dict[str, dict[str, Any]]:
    """Parse a SPICE netlist string into canonical CktIR module/testbench dictionaries."""
    modules, _ledger = import_spice_with_ledger(text, top_name=top_name, pdk_profile=pdk_profile)
    return modules


def import_spice_file(path: str | Path, out_dir: str | Path, *, pdk_profile: str = "auto") -> list[Path]:
    """Import a SPICE netlist file and write canonical .ckt.json file(s) into out_dir."""
    src = Path(path)
    mods, ledger = import_spice_with_ledger(
        src.read_text(encoding="utf-8"), top_name=src.stem.upper(), pdk_profile=pdk_profile
    )
    rep = ledger.coverage_report()
    if not rep["complete"]:
        bad = [f"line {e.line_no}: {e.text}" for e in ledger.entries if e.fate in ("unresolved", "refused")]
        raise ValueError(f"SPICE import failed for {src.name}: {'; '.join(bad[:5])}")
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
    decompose_flat_spice_module,
)
