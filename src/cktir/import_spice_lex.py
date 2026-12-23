"""SPICE lexical preprocessing, statement coverage ledger, and source-term parser."""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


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



_NUMERIC_OR_EXPR_RE = re.compile(r"^(?:[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?[a-zA-Z]*|\{.+\})$")
_XSCHEM_PIN_RE = re.compile(r"^\*\.(ipin|opin|iopin)\s+(\S+)", re.I)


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


_PDK_STDCELL_RULES: dict[str, tuple[re.Pattern[str], ...]] = {
    "sky130": (
        re.compile(r"^sky130_(?:fd|ef)_sc_(?:hd|hs|ms|ls|hvl|lp)__", re.I),
    ),
    "gf180mcu": (
        re.compile(r"^gf180mcu_fd_sc_", re.I),
    ),
    "ihp_sg13g2": (
        re.compile(r"^sg13g2_", re.I),
    ),
}


def _is_pdk_stdcell_model(model: str, pdk_profile: str = "auto") -> bool:
    """Return True if model matches a known open-PDK standard cell naming prefix."""
    prof = (pdk_profile or "auto").strip().lower()
    if prof == "none":
        return False
    families = tuple(_PDK_STDCELL_RULES.keys()) if prof == "auto" else (prof,)
    return any(pat.match(model) for fam in families for pat in _PDK_STDCELL_RULES.get(fam, ()))


_SUPPLY_PORT_RE = re.compile(
    r"^(?:0|GND\w*|VSS\w*|VDD\w*|AVSS\w*|AVDD\w*|DVSS\w*|DVDD\w*|VCC\w*|VEE\w*|VPWR\w*|VGND\w*|VPB\w*|VNB\w*|SUB\w*|BULK\w*)$",
    re.I,
)
_CLOCK_PORT_RE = re.compile(r"^(?:CLK|CK|PHI)\w*$", re.I)
_DIGITAL_PORT_RE = re.compile(r"^(?:EN|ENB|RST|RSTB|RESET|SEL|DIN|D_IN|SW\d*|B_?[PN]?\d*|D\d+|CODE\w*)$", re.I)
_BIAS_PORT_RE = re.compile(r"^(?:V(?:B[NP]?\d*|BIAS\w*|CAS[NP]?\w*|REF\w*)|I(?:BIAS|REF)\w*)$", re.I)
_PIN_ORDER: dict[str, tuple[str, ...]] = {
    "nmos": ("D", "G", "S", "B"),
    "pmos": ("D", "G", "S", "B"),
    "npn": ("C", "B", "E", "SUB"),
    "pnp": ("C", "B", "E", "SUB"),
    "diode": ("A", "K"),
    "res": ("P", "N"),
    "cap": ("P", "N"),
    "ind": ("P", "N"),
    "vsrc": ("P", "N"),
    "isrc": ("P", "N"),
    "vcvs": ("P", "N", "CP", "CN"),
    "vccs": ("P", "N", "CP", "CN"),
    "vswitch": ("P", "N", "CP", "CN"),
    "ccvs": ("P", "N"),
    "cccs": ("P", "N"),
}
_SUBSTRATE_PINS = frozenset({"B", "SUB", "DNW", "ISO"})


def _find_default_sandbox_root(src: Path) -> Path:
    """Return nearest ancestor directory containing .git, falling back to src.parent."""
    resolved_parent = src.resolve().parent
    for cand in (resolved_parent, *resolved_parent.parents):
        if (cand / ".git").exists():
            return cand
    return resolved_parent


def _expand_spice_includes(
    src: Path,
    *,
    sandbox_root: str | Path | None = None,
    pdk_profile: str = "auto",
    is_pdk_lib_ref: Callable[[str, str], bool] | None = None,
) -> tuple[str, StatementLedger]:
    """Recursively inline sandboxed .include files with symlink-escape and cycle guards."""
    entry = src.resolve()
    root = (Path(sandbox_root) if sandbox_root is not None else src.parent).resolve()
    ledger = StatementLedger()
    included_done: set[Path] = set()

    def _walk(cur: Path, active: list[Path], depth: int) -> list[str]:
        out: list[str] = []
        in_control = False
        for lineno, raw in enumerate(cur.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = raw.strip()
            low = stripped.lower()
            if low.startswith(".control"):
                in_control = True
                out.append(raw)
                continue
            if low.startswith(".endc"):
                in_control = False
                out.append(raw)
                continue
            if depth > 0 and not in_control and (low == ".end" or low.startswith((".end ", ".end\t"))):
                continue
            if not in_control and low.startswith((".include ", ".incpslt ")):
                parts = stripped.split(None, 1)
                inc_raw = parts[1].strip().strip('"').strip("'") if len(parts) >= 2 else ""
                if is_pdk_lib_ref is not None and is_pdk_lib_ref(inc_raw, pdk_profile):
                    out.append(raw)
                    continue
                if not inc_raw or re.match(r"^[A-Za-z]:", inc_raw):
                    ledger.add(lineno, "refused", stripped, "External or escaping include path denied")
                    ledger.warn(
                        "SPICE_INCLUDE_SANDBOX_VIOLATION",
                        f"External or escaping include '{inc_raw}' outside sandbox '{root}'. Pass --sandbox-root <repo_root> to allow cross-directory includes.",
                        f"{cur.name}:{lineno}",
                    )
                    continue
                raw_p = Path(inc_raw)
                cand_unresolved = raw_p if raw_p.is_absolute() else (cur.parent / raw_p)
                cand = cand_unresolved.resolve()
                in_sandbox = (cand == root) or (root in cand.parents)
                if not in_sandbox:
                    ledger.add(lineno, "refused", stripped, "External or escaping include path denied")
                    ledger.warn(
                        "SPICE_INCLUDE_SANDBOX_VIOLATION",
                        f"External or escaping include '{inc_raw}' resolves outside sandbox '{root}'. Pass --sandbox-root <repo_root> to allow cross-directory includes.",
                        f"{cur.name}:{lineno}",
                    )
                    continue
                if cand in active:
                    chain = " -> ".join(p.name for p in (*active, cand))
                    ledger.add(lineno, "refused", stripped, f"Circular include cycle: {chain}")
                    ledger.warn(
                        "SPICE_INCLUDE_CYCLE",
                        f"Circular .include cycle detected ({chain}).",
                        f"{cur.name}:{lineno}",
                    )
                    continue
                if cand.is_file():
                    if cand in included_done:
                        ledger.add(lineno, "preserved", stripped, f"already included {cand.name}")
                        continue
                    ledger.add(lineno, "preserved", stripped, f"inlined {cand.name}")
                    out.extend(_walk(cand, [*active, cand], depth + 1))
                    included_done.add(cand)
                    continue
            out.append(raw)
        return out

    combined = "\n".join(_walk(entry, [entry], 0))
    return combined, ledger


def _parse_decl_pins(decl: str) -> tuple[str, dict[str, str]]:
    head, sep, rest = decl.partition("(")
    if not sep:
        return head.strip().split(".")[0].lower(), {}
    pin_str, _, _ = rest.partition(")")
    kind = head.strip().split(".")[0].lower()
    order = _PIN_ORDER.get(kind, ())
    pins: dict[str, str] = {}
    pos = 0
    for tok in pin_str.split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            pins[k.upper()] = v
        elif pos < len(order):
            pins[order[pos]] = tok
            pos += 1
    return kind, pins


def _infer_subckt_port_roles(
    ports: Mapping[str, str],
    devices: Mapping[str, str],
    instances: Mapping[str, str],
    xschem_port_dirs: Mapping[str, str],
    child_port_roles: Mapping[str, Mapping[str, str]],
) -> dict[str, str]:
    """Conservatively infer subckt port directions/categories from topology."""
    port_set = set(ports.keys())
    rail_nets = {p for p in port_set if _SUPPLY_PORT_RE.match(p)}
    parsed_devs: list[tuple[str, dict[str, str]]] = []
    mos_ds_kinds: dict[frozenset[str], set[str]] = {}
    source_nets: set[str] = set()
    gate_nets: set[str] = set()

    for decl in devices.values():
        kind, pins = _parse_decl_pins(decl)
        parsed_devs.append((kind, pins))
        for net in pins.values():
            if _SUPPLY_PORT_RE.match(net):
                rail_nets.add(net)
        if kind in ("nmos", "pmos"):
            d_n, g_n, s_n = pins.get("D", ""), pins.get("G", ""), pins.get("S", "")
            if s_n:
                source_nets.add(s_n)
            if g_n:
                gate_nets.add(g_n)
            if d_n and s_n and d_n != s_n and d_n not in rail_nets and s_n not in rail_nets:
                mos_ds_kinds.setdefault(frozenset((d_n, s_n)), set()).add(kind)

    sub_only: dict[str, int] = {p: 0 for p in ports}
    ctrl: dict[str, int] = {p: 0 for p in ports}
    ctrl_bias: dict[str, int] = {p: 0 for p in ports}
    ctrl_nonbias: dict[str, int] = {p: 0 for p in ports}
    active_drv: dict[str, int] = {p: 0 for p in ports}
    bilateral: dict[str, int] = {p: 0 for p in ports}
    passive: dict[str, int] = {p: 0 for p in ports}

    for kind, pins in parsed_devs:
        if kind in ("nmos", "pmos"):
            d_n, g_n, s_n = pins.get("D", ""), pins.get("G", ""), pins.get("S", "")
            diode_tied = bool(d_n and d_n == g_n)
            ds_pair = frozenset((d_n, s_n))
            is_pass_gate = (
                len(mos_ds_kinds.get(ds_pair, ())) >= 2
                or (d_n in port_set and s_n in port_set and d_n not in rail_nets and s_n not in rail_nets)
            )
            is_bias_mos = (s_n in rail_nets) and (d_n in source_nets or d_n in gate_nets or diode_tied)
            for pname, net in pins.items():
                if net not in port_set:
                    continue
                if pname in _SUBSTRATE_PINS:
                    sub_only[net] += 1
                elif pname == "G":
                    if diode_tied:
                        bilateral[net] += 1
                    else:
                        ctrl[net] += 1
                        if is_bias_mos:
                            ctrl_bias[net] += 1
                        else:
                            ctrl_nonbias[net] += 1
                elif pname == "D":
                    if diode_tied or is_pass_gate:
                        bilateral[net] += 1
                    else:
                        active_drv[net] += 1
                else:
                    bilateral[net] += 1
        elif kind in ("npn", "pnp"):
            c_n, b_n = pins.get("C", ""), pins.get("B", "")
            diode_tied = bool(c_n and c_n == b_n)
            for pname, net in pins.items():
                if net not in port_set:
                    continue
                if pname in _SUBSTRATE_PINS:
                    sub_only[net] += 1
                elif pname == "B" and not diode_tied:
                    ctrl[net] += 1
                    ctrl_nonbias[net] += 1
                elif pname == "C" and not diode_tied:
                    active_drv[net] += 1
                else:
                    bilateral[net] += 1
        elif kind in ("vcvs", "vccs", "ccvs", "cccs", "vswitch"):
            for pname, net in pins.items():
                if net not in port_set:
                    continue
                if pname in ("CP", "CN"):
                    ctrl[net] += 1
                    ctrl_nonbias[net] += 1
                elif pname in ("P", "N") and kind != "vswitch":
                    active_drv[net] += 1
                else:
                    bilateral[net] += 1
        elif kind in ("res", "cap", "ind"):
            for pname, net in pins.items():
                if net not in port_set:
                    continue
                if pname in _SUBSTRATE_PINS:
                    sub_only[net] += 1
                else:
                    passive[net] += 1
        else:
            for pname, net in pins.items():
                if net not in port_set:
                    continue
                if pname in _SUBSTRATE_PINS:
                    sub_only[net] += 1
                else:
                    bilateral[net] += 1

    for decl in instances.values():
        mod_head, sep, rest = decl.partition("(")
        if not sep:
            continue
        cmod = mod_head.strip()
        c_roles = child_port_roles.get(cmod, {})
        pin_str, _, _ = rest.partition(")")
        for tok in pin_str.split():
            if "=" not in tok:
                continue
            cp, net = tok.split("=", 1)
            if net not in port_set:
                continue
            role = c_roles.get(cp, "inout signal")
            if role.startswith("in "):
                ctrl[net] += 1
                if role == "in bias":
                    ctrl_bias[net] += 1
                else:
                    ctrl_nonbias[net] += 1
            elif role.startswith("out "):
                active_drv[net] += 1
            elif role.endswith(" power"):
                sub_only[net] += 1
            else:
                bilateral[net] += 1

    inferred: dict[str, str] = {}
    for p in ports:
        has_other = bool(ctrl[p] or active_drv[p] or bilateral[p] or passive[p])
        is_power = bool(_SUPPLY_PORT_RE.match(p)) or (sub_only[p] > 0 and not has_other)
        if is_power:
            direction, cat = "inout", "power"
        elif ctrl[p] > 0 and not (active_drv[p] or bilateral[p] or passive[p]):
            direction = "in"
            if _CLOCK_PORT_RE.match(p):
                cat = "clock"
            elif _DIGITAL_PORT_RE.match(p):
                cat = "digital"
            elif (ctrl_bias[p] > 0 and ctrl_nonbias[p] == 0) or _BIAS_PORT_RE.match(p):
                cat = "bias"
            else:
                cat = "signal"
        elif active_drv[p] > 0 and not (ctrl[p] or bilateral[p]):
            direction, cat = "out", "signal"
        else:
            direction, cat = "inout", "signal"
        if p in xschem_port_dirs:
            direction = xschem_port_dirs[p]
        inferred[p] = f"{direction} {cat}"
    return inferred
