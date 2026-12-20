"""Engineering-suffix normalizer and canonical formatter for CktIR files."""
from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

# SPICE-compatible engineering suffixes (note: 'm' is milli, 'meg' is mega)
_ENG_SUFFIX_TO_EXP: dict[str, int] = {
    "f": -15, "p": -12, "n": -9, "u": -6, "m": -3, "k": 3, "meg": 6, "g": 9, "t": 12,
}

_EXP_TO_CANONICAL_SUFFIX: dict[int, str] = {
    -15: "f", -12: "p", -9: "n", -6: "u", -3: "m", 0: "", 3: "k", 6: "meg", 9: "G", 12: "T",
}

_NUM_RE = re.compile(
    r"^(?P<sign>[+-]?)(?P<mantissa>(?:\d+(?:\.\d*)?|\.\d+))(?:(?P<sci>[eE][+-]?\d+)|(?P<suffix>meg|[fpnukgtFPNUKGTmM]))?$"
)

_CANONICAL_TOP_KEYS = (
    "$schema", "module", "kind", "desc", "imports", "params", "ports", "devices", "instances", "constraints", "hints",
    "specs", "sim", "semantics", "extensions",
)

_NUMERIC_PARAM_KEYS = frozenset(
    {"w", "l", "dc", "ac", "v0", "v1", "td", "tr", "tf", "pw", "per", "vo", "va", "freq", "theta"}
)


def parse_eng_number(token: str) -> float | None:
    """Parse a SPICE engineering number string into a float, or return None if non-numeric."""
    raw = token.strip()
    if not raw or "{" in raw or "}" in raw:
        return None
    m = _NUM_RE.match(raw)
    if not m:
        return None
    base = float(f"{m.group('sign')}{m.group('mantissa')}")
    if m.group("sci"):
        return base * (10.0 ** int(m.group("sci")[1:]))
    suffix = m.group("suffix")
    if suffix:
        exp = _ENG_SUFFIX_TO_EXP.get(suffix.lower())
        if exp is None:
            return None
        return base * (10.0 ** exp)
    return base


def normalize_eng_number(token: str) -> str:
    """Normalize a numeric literal to canonical SPICE engineering notation (e.g. 1e3 -> 1k, 2e-12 -> 2p)."""
    val = parse_eng_number(token)
    if val is None or not math.isfinite(val):
        return token
    if val == 0.0:
        return "0"

    sign = "-" if val < 0 else ""
    abs_val = abs(val)
    exp3 = int(math.floor(math.log10(abs_val) / 3.0)) * 3
    exp3 = max(-15, min(12, exp3))
    scaled = abs_val / (10.0 ** exp3)

    # Handle floating-point boundary like 999.9999999999999 -> 1000
    if round(scaled, 10) >= 1000.0 and exp3 < 12:
        exp3 += 3
        scaled = abs_val / (10.0 ** exp3)

    # Keep plain numbers in [0.01, 1000) without 'm' suffix (e.g. 0.5, 0.9, 1.8 stay as-is)
    if exp3 == -3 and abs_val >= 0.01:
        exp3 = 0
        scaled = abs_val

    mantissa = f"{scaled:.10g}"
    if "e" in mantissa or "E" in mantissa:
        mantissa = f"{scaled:.10f}".rstrip("0").rstrip(".")
    suffix = _EXP_TO_CANONICAL_SUFFIX[exp3]
    return f"{sign}{mantissa}{suffix}"


def _format_device_line(raw: str) -> str:
    """Normalize numeric value & electrical parameter tokens in a device line."""
    from .parser import _LINE_WITH_PARENS_RE, _tokenize_args

    stripped = str(raw or "").strip()
    m = _LINE_WITH_PARENS_RE.match(stripped)
    if not m:
        return stripped
    head = m.group("head").strip()
    pins = " ".join(m.group("pins").strip().split())
    tail = m.group("tail").strip()
    if not tail:
        return f"{head} ({pins})"

    tokens = _tokenize_args(tail)
    out_tokens: list[str] = []
    for idx, tok in enumerate(tokens):
        if "=" in tok:
            k, v = tok.split("=", 1)
            if k in _NUMERIC_PARAM_KEYS:
                v = normalize_eng_number(v)
            out_tokens.append(f"{k}={v}")
        elif idx == 0:
            out_tokens.append(normalize_eng_number(tok))
        else:
            out_tokens.append(tok)
    return f"{head} ({pins}) {' '.join(out_tokens)}"



def _format_instance_line(raw: str) -> str:
    """Normalize numeric `$param=val` override tokens in an instance line."""
    from .parser import _LINE_WITH_PARENS_RE, _tokenize_args

    stripped = str(raw or "").strip()
    m = _LINE_WITH_PARENS_RE.match(stripped)
    if not m:
        return stripped
    head = m.group("head").strip()
    pins = " ".join(m.group("pins").strip().split())
    tail = m.group("tail").strip()
    if not tail:
        return f"{head} ({pins})"

    tokens = _tokenize_args(tail)
    out_tokens: list[str] = []
    for tok in tokens:
        if "=" in tok and not tok.startswith("{"):
            k, v = tok.split("=", 1)
            out_tokens.append(f"{k}={normalize_eng_number(v)}")
        else:
            out_tokens.append(tok)
    return f"{head} ({pins}) {' '.join(out_tokens)}"


def format_ckt_dict(data: Mapping[str, Any], *, normalize_numbers: bool = True) -> dict[str, Any]:
    """Return a canonically ordered and optionally engineering-normalized CktIR dictionary."""
    ordered: dict[str, Any] = {}
    for key in _CANONICAL_TOP_KEYS:
        if key in data:
            ordered[key] = data[key]
    for key, val in data.items():
        if key not in ordered:
            ordered[key] = val

    if normalize_numbers:
        if isinstance(ordered.get("params"), dict):
            ordered["params"] = {str(k): normalize_eng_number(str(v)) for k, v in ordered["params"].items()}
        if isinstance(ordered.get("devices"), dict):
            ordered["devices"] = {
                str(ref): _format_device_line(str(line)) for ref, line in ordered["devices"].items()
            }
        if isinstance(ordered.get("instances"), dict):
            ordered["instances"] = {
                str(iname): _format_instance_line(str(line)) for iname, line in ordered["instances"].items()
            }
    if "semantics" in ordered and not ordered["semantics"]:
        del ordered["semantics"]
    if "extensions" in ordered and not ordered["extensions"]:
        del ordered["extensions"]
    return ordered


def format_ckt_json(path: str | Path, *, normalize_numbers: bool = True) -> str:
    """Read and return canonically formatted JSON text for a .ckt.json file."""
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    formatted = format_ckt_dict(data, normalize_numbers=normalize_numbers)
    return json.dumps(formatted, indent=2, ensure_ascii=False) + "\n"
