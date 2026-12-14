"""Open-PDK SPICE primitive registry and multi-terminal RF passive formatting helpers."""
from __future__ import annotations

import re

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
        (re.compile(r"^(?:rhigh|rppd|rsil|ntap1|ptap1)$", re.I), "res", 2),
        (re.compile(r"^sg13_(?:lv|hv)_svaricap$", re.I), "cap", 4),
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


def _is_known_pdk_lib_ref(raw_path: str, pdk_profile: str = "auto") -> bool:
    """Return True if an external .lib/.include path is a recognized open-PDK model library."""
    cleaned = raw_path.strip().strip("\"'")
    if not cleaned or ".." in cleaned.replace("\\", "/").split("/"):
        return False
    if (pdk_profile or "auto").strip().lower() == "none":
        return False
    return bool(_PDK_LIB_REF_RE.search(cleaned))


def _format_pdk_primitive_decl(kind: str, nets: list[str], model: str, kv: list[str]) -> str | None:
    """Format a PDK primitive call (X-prefixed or multi-pin R/C/L) as a canonical CktIR declaration."""
    kv_out = list(kv)
    if not any(t.lower().startswith("md=") for t in kv_out):
        kv_out.insert(0, f"md={model}")
    tail = " ".join(kv_out)
    if kind in ("nmos", "pmos") and len(nets) >= 4:
        d, g, s, b = nets[:4]
        return f"{kind} ({d} {g} {s} B={b}) {tail}".rstrip()
    if kind in ("res", "cap", "ind") and len(nets) >= 2:
        if kind == "cap" and len(nets) >= 4:
            pins = f"{nets[0]} {nets[2]} CTRL={nets[1]} SUB={nets[3]}"
        elif len(nets) >= 3:
            pins = f"{nets[0]} {nets[1]} SUB={nets[2]}"
        else:
            pins = f"{nets[0]} {nets[1]}"
        return f"{kind} ({pins}) {tail}".rstrip()
    if kind in ("npn", "pnp") and len(nets) >= 3:
        pins = f"{nets[0]} {nets[1]} {nets[2]} SUB={nets[3]}" if len(nets) >= 4 else f"{nets[0]} {nets[1]} {nets[2]}"
        return f"{kind} ({pins}) {tail}".rstrip()
    if kind == "diode" and len(nets) >= 2:
        pins = f"{nets[0]} {nets[1]} SUB={nets[2]}" if len(nets) >= 3 else f"{nets[0]} {nets[1]}"
        return f"{kind} ({pins}) {tail}".rstrip()
    return None


def _parse_pdk_passive_element(
    kind: str, tokens: list[str], *, pdk_profile: str = "auto",
) -> str | None:
    """Parse 3/4-terminal R/C/L PDK passives (e.g., rfcmim, sg13_hv_svaricap) without losing pins."""
    non_kv: list[str] = []
    kv: list[str] = []
    for tok in tokens[1:]:
        if "=" in tok and not tok.startswith("{"):
            kv.append(tok)
        else:
            non_kv.append(tok)
    if len(non_kv) < 4:
        return None
    model = non_kv[-1]
    nets = non_kv[:-1]
    prim = _resolve_pdk_primitive(model, pdk_profile)
    if prim is None:
        return None
    pkind, min_pins = prim
    if pkind != kind or len(nets) < min_pins:
        return None
    return _format_pdk_primitive_decl(pkind, nets, model, kv)


_BSRC_LINE_RE = re.compile(r"^\S+\s+\S+\s+\S+\s+([vViI])\s*=\s*(.+)$")


def parse_extended_spice_element(
    prefix: str, ref: str, tokens: list[str], raw_line: str,
) -> tuple[str, str, str, bool] | None:
    """Parse K (mutual inductor), S (voltage-controlled switch), and B (behavioral source) elements."""
    if prefix == "K" and len(tokens) >= 4:
        l1, l2, k_val = tokens[1], tokens[2], tokens[3]
        return ("devices", ref, f"mutual () {k_val} l1={l1} l2={l2}", True)
    if prefix == "S" and len(tokens) >= 6:
        p, n, cp, cn, model = tokens[1:6]
        kv = [t for t in tokens[6:] if "=" in t]
        if model.lower() != "vswitch":
            kv.insert(0, f"md={model}")
        return ("devices", ref, f"vswitch ({p} {n} {cp} {cn}) {' '.join(kv)}".rstrip(), True)
    if prefix == "B" and len(tokens) >= 4:
        m = _BSRC_LINE_RE.match(raw_line.strip())
        if not m:
            return None
        btype = m.group(1).upper()
        expr = m.group(2).strip().strip('"').replace('"', "'")
        return ("devices", ref, f'bsrc ({tokens[1]} {tokens[2]}) {btype}="{expr}"', True)
    return None
