"""SPICE lexical preprocessing, statement coverage ledger, and source-term parser."""
from __future__ import annotations

import re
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
