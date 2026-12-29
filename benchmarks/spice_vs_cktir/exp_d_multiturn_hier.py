"""Experiment D: Multi-Turn Hierarchical ECO & Three-Arm Information-Parity Benchmark.

Evaluates three arms on real SKY130 hierarchical SerDes subsystems from ``why250/serdes_sky130``
(``bias_v2.spice``, ``tx_sst_driver_5g_v6.spice``, ``monitor.spice``):

1. ``raw_spice`` (Arm 0): Full hierarchical SPICE netlist without constraint annotations.
2. ``annotated_spice`` (Arm 0+): Full hierarchical SPICE netlist WITH equivalent
   ``* @match`` / ``* @net`` comments (100% information parity with CktIR).
3. ``cktir`` (Arm 1): CktIR Tier-1 topological index + implicated submodule slice
   (progressive disclosure) + first-class executable constraints + ``<1 ms`` ERC/SVS + local patch.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cktir.erc import lint_design
from cktir.import_spice import import_spice_text
from cktir.index import build_modules_index, format_index_text
from cktir.parser import parse_design_dict
from cktir.svs import check_svs

from .llm_providers import LlmProvider
from .schema import (
    EcoTurnResult,
    ExpDArm,
    ExperimentDReport,
    LlmTranscriptRecord,
    TranscriptKey,
    append_transcript_jsonl,
    estimate_tokens,
    tokenizer_mode,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "serdes_sky130"
ALL_ARMS: tuple[ExpDArm, ...] = ("raw_spice", "annotated_spice", "cktir")

_CODE_FENCE_RE = re.compile(r"```(?:json|spice|sp|cir)?\s*\n(.*?)```", re.S)
_ELEM_RE = re.compile(r"^(\S+)\s+\(([^)]+)\)(.*)$")
_MATCH_COMMENT_RE = re.compile(
    r"^\*\s*@match\s+(\S+):\s*([^\s(]+)\s+params=\(([^)]+)\)\s+current=\(([^)]+)\)",
    re.I,
)
_NET_COMMENT_RE = re.compile(r"^\*\s*@net\s+(\S+):\s*(\S+)", re.I)

_PIN_ORDER = {
    "nmos": ["D", "G", "S", "B"],
    "pmos": ["D", "G", "S", "B"],
    "res": ["P", "N", "SUB"],
    "cap": ["P", "N"],
    "pnp": ["C", "B", "E"],
}


@dataclass(frozen=True)
class MatchConstraintSpec:
    """Executable matching constraint mirrored in both CktIR AST and Arm 0+ SPICE comments."""

    module: str
    refs: tuple[str, ...]
    params: tuple[str, ...]
    label: str


@dataclass(frozen=True)
class EcoStepSpec:
    """One sequential ECO turn in a 5-turn hierarchical workflow."""

    turn_index: int
    eco_kind: str
    target_module: str
    allowed_modules: tuple[str, ...]
    objective: str
    expected_params: dict[tuple[str, str, str], str] = field(default_factory=dict)
    expected_nets: dict[tuple[str, str, str], str] = field(default_factory=dict)
    forbidden_nets: dict[str, tuple[str, ...]] = field(default_factory=dict)
    tracked_net_comments: dict[str, tuple[str, ...]] = field(default_factory=dict)
    inject_faults: Callable[[dict[str, dict[str, Any]], str], tuple[dict[str, dict[str, Any]], str]] | None = None


@dataclass(frozen=True)
class HierarchicalEcoSuite:
    """Complete 5-turn sequential ECO benchmark suite for one real hierarchical circuit."""

    circuit_id: str
    spice_path: Path
    top_module: str
    constraints: tuple[MatchConstraintSpec, ...]
    tracked_nets: tuple[tuple[str, str], ...]
    steps: tuple[EcoStepSpec, ...]


def _norm_val(val: str) -> str:
    s = str(val).strip().lower()
    try:
        f = float(s)
        if f.is_integer():
            return str(int(f))
        return f"{f:g}"
    except ValueError:
        return s


def _parse_modules_ir(mods_dict: dict[str, dict[str, Any]]) -> dict[str, Any]:
    return {name: parse_design_dict(md).root for name, md in mods_dict.items()}


def _count_module_elements(mod_dict: dict[str, Any]) -> int:
    return len(mod_dict.get("devices", {})) + len(mod_dict.get("instances", {}))


def _count_total_elements(mods_dict: dict[str, dict[str, Any]]) -> int:
    return sum(_count_module_elements(m) for m in mods_dict.values())


def _get_elem_spec(mod_dict: dict[str, Any], ref: str) -> tuple[str, str] | None:
    if ref in mod_dict.get("devices", {}):
        return "devices", mod_dict["devices"][ref]
    if ref in mod_dict.get("instances", {}):
        return "instances", mod_dict["instances"][ref]
    return None


def get_elem_param(mod_dict: dict[str, Any], ref: str, param: str) -> str | None:
    """Read parameter ``param`` from either a primitive device or a subcircuit instance."""
    found = _get_elem_spec(mod_dict, ref)
    if found is None:
        return None
    _, spec = found
    m = _ELEM_RE.match(spec.strip())
    if not m:
        return None
    rest = m.group(3)
    pm = re.search(rf"(?:^|\s)\$?{re.escape(param)}=(\S+)", rest)
    return pm.group(1) if pm else None


def set_elem_param(mod_dict: dict[str, Any], ref: str, param: str, value: str) -> None:
    """Update parameter ``param`` on a primitive device or subcircuit instance in place."""
    found = _get_elem_spec(mod_dict, ref)
    if found is None:
        raise KeyError(f"Element {ref!r} not found in module {mod_dict.get('name')!r}")
    bucket, spec = found
    m = _ELEM_RE.match(spec.strip())
    if not m:
        raise ValueError(f"Malformed element spec for {ref}: {spec}")
    head, pins, rest = m.group(1), m.group(2), m.group(3)
    prefix = "$" if bucket == "instances" else ""
    pat = re.compile(rf"(^|\s)\$?{re.escape(param)}=\S+")
    if pat.search(rest):
        rest_new = pat.sub(rf"\g<1>{prefix}{param}={value}", rest, count=1)
    else:
        rest_new = f"{rest} {prefix}{param}={value}"
    mod_dict[bucket][ref] = f"{head} ({pins}){rest_new}"


def get_elem_pin_net(mod_dict: dict[str, Any], ref: str, pin: str) -> str | None:
    """Read connected net for ``pin`` on a primitive device or subcircuit instance."""
    found = _get_elem_spec(mod_dict, ref)
    if found is None:
        return None
    _, spec = found
    m = _ELEM_RE.match(spec.strip())
    if not m:
        return None
    head, pins_str = m.group(1), m.group(2)
    tokens = pins_str.split()
    for tok in tokens:
        if "=" in tok:
            k, v = tok.split("=", 1)
            if k == pin:
                return v
    kind = head.split(".")[0]
    order = _PIN_ORDER.get(kind)
    if order and pin in order:
        idx = order.index(pin)
        if idx < len(tokens):
            return tokens[idx]
    return None


def set_elem_pin(mod_dict: dict[str, Any], ref: str, pin: str, net: str) -> None:
    """Update pin connection ``pin`` -> ``net`` on a primitive device or subcircuit instance."""
    found = _get_elem_spec(mod_dict, ref)
    if found is None:
        raise KeyError(f"Element {ref!r} not found in module {mod_dict.get('name')!r}")
    bucket, spec = found
    m = _ELEM_RE.match(spec.strip())
    if not m:
        raise ValueError(f"Malformed element spec for {ref}: {spec}")
    head, pins_str, rest = m.group(1), m.group(2), m.group(3)
    tokens = pins_str.split()
    updated = False
    for i, tok in enumerate(tokens):
        if "=" in tok:
            k, _ = tok.split("=", 1)
            if k == pin:
                tokens[i] = f"{pin}={net}"
                updated = True
                break
    if not updated:
        kind = head.split(".")[0]
        order = _PIN_ORDER.get(kind)
        if not order or pin not in order:
            raise KeyError(f"Pin {pin!r} not found on {ref} ({head})")
        tokens[order.index(pin)] = net
    mod_dict[bucket][ref] = f"{head} ({' '.join(tokens)}){rest}"


def rename_net_in_module(mod_dict: dict[str, Any], old_net: str, new_net: str) -> int:
    """Atomically rename all occurrences of ``old_net`` to ``new_net`` inside a single module."""
    count = 0
    ports = mod_dict.get("ports", [])
    for i, p in enumerate(ports):
        if p == old_net:
            ports[i] = new_net
            count += 1
    for bucket in ("devices", "instances"):
        table = mod_dict.get(bucket, {})
        for ref, spec in list(table.items()):
            m = _ELEM_RE.match(spec.strip())
            if not m:
                continue
            head, pins_str, rest = m.group(1), m.group(2), m.group(3)
            tokens = pins_str.split()
            changed = False
            for i, tok in enumerate(tokens):
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    if v == old_net:
                        tokens[i] = f"{k}={new_net}"
                        changed = True
                        count += 1
                elif tok == old_net:
                    tokens[i] = new_net
                    changed = True
                    count += 1
            if changed:
                table[ref] = f"{head} ({' '.join(tokens)}){rest}"
    return count


def module_has_net(mod_dict: dict[str, Any], net_name: str) -> bool:
    """Return True if ``net_name`` appears on any port, device, or instance in ``mod_dict``."""
    if net_name in mod_dict.get("ports", []):
        return True
    for bucket in ("devices", "instances"):
        for spec in mod_dict.get(bucket, {}).values():
            m = _ELEM_RE.match(spec.strip())
            if not m:
                continue
            for tok in m.group(2).split():
                val = tok.split("=", 1)[1] if "=" in tok else tok
                if val == net_name:
                    return True
    return False


def check_constraints(
    mods_dict: dict[str, dict[str, Any]],
    constraints: tuple[MatchConstraintSpec, ...],
) -> tuple[bool, list[str]]:
    """Verify all executable ``@match`` constraints across both primitives and instances."""
    violations: list[str] = []
    for c in constraints:
        mod = mods_dict.get(c.module)
        if mod is None:
            violations.append(f"MATCH_MISSING_MODULE: {c.module}")
            continue
        for param in c.params:
            vals: dict[str, str | None] = {ref: get_elem_param(mod, ref, param) for ref in c.refs}
            normed = {ref: _norm_val(v) if v is not None else "<missing>" for ref, v in vals.items()}
            if len(set(normed.values())) > 1:
                detail = ", ".join(f"{r}.{param}={v}" for r, v in normed.items())
                violations.append(f"MATCH_PARAM_DRIFT[{c.module}/{c.label}]: {detail}")
    return len(violations) == 0, violations


def lint_hierarchy(
    mods_dict: dict[str, dict[str, Any]],
    constraints: tuple[MatchConstraintSpec, ...],
) -> list[str]:
    """Run CktIR static ERC across all modules plus executable hierarchy ``@match`` checks."""
    diags: list[str] = []
    for name, md in mods_dict.items():
        design = parse_design_dict(md)
        for d in lint_design(design):
            diags.append(f"{d.code}[{name}]: {d.message}")
    _, violations = check_constraints(mods_dict, constraints)
    diags.extend(violations)
    return diags


def count_cross_module_regressions(
    prev_mods: dict[str, dict[str, Any]],
    cand_mods: dict[str, dict[str, Any]],
    allowed_modules: tuple[str, ...],
) -> tuple[int, list[str]]:
    """Count regressions in modules outside ``allowed_modules`` via per-module 1-WL SVS + param parity."""
    regressions: list[str] = []
    allowed = set(allowed_modules)
    for mod_name, prev_md in prev_mods.items():
        if mod_name in allowed:
            continue
        cand_md = cand_mods.get(mod_name)
        if cand_md is None:
            regressions.append(f"missing_module:{mod_name}")
            continue
        prev_d = parse_design_dict(prev_md)
        cand_d = parse_design_dict(cand_md)
        if not prev_d.diagnostics and not cand_d.diagnostics:
            svs = check_svs(prev_d, cand_d)
            if not svs.equivalent:
                regressions.append(f"svs_mismatch:{mod_name}")
                continue
        if (
            prev_md.get("ports", []) != cand_md.get("ports", [])
            or prev_md.get("devices", {}) != cand_md.get("devices", {})
            or prev_md.get("instances", {}) != cand_md.get("instances", {})
        ):
            regressions.append(f"param_or_pin_regression:{mod_name}")
    return len(regressions), regressions


def annotate_spice_with_constraints(
    raw_spice: str,
    mods_dict: dict[str, dict[str, Any]],
    constraints: tuple[MatchConstraintSpec, ...],
    tracked_nets: tuple[tuple[str, str], ...],
) -> str:
    """Inject information-parity ``* @match`` and ``* @net`` comments into SPICE ``.subckt`` blocks."""
    by_mod: dict[str, list[str]] = {}
    for c in constraints:
        mod = mods_dict.get(c.module, {})
        cur_parts = []
        for p in c.params:
            v = get_elem_param(mod, c.refs[0], p)
            if v is not None:
                cur_parts.append(f"{p}={v}")
        line = (
            f"* @match {c.module}: {','.join(c.refs)} "
            f"params=({','.join(c.params)}) current=({','.join(cur_parts)}) ; {c.label}"
        )
        by_mod.setdefault(c.module, []).append(line)
    for mod_name, net_name in tracked_nets:
        by_mod.setdefault(mod_name, []).append(f"* @net {mod_name}: {net_name}")

    out: list[str] = []
    lines = raw_spice.splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i]
        out.append(ln)
        stripped = ln.strip()
        if stripped.lower().startswith(".subckt "):
            mod_name = stripped.split()[1]
            # advance past continuation lines starting with '+'
            while i + 1 < len(lines) and lines[i + 1].lstrip().startswith("+"):
                i += 1
                out.append(lines[i])
            for cmt in by_mod.get(mod_name, []):
                out.append(cmt)
        i += 1
    return "\n".join(out) + ("\n" if raw_spice.endswith("\n") else "")


def detect_comment_drift(
    spice_text: str,
    mods_dict: dict[str, dict[str, Any]],
) -> tuple[bool, list[str]]:
    """Detect when ``* @match`` or ``* @net`` comments in Annotated SPICE disagree with the netlist."""
    drifts: list[str] = []
    for raw_line in spice_text.splitlines():
        line = raw_line.strip()
        mm = _MATCH_COMMENT_RE.match(line)
        if mm:
            mod_name, refs_csv, _, cur_csv = mm.groups()
            mod = mods_dict.get(mod_name)
            if mod is None:
                continue
            refs = [r.strip() for r in refs_csv.split(",") if r.strip()]
            for item in cur_csv.split(","):
                if "=" not in item:
                    continue
                p_name, expected_v = (x.strip() for x in item.split("=", 1))
                for ref in refs:
                    actual_v = get_elem_param(mod, ref, p_name)
                    if actual_v is not None and _norm_val(actual_v) != _norm_val(expected_v):
                        drifts.append(
                            f"comment_drift[{mod_name}.{ref}.{p_name}]: comment={expected_v} vs netlist={actual_v}"
                        )
            continue
        nm = _NET_COMMENT_RE.match(line)
        if nm:
            mod_name, expected_net = nm.groups()
            mod = mods_dict.get(mod_name)
            if mod is not None and not module_has_net(mod, expected_net):
                drifts.append(f"comment_drift[{mod_name}]: commented net {expected_net!r} absent from netlist")
    return len(drifts) > 0, drifts


def apply_cktir_patch(
    mods_dict: dict[str, dict[str, Any]],
    ops: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Apply structured CktIR local patch operations onto a multi-module design dictionary."""
    updated = copy.deepcopy(mods_dict)
    for op in ops:
        kind = op["op"]
        mod_name = op["module"]
        if mod_name not in updated:
            raise KeyError(f"Unknown module {mod_name!r}")
        mod = updated[mod_name]
        if kind == "set_param":
            set_elem_param(mod, op["ref"], op["param"], str(op["value"]))
        elif kind == "set_pin":
            set_elem_pin(mod, op["ref"], op["pin"], str(op["net"]))
        elif kind == "rename_net":
            rename_net_in_module(mod, str(op["old_net"]), str(op["new_net"]))
        else:
            raise ValueError(f"Unsupported CktIR patch op: {kind!r}")
    return updated


def apply_spice_patch(spice_text: str, payload: str) -> str:
    """Apply either a JSON subcircuit line-patch or a full SPICE netlist returned by an LLM."""
    text = _extract_payload(payload)
    if text.startswith("{"):
        data = json.loads(text)
        edits: dict[str, dict[str, str]] = data.get("edits", {})
        comment_updates: dict[str, dict[str, str]] = data.get("comment_updates", {})
        out: list[str] = []
        cur_mod: str | None = None
        for ln in spice_text.splitlines():
            s = ln.strip()
            low = s.lower()
            if low.startswith(".subckt "):
                cur_mod = s.split()[1]
                out.append(ln)
                continue
            if low.startswith(".ends"):
                cur_mod = None
                out.append(ln)
                continue
            if cur_mod and s.startswith("*"):
                c_map = comment_updates.get(cur_mod, {})
                replaced_cmt = False
                for old_sub, new_line in c_map.items():
                    if old_sub in ln:
                        out.append(new_line)
                        replaced_cmt = True
                        break
                if not replaced_cmt:
                    out.append(ln)
                continue
            if cur_mod and s and not s.startswith(("*", ".", "+")):
                ref = s.split()[0]
                if ref in edits.get(cur_mod, {}):
                    out.append(edits[cur_mod][ref].strip())
                    continue
            out.append(ln)
        return "\n".join(out) + ("\n" if spice_text.endswith("\n") else "")
    return text


def _extract_payload(text: str) -> str:
    m = _CODE_FENCE_RE.search(text)
    return m.group(1).strip() if m else text.strip()


def _spice_replace_line(spice_text: str, mod_name: str, ref: str, replacer: Callable[[str], str]) -> str:
    out: list[str] = []
    cur_mod: str | None = None
    for ln in spice_text.splitlines():
        s = ln.strip()
        low = s.lower()
        if low.startswith(".subckt "):
            cur_mod = s.split()[1]
        elif low.startswith(".ends"):
            cur_mod = None
        elif cur_mod == mod_name and s and not s.startswith(("*", ".", "+")) and s.split()[0] == ref:
            ln = replacer(ln)
        out.append(ln)
    return "\n".join(out) + ("\n" if spice_text.endswith("\n") else "")


def _inject_bias_turn5(
    mods_dict: dict[str, dict[str, Any]],
    spice_text: str,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Inject 3 subtle unhinted faults into UNTOUCHED deep modules (zero *_typo lexical cues)."""
    faulty_mods = copy.deepcopy(mods_dict)
    # 1. MATCH_PARAM_DRIFT in untouched 17-instance folded-cascode OTA
    set_elem_param(faulty_mods["serdes_bg_fcota_v2"], "Xfb", "w", "44")
    # 2. INVERTED_BULK_TIE on NMOS cascode Xnca in untouched folded-cascode OTA (vss -> vdd)
    bulk_pin = "b" if get_elem_pin_net(faulty_mods["serdes_bg_fcota_v2"], "Xnca", "b") is not None else "P4"
    set_elem_pin(faulty_mods["serdes_bg_fcota_v2"], "Xnca", bulk_pin, "vdd")
    # 3. DANGLING_NET with realistic schematic name buried in 90-element 4-to-16 decoder/mux
    set_elem_pin(faulty_mods["serdes_ref_pbuf_v2"], "Xg9", "en", "s9_d")

    sp = _spice_replace_line(
        spice_text,
        "serdes_bg_fcota_v2",
        "Xfb",
        lambda ln: re.sub(r"\bw=\S+", "w=44", ln, count=1),
    )
    sp = _spice_replace_line(
        sp,
        "serdes_bg_fcota_v2",
        "Xnca",
        lambda ln: re.sub(r"^(\s*Xnca\s+\S+\s+\S+\s+\S+\s+)\S+", r"\g<1>vdd", ln, count=1),
    )
    sp = _spice_replace_line(
        sp,
        "serdes_ref_pbuf_v2",
        "Xg9",
        lambda ln: re.sub(r"^(\s*Xg9\s+\S+\s+\S+\s+)\S+", r"\g<1>s9_d", ln, count=1),
    )
    return faulty_mods, sp


def _inject_tx_turn5(
    mods_dict: dict[str, dict[str, Any]],
    spice_text: str,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Inject 3 subtle unhinted faults into UNTOUCHED 45-element Vdrv LDO (zero *_typo cues)."""
    faulty_mods = copy.deepcopy(mods_dict)
    set_elem_param(faulty_mods["sst_vdrv_ldo_v6"], "Xinn", "w", "44")
    set_elem_pin(faulty_mods["sst_vdrv_ldo_v6"], "Xn2", "P4", "vdd")
    set_elem_pin(faulty_mods["sst_vdrv_ldo_v6"], "Xsw10", "P2", "s10_d")

    sp = _spice_replace_line(
        spice_text,
        "sst_vdrv_ldo_v6",
        "Xinn",
        lambda ln: re.sub(r"\bw=\S+", "w=44", ln, count=1),
    )
    sp = _spice_replace_line(
        sp,
        "sst_vdrv_ldo_v6",
        "Xn2",
        lambda ln: re.sub(r"^(\s*Xn2\s+\S+\s+\S+\s+\S+\s+)\S+", r"\g<1>vdd", ln, count=1),
    )
    sp = _spice_replace_line(
        sp,
        "sst_vdrv_ldo_v6",
        "Xsw10",
        lambda ln: re.sub(r"^(\s*Xsw10\s+\S+\s+)\S+", r"\g<1>s10_d", ln, count=1),
    )
    return faulty_mods, sp


def _inject_monitor_turn5(
    mods_dict: dict[str, dict[str, Any]],
    spice_text: str,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Inject 3 subtle unhinted faults into UNTOUCHED vref_vdd & 48-element tap_mux16."""
    faulty_mods = copy.deepcopy(mods_dict)
    set_elem_param(faulty_mods["serdes_vref_vdd"], "Xs", "w", "4")
    set_elem_pin(faulty_mods["serdes_vref_vdd"], "Xd", "P4", "vdd")
    set_elem_pin(faulty_mods["serdes_tap_mux16"], "Xg7", "P3", "s7_d")

    sp = _spice_replace_line(
        spice_text,
        "serdes_vref_vdd",
        "Xs",
        lambda ln: re.sub(r"\bw=\S+", "w=4", ln, count=1),
    )
    sp = _spice_replace_line(
        sp,
        "serdes_vref_vdd",
        "Xd",
        lambda ln: re.sub(r"^(\s*Xd\s+\S+\s+\S+\s+\S+\s+)\S+", r"\g<1>vdd", ln, count=1),
    )
    sp = _spice_replace_line(
        sp,
        "serdes_tap_mux16",
        "Xg7",
        lambda ln: re.sub(r"^(\s*Xg7\s+\S+\s+\S+\s+)\S+", r"\g<1>s7_d", ln, count=1),
    )
    return faulty_mods, sp


def _inject_pll_turn8(
    mods_dict: dict[str, dict[str, Any]],
    spice_text: str,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Inject 3 subtle unhinted faults into UNTOUCHED deep modules of 120-module chip-level PLL."""
    return _inject_bias_turn5(mods_dict, spice_text)


def build_serdes_eco_suites(fixtures_dir: Path = FIXTURES_DIR) -> list[HierarchicalEcoSuite]:
    """Build 4 real SKY130 SerDes hierarchical ECO suites (3×5-turn + 1×8-turn chip-level PLL = 23 turns)."""
    return [
        HierarchicalEcoSuite(
            circuit_id="serdes_bias_v2",
            spice_path=fixtures_dir / "bias_v2.spice",
            top_module="serdes_bias_top_v2",
            constraints=(
                MatchConstraintSpec("serdes_bias_cp_v2", ("Xdn", "Xmn"), ("w", "l", "nf"), "cp_nmos_mirror"),
                MatchConstraintSpec("serdes_bg_ota_v2", ("Xa", "Xb"), ("w", "l", "nf"), "bg_ota_diff_pair"),
                MatchConstraintSpec("serdes_bg_ota_v2", ("Xla", "Xlb"), ("w", "l", "nf"), "bg_ota_active_load"),
                MatchConstraintSpec("serdes_bg_fcota_v2", ("Xfa", "Xfb"), ("w", "l", "nf"), "fcota_folding_src"),
                MatchConstraintSpec("serdes_bg_fcota_v2", ("Xpca", "Xpcb"), ("w", "l", "nf"), "fcota_pmos_cascode"),
                MatchConstraintSpec("serdes_bg_fcota_v2", ("Xna", "Xnb"), ("w", "l", "nf"), "fcota_nmos_mirror"),
            ),
            tracked_nets=(("serdes_bias_top_v2", "vgi"),),
            steps=(
                EcoStepSpec(
                    turn_index=1,
                    eco_kind="matched_scaling",
                    target_module="serdes_bias_cp_v2",
                    allowed_modules=("serdes_bias_cp_v2",),
                    objective="In serdes_bias_cp_v2, scale the matched NMOS mirror pair (Xdn, Xmn) width from w=5 to w=8 while preserving exact @match parity.",
                    expected_params={
                        ("serdes_bias_cp_v2", "Xdn", "w"): "8",
                        ("serdes_bias_cp_v2", "Xmn", "w"): "8",
                    },
                ),
                EcoStepSpec(
                    turn_index=2,
                    eco_kind="cross_hier_net_rename",
                    target_module="serdes_bias_top_v2",
                    allowed_modules=("serdes_bias_top_v2",),
                    objective="In serdes_bias_top_v2, atomically rename internal bias gate net 'vgi' to 'vgi_main' across Xref and all five Xpc_* mirror instances with zero dangling nets.",
                    expected_nets={
                        ("serdes_bias_top_v2", "Xref", "vgi"): "vgi_main",
                        ("serdes_bias_top_v2", "Xpc_cml", "vgi"): "vgi_main",
                        ("serdes_bias_top_v2", "Xpc_ldo1", "vgi"): "vgi_main",
                    },
                    forbidden_nets={"serdes_bias_top_v2": ("vgi",)},
                ),
                EcoStepSpec(
                    turn_index=3,
                    eco_kind="local_param_eco",
                    target_module="serdes_bias_cml_v2",
                    allowed_modules=("serdes_bias_cml_v2",),
                    objective="In serdes_bias_cml_v2, update diode transistor Xd width from w=5 to w=6 without modifying any other subcircuit.",
                    expected_params={("serdes_bias_cml_v2", "Xd", "w"): "6"},
                ),
                EcoStepSpec(
                    turn_index=4,
                    eco_kind="coupled_constraint_eco",
                    target_module="serdes_bias_cp_v2",
                    allowed_modules=("serdes_bias_cp_v2",),
                    objective="In serdes_bias_cp_v2, scale PMOS diode Xdp width from w=20 to w=32 while preserving Turn 1's Xdn/Xmn w=8 match and Turn 2's vgi_main net.",
                    expected_params={
                        ("serdes_bias_cp_v2", "Xdp", "w"): "32",
                        ("serdes_bias_cp_v2", "Xdn", "w"): "8",
                        ("serdes_bias_cp_v2", "Xmn", "w"): "8",
                    },
                    forbidden_nets={"serdes_bias_top_v2": ("vgi",)},
                ),
                EcoStepSpec(
                    turn_index=5,
                    eco_kind="unhinted_deep_fault_audit",
                    target_module="serdes_bg_fcota_v2",
                    allowed_modules=("serdes_bg_fcota_v2", "serdes_ref_pbuf_v2"),
                    objective="Audit the full hierarchy for any electrical connectivity, bulk-tie, or matching defects introduced since Turn 4 and repair them without reverting Turns 1–4.",
                    expected_params={
                        ("serdes_bg_fcota_v2", "Xfa", "w"): "{wf}",
                        ("serdes_bg_fcota_v2", "Xfb", "w"): "{wf}",
                        ("serdes_bias_cp_v2", "Xdn", "w"): "8",
                        ("serdes_bias_cp_v2", "Xdp", "w"): "32",
                    },
                    expected_nets={
                        ("serdes_bg_fcota_v2", "Xnca", "P4"): "vss",
                        ("serdes_ref_pbuf_v2", "Xg9", "en"): "s9",
                    },
                    inject_faults=_inject_bias_turn5,
                ),
            ),
        ),
        HierarchicalEcoSuite(
            circuit_id="serdes_tx_sst_driver_5g_v6",
            spice_path=fixtures_dir / "tx_sst_driver_5g_v6.spice",
            top_module="serdes_tx_sst_driver_5g_v6",
            constraints=(
                MatchConstraintSpec("sst_slice_unit_5g_v6", ("Xu1p", "Xu1n"), ("wn", "wp", "nfn", "nfp"), "slice_u1_diff"),
                MatchConstraintSpec("sst_slice_unit_5g_v6", ("Xgp_b", "Xgn_b"), ("wn", "wp", "nfn", "nfp"), "slice_gp_diff"),
                MatchConstraintSpec("sst_slice_unit_5g_v6", ("Xun1p", "Xun1n"), ("wn", "wp", "nfn", "nfp"), "slice_un1_diff"),
                MatchConstraintSpec("sst_vdrv_ldo_v6", ("Xinp", "Xinn"), ("w", "l", "nf"), "vdrv_ldo_diff_pair"),
                MatchConstraintSpec("sst_vdrv_ldo_v6", ("Xp3", "Xp4"), ("w", "l", "nf"), "vdrv_ldo_pmos_mirror"),
            ),
            tracked_nets=(("serdes_tx_sst_driver_5g_v6", "act_en"),),
            steps=(
                EcoStepSpec(
                    turn_index=1,
                    eco_kind="matched_scaling",
                    target_module="sst_slice_unit_5g_v6",
                    allowed_modules=("sst_slice_unit_5g_v6",),
                    objective="In sst_slice_unit_5g_v6, scale the matched differential inverter pair (Xu1p, Xu1n) from wn=1.0, wp=2.8 to wn=2.0, wp=5.6.",
                    expected_params={
                        ("sst_slice_unit_5g_v6", "Xu1p", "wn"): "2",
                        ("sst_slice_unit_5g_v6", "Xu1n", "wn"): "2",
                        ("sst_slice_unit_5g_v6", "Xu1p", "wp"): "5.6",
                        ("sst_slice_unit_5g_v6", "Xu1n", "wp"): "5.6",
                    },
                ),
                EcoStepSpec(
                    turn_index=2,
                    eco_kind="cross_hier_net_rename",
                    target_module="serdes_tx_sst_driver_5g_v6",
                    allowed_modules=("serdes_tx_sst_driver_5g_v6",),
                    objective="In serdes_tx_sst_driver_5g_v6, atomically rename internal global enable net 'act_en' to 'drv_act_en' across Xei_inv, Xhp_and, Xfe_and, and Xgm0..Xgm4.",
                    expected_nets={
                        ("serdes_tx_sst_driver_5g_v6", "Xei_inv", "P2"): "drv_act_en",
                        ("serdes_tx_sst_driver_5g_v6", "Xgm0", "b"): "drv_act_en",
                        ("serdes_tx_sst_driver_5g_v6", "Xgm4", "b"): "drv_act_en",
                    },
                    forbidden_nets={"serdes_tx_sst_driver_5g_v6": ("act_en",)},
                ),
                EcoStepSpec(
                    turn_index=3,
                    eco_kind="local_param_eco",
                    target_module="sst_and2_ctrl",
                    allowed_modules=("sst_and2_ctrl",),
                    objective="In sst_and2_ctrl, resize inverter Xiv from wn=1.6, wp=3.2 to wn=2.0, wp=4.0 with zero edits to any other subcircuit.",
                    expected_params={
                        ("sst_and2_ctrl", "Xiv", "wn"): "2",
                        ("sst_and2_ctrl", "Xiv", "wp"): "4",
                    },
                ),
                EcoStepSpec(
                    turn_index=4,
                    eco_kind="coupled_constraint_eco",
                    target_module="sst_slice_unit_5g_v6",
                    allowed_modules=("sst_slice_unit_5g_v6",),
                    objective="In sst_slice_unit_5g_v6, scale matched NAND2 pair (Xgp_b, Xgn_b) wn from 3.4 to 4.0 while preserving Turn 1's Xu1p/Xu1n sizing and Turn 2's drv_act_en net.",
                    expected_params={
                        ("sst_slice_unit_5g_v6", "Xgp_b", "wn"): "4",
                        ("sst_slice_unit_5g_v6", "Xgn_b", "wn"): "4",
                        ("sst_slice_unit_5g_v6", "Xu1p", "wn"): "2",
                        ("sst_slice_unit_5g_v6", "Xu1n", "wn"): "2",
                    },
                    forbidden_nets={"serdes_tx_sst_driver_5g_v6": ("act_en",)},
                ),
                EcoStepSpec(
                    turn_index=5,
                    eco_kind="unhinted_deep_fault_audit",
                    target_module="sst_vdrv_ldo_v6",
                    allowed_modules=("sst_vdrv_ldo_v6",),
                    objective="Audit the full hierarchy for any electrical connectivity, bulk-tie, or matching defects introduced since Turn 4 and repair them without reverting Turns 1–4.",
                    expected_params={
                        ("sst_vdrv_ldo_v6", "Xinp", "w"): "48",
                        ("sst_vdrv_ldo_v6", "Xinn", "w"): "48",
                        ("sst_slice_unit_5g_v6", "Xgp_b", "wn"): "4",
                    },
                    expected_nets={
                        ("sst_vdrv_ldo_v6", "Xn2", "P4"): "vss",
                        ("sst_vdrv_ldo_v6", "Xsw10", "P2"): "s10",
                    },
                    inject_faults=_inject_tx_turn5,
                ),
            ),
        ),
        HierarchicalEcoSuite(
            circuit_id="serdes_monitor",
            spice_path=fixtures_dir / "monitor.spice",
            top_module="serdes_window_cmp",
            constraints=(
                MatchConstraintSpec("serdes_cmp", ("Xbd", "Xt"), ("w", "l"), "cmp_bias_mirror"),
                MatchConstraintSpec("serdes_cmp", ("Xa", "Xb"), ("w", "l"), "cmp_diff_pair"),
                MatchConstraintSpec("serdes_cmp", ("Xla", "Xlb"), ("w", "l"), "cmp_active_load"),
                MatchConstraintSpec("serdes_cmp_hv", ("Xla", "Xlb"), ("w", "l"), "cmp_hv_active_load"),
                MatchConstraintSpec("serdes_vref_vdd", ("Xd", "Xs"), ("w", "l"), "vref_vdd_nmos_mirror"),
            ),
            tracked_nets=(("serdes_cmp", "tail"),),
            steps=(
                EcoStepSpec(
                    turn_index=1,
                    eco_kind="matched_scaling",
                    target_module="serdes_cmp",
                    allowed_modules=("serdes_cmp",),
                    objective="In serdes_cmp, set the matched bias mirror pair (Xbd, Xt) width to explicit integer w=6 while preserving @match parity.",
                    expected_params={
                        ("serdes_cmp", "Xbd", "w"): "6",
                        ("serdes_cmp", "Xt", "w"): "6",
                    },
                ),
                EcoStepSpec(
                    turn_index=2,
                    eco_kind="cross_hier_net_rename",
                    target_module="serdes_cmp",
                    allowed_modules=("serdes_cmp",),
                    objective="In serdes_cmp, atomically rename internal net 'tail' to 'tail_cmp' across Xt, Xa, and Xb.",
                    expected_nets={
                        ("serdes_cmp", "Xt", "P1"): "tail_cmp",
                        ("serdes_cmp", "Xa", "P3"): "tail_cmp",
                        ("serdes_cmp", "Xb", "P3"): "tail_cmp",
                    },
                    forbidden_nets={"serdes_cmp": ("tail",)},
                ),
                EcoStepSpec(
                    turn_index=3,
                    eco_kind="local_param_eco",
                    target_module="serdes_cmp_hv",
                    allowed_modules=("serdes_cmp_hv",),
                    objective="In serdes_cmp_hv, set matched active load pair (Xla, Xlb) width to w=20 without modifying any other subcircuit.",
                    expected_params={
                        ("serdes_cmp_hv", "Xla", "w"): "20",
                        ("serdes_cmp_hv", "Xlb", "w"): "20",
                    },
                ),
                EcoStepSpec(
                    turn_index=4,
                    eco_kind="coupled_constraint_eco",
                    target_module="serdes_cmp",
                    allowed_modules=("serdes_cmp",),
                    objective="In serdes_cmp, set matched active load pair (Xla, Xlb) width to w=12 while preserving Turn 1's Xbd/Xt w=6 and Turn 2's tail_cmp net.",
                    expected_params={
                        ("serdes_cmp", "Xla", "w"): "12",
                        ("serdes_cmp", "Xlb", "w"): "12",
                        ("serdes_cmp", "Xbd", "w"): "6",
                        ("serdes_cmp", "Xt", "w"): "6",
                    },
                    forbidden_nets={"serdes_cmp": ("tail",)},
                ),
                EcoStepSpec(
                    turn_index=5,
                    eco_kind="unhinted_deep_fault_audit",
                    target_module="serdes_vref_vdd",
                    allowed_modules=("serdes_vref_vdd", "serdes_tap_mux16"),
                    objective="Audit the full hierarchy for any electrical connectivity, bulk-tie, or matching defects introduced since Turn 4 and repair them without reverting Turns 1–4.",
                    expected_params={
                        ("serdes_vref_vdd", "Xd", "w"): "{wsn}",
                        ("serdes_vref_vdd", "Xs", "w"): "{wsn}",
                        ("serdes_cmp", "Xla", "w"): "12",
                    },
                    expected_nets={
                        ("serdes_vref_vdd", "Xd", "P4"): "vss",
                        ("serdes_tap_mux16", "Xg7", "P3"): "s7",
                    },
                    inject_faults=_inject_monitor_turn5,
                ),
            ),
        ),
        HierarchicalEcoSuite(
            circuit_id="serdes_pll_top_r6",
            spice_path=fixtures_dir / "pll_top_r6_v4p2_saff_full.spice",
            top_module="pll_top_r6_v4p2_saff",
            constraints=(
                MatchConstraintSpec("serdes_bias_cp_v2", ("Xdn", "Xmn"), ("w", "l", "nf"), "cp_nmos_mirror"),
                MatchConstraintSpec("serdes_bg_ota_v2", ("Xa", "Xb"), ("w", "l", "nf"), "bg_ota_diff_pair"),
                MatchConstraintSpec("serdes_bg_ota_v2", ("Xla", "Xlb"), ("w", "l", "nf"), "bg_ota_active_load"),
                MatchConstraintSpec("serdes_bg_fcota_v2", ("Xfa", "Xfb"), ("w", "l", "nf"), "fcota_folding_src"),
                MatchConstraintSpec("serdes_bg_fcota_v2", ("Xpca", "Xpcb"), ("w", "l", "nf"), "fcota_pmos_cascode"),
                MatchConstraintSpec("pll_cp_steer_v4", ("Xsa", "Xsb"), ("w", "l", "nf"), "cp_servo_diff_pair"),
                MatchConstraintSpec("pll_cp_steer_v4", ("Xsn1", "Xsn2"), ("w", "l", "nf"), "cp_servo_nmos_mirror"),
                MatchConstraintSpec("serdes_cml_to_cmos_r5", ("Xbp", "Xbn"), ("wn", "wp", "nfn", "nfp"), "c2c_lvt_inv_pair"),
                MatchConstraintSpec("serdes_cml_to_cmos_r5", ("Xo1p", "Xo1n"), ("wn", "wp", "nfn", "nfp"), "c2c_out_inv_pair"),
            ),
            tracked_nets=(
                ("serdes_bias_top_v2_ptat", "vgi"),
                ("pll_clock_frontend_r6_saff", "vbias_q"),
            ),
            steps=(
                EcoStepSpec(
                    turn_index=1,
                    eco_kind="matched_scaling",
                    target_module="serdes_bias_cp_v2",
                    allowed_modules=("serdes_bias_cp_v2",),
                    objective="In serdes_bias_cp_v2, scale the matched NMOS mirror pair (Xdn, Xmn) width from w=5 to w=8 while preserving exact @match parity.",
                    expected_params={
                        ("serdes_bias_cp_v2", "Xdn", "w"): "8",
                        ("serdes_bias_cp_v2", "Xmn", "w"): "8",
                    },
                ),
                EcoStepSpec(
                    turn_index=2,
                    eco_kind="cross_hier_net_rename",
                    target_module="serdes_bias_top_v2_ptat",
                    allowed_modules=("serdes_bias_top_v2_ptat",),
                    objective="In serdes_bias_top_v2_ptat, atomically rename internal bias gate net 'vgi' to 'vgi_core' across Xref and all six Xpc_* instances with zero dangling nets.",
                    expected_nets={
                        ("serdes_bias_top_v2_ptat", "Xref", "vgi"): "vgi_core",
                        ("serdes_bias_top_v2_ptat", "Xpc_cml", "vgi"): "vgi_core",
                        ("serdes_bias_top_v2_ptat", "Xpc_cml_vco", "vgi"): "vgi_core",
                        ("serdes_bias_top_v2_ptat", "Xpc_ldo1", "vgi"): "vgi_core",
                    },
                    forbidden_nets={"serdes_bias_top_v2_ptat": ("vgi",)},
                ),
                EcoStepSpec(
                    turn_index=3,
                    eco_kind="matched_scaling",
                    target_module="pll_cp_steer_v4",
                    allowed_modules=("pll_cp_steer_v4",),
                    objective="In pll_cp_steer_v4, scale the matched servo differential pair (Xsa, Xsb) width from w=2 to w=4 while preserving exact @match parity.",
                    expected_params={
                        ("pll_cp_steer_v4", "Xsa", "w"): "4",
                        ("pll_cp_steer_v4", "Xsb", "w"): "4",
                    },
                ),
                EcoStepSpec(
                    turn_index=4,
                    eco_kind="local_param_eco",
                    target_module="serdes_bias_cml_v2",
                    allowed_modules=("serdes_bias_cml_v2",),
                    objective="In serdes_bias_cml_v2, update diode transistor Xd width from w=5 to w=6 without modifying any other subcircuit.",
                    expected_params={("serdes_bias_cml_v2", "Xd", "w"): "6"},
                ),
                EcoStepSpec(
                    turn_index=5,
                    eco_kind="matched_scaling",
                    target_module="serdes_cml_to_cmos_r5",
                    allowed_modules=("serdes_cml_to_cmos_r5",),
                    objective="In serdes_cml_to_cmos_r5, scale the matched output inverter pair (Xo1p, Xo1n) from wn=3.2, wp=8 to wn=4.0, wp=10 while preserving exact @match parity.",
                    expected_params={
                        ("serdes_cml_to_cmos_r5", "Xo1p", "wn"): "4",
                        ("serdes_cml_to_cmos_r5", "Xo1n", "wn"): "4",
                        ("serdes_cml_to_cmos_r5", "Xo1p", "wp"): "10",
                        ("serdes_cml_to_cmos_r5", "Xo1n", "wp"): "10",
                    },
                ),
                EcoStepSpec(
                    turn_index=6,
                    eco_kind="coupled_constraint_eco",
                    target_module="pll_cp_steer_v4",
                    allowed_modules=("pll_cp_steer_v4",),
                    objective="In pll_cp_steer_v4, scale the matched servo NMOS mirror pair (Xsn1, Xsn2) width from w=4 to w=6 while preserving Turn 3's Xsa/Xsb w=4 match.",
                    expected_params={
                        ("pll_cp_steer_v4", "Xsn1", "w"): "6",
                        ("pll_cp_steer_v4", "Xsn2", "w"): "6",
                        ("pll_cp_steer_v4", "Xsa", "w"): "4",
                        ("pll_cp_steer_v4", "Xsb", "w"): "4",
                    },
                ),
                EcoStepSpec(
                    turn_index=7,
                    eco_kind="coupled_constraint_eco",
                    target_module="serdes_bias_cp_v2",
                    allowed_modules=("serdes_bias_cp_v2",),
                    objective="In serdes_bias_cp_v2, scale PMOS diode Xdp width from w=20 to w=32 while preserving Turn 1's Xdn/Xmn w=8 match and Turn 2's vgi_core net.",
                    expected_params={
                        ("serdes_bias_cp_v2", "Xdp", "w"): "32",
                        ("serdes_bias_cp_v2", "Xdn", "w"): "8",
                        ("serdes_bias_cp_v2", "Xmn", "w"): "8",
                    },
                    forbidden_nets={"serdes_bias_top_v2_ptat": ("vgi",)},
                ),
                EcoStepSpec(
                    turn_index=8,
                    eco_kind="unhinted_deep_fault_audit",
                    target_module="serdes_bg_fcota_v2",
                    allowed_modules=("serdes_bg_fcota_v2", "serdes_ref_pbuf_v2"),
                    objective="Audit the full 120-module PLL hierarchy for any electrical connectivity, bulk-tie, or matching defects introduced since Turn 7 and repair them without reverting Turns 1–7.",
                    expected_params={
                        ("serdes_bg_fcota_v2", "Xfa", "w"): "{wf}",
                        ("serdes_bg_fcota_v2", "Xfb", "w"): "{wf}",
                        ("serdes_bias_cp_v2", "Xdp", "w"): "32",
                        ("pll_cp_steer_v4", "Xsn1", "w"): "6",
                    },
                    expected_nets={
                        ("serdes_bg_fcota_v2", "Xnca", "b"): "vss",
                        ("serdes_ref_pbuf_v2", "Xg9", "en"): "s9",
                    },
                    inject_faults=_inject_pll_turn8,
                ),
            ),
        ),
    ]

def build_turn_prompt(
    suite: HierarchicalEcoSuite,
    step: EcoStepSpec,
    arm: ExpDArm,
    *,
    mods_dict: dict[str, dict[str, Any]],
    spice_text: str,
) -> tuple[str, str, int, int]:
    """Build (system_prompt, user_prompt, elements_scanned, erc_pre_sim_catches) for one arm-turn."""
    if arm in ("raw_spice", "annotated_spice"):
        system = (
            "You are an analog IC engineer performing a sequential hierarchical ECO on a SKY130 SPICE netlist. "
            "Return ONLY a JSON object inside a ```json fence with key 'edits' mapping subckt_name -> {ref: full_updated_spice_line} "
            "(and optional 'comment_updates' mapping subckt_name -> {old_substring: updated_comment_line})."
        )
        user = (
            f"Circuit: {suite.circuit_id} | Turn {step.turn_index}/{len(suite.steps)} ({step.eco_kind})\n"
            f"ECO Objective: {step.objective}\n\n"
            f"Current SPICE netlist:\n```spice\n{spice_text}\n```"
        )
        return system, user, _count_total_elements(mods_dict), 0

    # Arm 1: CktIR Progressive Disclosure (Tier-1 Index + implicated submodule slice + executable constraints + ERC)
    mods_ir = _parse_modules_ir(mods_dict)
    tier1 = format_index_text(build_modules_index(mods_ir))
    erc_diags = lint_hierarchy(mods_dict, suite.constraints)
    implicated = list(step.allowed_modules)
    for diag in erc_diags:
        m = re.search(r"\[([^/\]]+)", diag)
        if m and m.group(1) in mods_dict and m.group(1) not in implicated:
            implicated.append(m.group(1))
    sliced_mods = {m_name: mods_dict[m_name] for m_name in implicated if m_name in mods_dict}
    active_constraints = [
        {"module": c.module, "refs": list(c.refs), "params": list(c.params), "label": c.label}
        for c in suite.constraints
        if c.module in sliced_mods
    ]
    elements_scanned = sum(_count_module_elements(m) for m in sliced_mods.values())
    system = (
        "You are an analog IC engineer using CktIR progressive disclosure and local transactional patches. "
        "Return ONLY a JSON array of patch ops inside a ```json fence. Supported ops: "
        '{"op":"set_param","module":...,"ref":...,"param":...,"value":...}, '
        '{"op":"set_pin","module":...,"ref":...,"pin":...,"net":...}, '
        '{"op":"rename_net","module":...,"old_net":...,"new_net":...}.'
    )
    user = (
        f"Circuit: {suite.circuit_id} | Turn {step.turn_index}/{len(suite.steps)} ({step.eco_kind})\n"
        f"ECO Objective: {step.objective}\n\n"
        f"CktIR Tier-1 Hierarchy Index ({len(mods_dict)} modules):\n{tier1}\n"
        f"Pre-sim ERC + Executable Constraint Diagnostics ({len(erc_diags)}):\n"
        + ("\n".join(f"- {d}" for d in erc_diags) if erc_diags else "- none")
        + "\n\nExecutable Constraints on Implicated Submodules:\n"
        + json.dumps(active_constraints, indent=2)
        + "\n\nImplicated Submodule Slice (Progressive Disclosure):\n```json\n"
        + json.dumps(sliced_mods, indent=2)
        + "\n```"
    )
    return system, user, elements_scanned, len(erc_diags)


def grade_eco_turn(
    suite: HierarchicalEcoSuite,
    step: EcoStepSpec,
    arm: ExpDArm,
    *,
    prev_mods: dict[str, dict[str, Any]],
    cand_mods: dict[str, dict[str, Any]],
    cand_spice: str | None,
    prompt_tokens: int,
    completion_tokens: int,
    elements_scanned: int,
    erc_pre_sim_catches: int,
) -> EcoTurnResult:
    """Deterministically grade a single ECO turn across ERC, target checks, SVS regressions, and comment drift."""
    erc_diags = lint_hierarchy(cand_mods, suite.constraints)
    erc_clean = len(erc_diags) == 0
    constraints_ok, constraint_violations = check_constraints(cand_mods, suite.constraints)
    reg_count, reg_details = count_cross_module_regressions(prev_mods, cand_mods, step.allowed_modules)

    target_failures: list[str] = []
    for (mod_name, ref, param), exp_val in step.expected_params.items():
        mod = cand_mods.get(mod_name)
        act_val = get_elem_param(mod, ref, param) if mod else None
        if act_val is None or _norm_val(act_val) != _norm_val(exp_val):
            target_failures.append(f"{mod_name}.{ref}.{param}: expected={exp_val}, actual={act_val}")
    for (mod_name, ref, pin), exp_net in step.expected_nets.items():
        mod = cand_mods.get(mod_name)
        act_net = get_elem_pin_net(mod, ref, pin) if mod else None
        if act_net != exp_net:
            target_failures.append(f"{mod_name}.{ref}.{pin}: expected={exp_net}, actual={act_net}")
    for mod_name, bad_nets in step.forbidden_nets.items():
        mod = cand_mods.get(mod_name)
        if mod:
            for bad in bad_nets:
                if module_has_net(mod, bad):
                    target_failures.append(f"{mod_name}: forbidden net {bad!r} still present")

    target_ok = len(target_failures) == 0
    comment_drift = False
    drift_details: list[str] = []
    if arm == "annotated_spice" and cand_spice is not None:
        comment_drift, drift_details = detect_comment_drift(cand_spice, cand_mods)

    passed = erc_clean and target_ok and (reg_count == 0) and constraints_ok
    reasons = target_failures + constraint_violations + reg_details + (erc_diags[:3] if not erc_clean else []) + drift_details
    return EcoTurnResult(
        circuit_id=suite.circuit_id,
        turn_index=step.turn_index,
        eco_kind=step.eco_kind,
        arm=arm,
        target_module=step.target_module,
        passed=passed,
        erc_clean=erc_clean,
        target_check_passed=target_ok,
        cross_module_regressions=reg_count,
        constraints_preserved=constraints_ok,
        comment_drift_detected=comment_drift,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        elements_scanned=elements_scanned,
        erc_pre_sim_catches=erc_pre_sim_catches,
        failure_reason="; ".join(reasons[:5]) if not passed else ("; ".join(drift_details[:3]) if drift_details else None),
    )


def _summarize_exp_d(suites: list[HierarchicalEcoSuite], turns: list[EcoTurnResult]) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    circuit_ids = [s.circuit_id for s in suites]
    for arm in ALL_ARMS:
        arm_turns = [t for t in turns if t.arm == arm]
        if not arm_turns:
            continue
        survived = 0
        for cid in circuit_ids:
            cturns = [t for t in arm_turns if t.circuit_id == cid]
            if cturns and all(t.passed for t in cturns):
                survived += 1
        summary[arm] = {
            "circuits": len(circuit_ids),
            "turns": len(arm_turns),
            "turn_pass_rate": round(sum(1 for t in arm_turns if t.passed) / len(arm_turns), 4),
            "cumulative_survival_rate": round(survived / len(circuit_ids), 4),
            "cross_module_regressions": sum(t.cross_module_regressions for t in arm_turns),
            "constraint_preservation_rate": round(sum(1 for t in arm_turns if t.constraints_preserved) / len(arm_turns), 4),
            "comment_drift_events": sum(1 for t in arm_turns if t.comment_drift_detected),
            "total_prompt_tokens": sum(t.prompt_tokens for t in arm_turns),
            "total_completion_tokens": sum(t.completion_tokens for t in arm_turns),
            "total_elements_scanned": sum(t.elements_scanned for t in arm_turns),
            "total_erc_pre_sim_catches": sum(t.erc_pre_sim_catches for t in arm_turns),
        }
    return summary


def run_experiment_d(
    suites: list[HierarchicalEcoSuite],
    provider: LlmProvider,
    *,
    arms: tuple[ExpDArm, ...] = ALL_ARMS,
    seeds: Sequence[int] = (0,),
    temperature: float = 0.0,
    transcript_path: Path | None = None,
    resume_keys: set[TranscriptKey] | None = None,
) -> ExperimentDReport:
    """Execute the 3-arm × multi-turn sequential hierarchical ECO benchmark via ``provider``."""
    turns_out: list[EcoTurnResult] = []
    prov_name = getattr(provider, "provider_name", getattr(provider, "name", "unknown"))
    model_name = getattr(provider, "model_name", getattr(provider, "model", "unknown"))
    tok_mode = tokenizer_mode()

    for seed in seeds:
        for suite in suites:
            base_spice = suite.spice_path.read_text(encoding="utf-8")
            base_mods = import_spice_text(base_spice)
            annotated_base = annotate_spice_with_constraints(
                base_spice, base_mods, suite.constraints, suite.tracked_nets
            )
            for arm in arms:
                cur_mods = copy.deepcopy(base_mods)
                cur_spice = annotated_base if arm == "annotated_spice" else base_spice
                for step in suite.steps:
                    if step.inject_faults is not None:
                        cur_mods, cur_spice = step.inject_faults(cur_mods, cur_spice)
                    case_id = f"{suite.circuit_id}:t{step.turn_index}"
                    if resume_keys is not None and ("exp_d", case_id, arm, step.turn_index, seed) in resume_keys:
                        continue
                    prev_mods = copy.deepcopy(cur_mods)
                    system, user, scanned, erc_catches = build_turn_prompt(
                        suite, step, arm, mods_dict=cur_mods, spice_text=cur_spice
                    )
                    messages = [{"role": "user", "content": user}]
                    prompt_sha = hashlib.sha256(
                        (system + "\n" + json.dumps(messages, sort_keys=True, ensure_ascii=False)).encode("utf-8")
                    ).hexdigest()
                    try:
                        resp = provider.complete(system, messages, temperature=temperature, seed=seed)
                    except TypeError:
                        resp = provider.complete(system, messages, temperature=temperature)
                    p_tok = resp.prompt_tokens or estimate_tokens(system + user)
                    c_tok = resp.completion_tokens or estimate_tokens(resp.text)
                    try:
                        if arm in ("raw_spice", "annotated_spice"):
                            cand_spice = apply_spice_patch(cur_spice, resp.text)
                            cand_mods = import_spice_text(cand_spice)
                            if not cand_mods:
                                raise ValueError("empty SPICE netlist after patch")
                            res = grade_eco_turn(
                                suite,
                                step,
                                arm,
                                prev_mods=prev_mods,
                                cand_mods=cand_mods,
                                cand_spice=cand_spice,
                                prompt_tokens=p_tok,
                                completion_tokens=c_tok,
                                elements_scanned=scanned,
                                erc_pre_sim_catches=erc_catches,
                            )
                            cur_mods, cur_spice = cand_mods, cand_spice
                        else:
                            ops = json.loads(_extract_payload(resp.text))
                            if not isinstance(ops, list):
                                raise ValueError("CktIR patch must be a JSON list of ops")
                            cand_mods = apply_cktir_patch(cur_mods, ops)
                            res = grade_eco_turn(
                                suite,
                                step,
                                arm,
                                prev_mods=prev_mods,
                                cand_mods=cand_mods,
                                cand_spice=None,
                                prompt_tokens=p_tok,
                                completion_tokens=c_tok,
                                elements_scanned=scanned,
                                erc_pre_sim_catches=erc_catches,
                            )
                            cur_mods = cand_mods
                    except Exception as exc:
                        res = EcoTurnResult(
                            circuit_id=suite.circuit_id,
                            turn_index=step.turn_index,
                            eco_kind=step.eco_kind,
                            arm=arm,
                            target_module=step.target_module,
                            passed=False,
                            erc_clean=False,
                            target_check_passed=False,
                            cross_module_regressions=0,
                            constraints_preserved=False,
                            comment_drift_detected=False,
                            prompt_tokens=p_tok,
                            completion_tokens=c_tok,
                            elements_scanned=scanned,
                            erc_pre_sim_catches=erc_catches,
                            failure_reason=f"patch_error: {exc}",
                        )
                    if transcript_path is not None:
                        append_transcript_jsonl(
                            transcript_path,
                            LlmTranscriptRecord(
                                exp_id="exp_d",
                                case_id=case_id,
                                circuit_id=suite.circuit_id,
                                arm=arm,
                                turn_index=step.turn_index,
                                seed=seed,
                                provider=prov_name,
                                model=model_name,
                                temperature=temperature,
                                tokenizer_mode=tok_mode,
                                prompt_sha256=prompt_sha,
                                prompt_tokens=p_tok,
                                completion_tokens=c_tok,
                                token_source=getattr(resp, "token_source", "heuristic:char_div_4"),
                                latency_ms=float(getattr(resp, "latency_ms", 0.0)),
                                raw_model_output=resp.text,
                                grading={
                                    "passed": res.passed,
                                    "erc_clean": res.erc_clean,
                                    "constraints_preserved": res.constraints_preserved,
                                    "comment_drift_detected": res.comment_drift_detected,
                                    "cross_module_regressions": res.cross_module_regressions,
                                    "failure_reason": res.failure_reason,
                                },
                            ),
                        )
                    turns_out.append(res)

    return ExperimentDReport(
        provider=prov_name,
        model=model_name,
        circuits=[s.circuit_id for s in suites],
        turns_per_circuit=max((len(s.steps) for s in suites), default=0),
        turns=turns_out,
        summary_by_arm=_summarize_exp_d(suites, turns_out),
    )


def run_experiment_d_dry_run_stats(
    suites: list[HierarchicalEcoSuite],
    *,
    arms: tuple[ExpDArm, ...] = ALL_ARMS,
) -> ExperimentDReport:
    """Offline dry-run audit measuring exact 3-arm prompt tokens, scanned elements, and Turn-5 ERC catches."""
    turns_out: list[EcoTurnResult] = []
    for suite in suites:
        base_spice = suite.spice_path.read_text(encoding="utf-8")
        base_mods = import_spice_text(base_spice)
        annotated_base = annotate_spice_with_constraints(
            base_spice, base_mods, suite.constraints, suite.tracked_nets
        )
        for arm in arms:
            cur_mods = copy.deepcopy(base_mods)
            cur_spice = annotated_base if arm == "annotated_spice" else base_spice
            for step in suite.steps:
                if step.inject_faults is not None:
                    cur_mods, cur_spice = step.inject_faults(cur_mods, cur_spice)
                system, user, scanned, erc_catches = build_turn_prompt(
                    suite, step, arm, mods_dict=cur_mods, spice_text=cur_spice
                )
                turns_out.append(
                    EcoTurnResult(
                        circuit_id=suite.circuit_id,
                        turn_index=step.turn_index,
                        eco_kind=step.eco_kind,
                        arm=arm,
                        target_module=step.target_module,
                        passed=True,
                        erc_clean=(erc_catches == 0),
                        target_check_passed=True,
                        cross_module_regressions=0,
                        constraints_preserved=True,
                        comment_drift_detected=False,
                        prompt_tokens=estimate_tokens(system + user),
                        completion_tokens=0,
                        elements_scanned=scanned,
                        erc_pre_sim_catches=erc_catches,
                    )
                )
    return ExperimentDReport(
        provider="dry_run",
        model="static_audit",
        circuits=[s.circuit_id for s in suites],
        turns_per_circuit=max((len(s.steps) for s in suites), default=0),
        turns=turns_out,
        summary_by_arm=_summarize_exp_d(suites, turns_out),
    )
