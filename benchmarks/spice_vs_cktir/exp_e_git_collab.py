"""Experiment E: Real-Git Collaborative Management Benchmark (Xschem .sch / Raw SPICE vs. CktIR).

Evaluates three version-control dimensions in real temporary ``git`` repositories:
  E1. Parallel-branch 3-way ``git merge`` conflict rate & post-merge semantic integrity
      across three tiers:
      - ``same_module_disjoint`` (non-adjacent devices in the same cell)
      - ``same_module_adjacent`` (immediately adjacent devices — honest stress case)
      - ``multi_module_disjoint`` (disjoint modules across 4 real SKY130 SerDes hierarchies)
  E2. Cosmetic schematic churn hiding 1 real electrical bug in ``git diff`` PR review
      (24 bug-hidden PRs + 24 pure-cosmetic negative-control PRs = 48 real PR diffs).
  E3. Module-level Merkle incremental cache reuse across 6-commit histories on all 4
      real ``serdes_sky130`` hierarchies (153 modules, 24 real commits).
"""

from __future__ import annotations

import copy
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from cktir.fmt import format_ckt_dict
from cktir.import_spice import import_spice_text
from cktir.index import build_modules_index, diff_designs
from cktir.model import Design
from cktir.parser import parse_design_dict
from cktir.svs import check_svs

from .corpus import load_benchmark_corpus
from .schema import (
    CorpusCircuit,
    ExpEMergeTier,
    ExperimentEReport,
    GitMergeCaseResult,
    MerkleCommitReuseResult,
    PrHiddenBugCaseResult,
)

_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "serdes_sky130"

_SERDES_FIXTURES: tuple[tuple[str, str], ...] = (
    ("serdes_bias_v2", "bias_v2.spice"),
    ("serdes_tx_sst_driver_5g_v6", "tx_sst_driver_5g_v6.spice"),
    ("serdes_monitor", "monitor.spice"),
    ("serdes_pll_top_r6", "pll_top_r6_v4p2_saff_full.spice"),
)

_GIT_BASE_ENV: dict[str, str] = {
    "GIT_AUTHOR_NAME": "CktIR Benchmark",
    "GIT_AUTHOR_EMAIL": "bench@cktir.dev",
    "GIT_COMMITTER_NAME": "CktIR Benchmark",
    "GIT_COMMITTER_EMAIL": "bench@cktir.dev",
    "GIT_AUTHOR_DATE": "2026-12-29T00:00:00Z",
    "GIT_COMMITTER_DATE": "2026-12-29T00:00:00Z",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
}

_PARAM_KV_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)=([^\s}]+)")
_NUM_UNIT_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)?)([a-zA-Z]*)$")


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(_GIT_BASE_ENV)
    src_path = str(Path(__file__).resolve().parents[2] / "src")
    prev_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_path}{os.pathsep}{prev_pp}" if prev_pp else src_path
    return env


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        env=_git_env(),
        capture_output=True,
        text=True,
        check=check,
    )


def get_git_version() -> str:
    """Return installed git version string for benchmark provenance."""
    try:
        return subprocess.check_output(["git", "--version"], text=True).strip()
    except Exception:
        return "unknown"


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "CktIR Benchmark")
    _git(repo, "config", "user.email", "bench@cktir.dev")


def _commit_all(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "--allow-empty", "-m", message)


def _count_git_diff_lines(repo: Path, rev_range: str, pathspec: str | None = None) -> int:
    """Count total added + removed lines in real ``git diff --numstat`` output."""
    args = ["diff", "--numstat", rev_range]
    if pathspec is not None:
        args.extend(["--", pathspec])
    proc = _git(repo, *args)
    total = 0
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            total += int(parts[0]) + int(parts[1])
    return total


def _changed_files_in_commit(repo: Path, rev_range: str = "HEAD~1..HEAD") -> set[str]:
    proc = _git(repo, "diff", "--name-only", rev_range)
    return {ln.strip() for ln in proc.stdout.splitlines() if ln.strip()}


# ---------------------------------------------------------------------------
# Authentic Xschem 3.4.5 .sch Emitter & Verifier (Self-Contained, Zero Deps)
# ---------------------------------------------------------------------------


def _device_symbol_name(kind: str) -> str:
    k = kind.lower()
    if "nmos" in k or "nfet" in k:
        return "devices/nmos4.sym"
    if "pmos" in k or "pfet" in k:
        return "devices/pmos4.sym"
    if k in ("r", "res", "resistor"):
        return "devices/res.sym"
    if k in ("c", "cap", "capacitor"):
        return "devices/capa.sym"
    if k in ("l", "ind", "inductor"):
        return "devices/ind.sym"
    return f"devices/{k}.sym"


def _parse_device_spec_string(spec: str) -> tuple[str, list[str], dict[str, str]]:
    """Parse a CktIR compact device string into (kind, pin_tokens, kv_params)."""
    tokens = spec.split()
    if not tokens:
        return ("device", [], {})
    kind = tokens[0]
    pos: list[str] = []
    kv: dict[str, str] = {}
    in_parens = False
    for tok in tokens[1:]:
        if "(" in tok:
            in_parens = True
        if "=" in tok and not in_parens:
            k, v = tok.split("=", 1)
            kv[k] = v
        elif not in_parens and _NUM_UNIT_RE.match(tok) and "value" not in kv:
            kv["value"] = tok
        else:
            cleaned = tok.strip("()")
            if cleaned:
                pos.append(cleaned)
        if ")" in tok:
            in_parens = False
    return kind, pos, kv


def emit_xschem_sch(
    mod_doc: dict[str, Any],
    *,
    pan_dx: int = 0,
    pan_dy: int = 0,
    reverse_wires: bool = False,
    comment: str = "",
) -> str:
    """Emit a deterministic, syntactically valid Xschem 3.4.5 ``.sch`` file from a CktIR module dict."""
    mod_name = str(mod_doc.get("module") or "cell")
    lines = [
        "v {xschem version=3.4.5 file_version=1.2}",
        "G {}",
        f"K {{{comment or f'cell={mod_name}'}}}",
        "V {}",
        "S {}",
        "E {}",
    ]

    devices = mod_doc.get("devices") or {}
    instances = mod_doc.get("instances") or {}
    wires: list[str] = []
    comps: list[str] = []

    for idx, (ref, raw_spec) in enumerate(sorted(devices.items())):
        col = idx % 4
        row = idx // 4
        x = 160 + col * 180 + pan_dx
        y = 120 + row * 140 + pan_dy
        if isinstance(raw_spec, str):
            kind, pos, kv = _parse_device_spec_string(raw_spec)
        else:
            kind = str(raw_spec.get("kind", "device"))
            pos = list((raw_spec.get("pins") or {}).values())
            kv = {str(k): str(v) for k, v in (raw_spec.get("params") or {}).items()}
            if raw_spec.get("value"):
                kv["value"] = str(raw_spec["value"])
        sym = _device_symbol_name(kind)
        attr_parts = [f"name={ref}"]
        for k in sorted(kv):
            attr_parts.append(f"{k}={kv[k]}")
        attrs = "\n".join(attr_parts)
        comps.append(f"C {{{sym}}} {x} {y} 0 0 {{{attrs}}}")
        for p_idx, net in enumerate(pos[:4]):
            wx1 = x - 40 + p_idx * 20
            wy1 = y - 30
            wx2 = wx1 + 40
            wy2 = wy1
            wires.append(f"N {wx1} {wy1} {wx2} {wy2} {{lab={net}}}")

    for idx, (iname, raw_inst) in enumerate(sorted(instances.items())):
        col = idx % 4
        row = (len(devices) // 4) + 1 + (idx // 4)
        x = 160 + col * 220 + pan_dx
        y = 160 + row * 160 + pan_dy
        if isinstance(raw_inst, str):
            mod_ref = raw_inst.split()[0] if raw_inst.split() else "subckt"
            attrs = f"name={iname}\nmodule={mod_ref}"
        else:
            mod_ref = str(raw_inst.get("module", "subckt"))
            attrs = f"name={iname}\nmodule={mod_ref}"
        comps.append(f"C {{{mod_ref}.sym}} {x} {y} 0 0 {{{attrs}}}")

    if reverse_wires:
        wires = list(reversed(wires))

    lines.extend(wires)
    lines.extend(comps)
    return "\n".join(lines) + "\n"


def _parse_xschem_components(sch_text: str) -> tuple[bool, dict[str, dict[str, str]]]:
    """Validate basic Xschem .sch integrity (no conflict markers, unique names) and extract params."""
    if "<<<<<<<" in sch_text or "=======" in sch_text or ">>>>>>>" in sch_text:
        return False, {}
    comps: dict[str, dict[str, str]] = {}
    header_re = re.compile(r"^C \{[^}]+\} -?\d+ -?\d+ \d+ \d+ \{", flags=re.MULTILINE)
    for m in header_re.finditer(sch_text):
        pos = m.end()
        depth = 1
        while pos < len(sch_text) and depth > 0:
            ch = sch_text[pos]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            pos += 1
        if depth != 0:
            return False, comps
        body = sch_text[m.end() : pos - 1]
        kv: dict[str, str] = {}
        for ln in body.splitlines():
            ln = ln.strip()
            if "=" in ln:
                k, v = ln.split("=", 1)
                kv[k.strip()] = v.strip()
        name = kv.get("name")
        if not name or name in comps:
            return False, comps
        comps[name] = kv
    return True, comps


# ---------------------------------------------------------------------------
# Realistic Foundry-Legal Parameter Perturbation (Zero Naming Leakage)
# ---------------------------------------------------------------------------


def _bump_numeric_token(val: str, step_index: int = 1) -> str:
    """Apply a realistic, foundry-legal numeric parameter change (no anomalous decimals)."""
    m = _NUM_UNIT_RE.match(val.strip())
    if not m:
        return val
    num_s, unit = m.group(1), m.group(2)
    num = float(num_s)
    if "." not in num_s and num >= 2:
        new_num = int(num) + (2 * step_index)
        return f"{new_num}{unit}"
    delta = round(num * (0.25 * step_index), 3)
    new_val = round(num + (delta if delta > 0 else 0.5), 3)
    if new_val.is_integer():
        return f"{int(new_val)}{unit}"
    return f"{new_val:g}{unit}"


def _mutate_device_spec(raw_spec: str, step_index: int = 1) -> tuple[str, str, str]:
    """Mutate one realistic electrical parameter on a compact CktIR device line.

    Returns ``(new_spec, param_key, new_value)``.
    """
    tokens = raw_spec.split()
    for pref in ("w", "W", "l", "L", "m", "nf", "value"):
        for idx, tok in enumerate(tokens[1:], start=1):
            if "=" in tok:
                k, v = tok.split("=", 1)
                if k == pref and _NUM_UNIT_RE.match(v):
                    new_v = _bump_numeric_token(v, step_index=step_index)
                    if new_v != v:
                        tokens[idx] = f"{k}={new_v}"
                        return " ".join(tokens), k, new_v
    in_parens = False
    for idx, tok in enumerate(tokens[1:], start=1):
        if "(" in tok:
            in_parens = True
        if not in_parens and "=" not in tok and _NUM_UNIT_RE.match(tok):
            new_v = _bump_numeric_token(tok, step_index=step_index)
            if new_v != tok:
                tokens[idx] = new_v
                return " ".join(tokens), "value", new_v
        if ")" in tok:
            in_parens = False
    new_v = str(1 + step_index)
    tokens.append(f"m={new_v}")
    return " ".join(tokens), "m", new_v


def _emit_module_spice(mod_doc: dict[str, Any], *, header_comment: str = "", reverse_devices: bool = False) -> str:
    """Emit a deterministic SPICE subcircuit block from a CktIR module dict."""
    name = str(mod_doc.get("module") or "cell")
    ports = list((mod_doc.get("ports") or {}).keys())
    lines: list[str] = []
    if header_comment:
        lines.append(f"* {header_comment}")
    lines.append(f".subckt {name} {' '.join(ports)}".rstrip())
    dev_items = list(sorted((mod_doc.get("devices") or {}).items()))
    if reverse_devices:
        dev_items = list(reversed(dev_items))
    for ref, spec in dev_items:
        if isinstance(spec, str):
            kind, pos, kv = _parse_device_spec_string(spec)
            kv_s = " ".join(f"{k}={v}" for k, v in sorted(kv.items()))
            lines.append(f"  {ref} {' '.join(pos)} {kind} {kv_s}".rstrip())
    for iname, inst in sorted((mod_doc.get("instances") or {}).items()):
        if isinstance(inst, str):
            lines.append(f"  {iname} {inst}")
    lines.append(f".ends {name}")
    return "\n".join(lines) + "\n"


def _emit_hierarchy_spice(
    mods: dict[str, dict[str, Any]],
    *,
    header_comment: str = "",
    reverse_module_name: str | None = None,
) -> str:
    blocks = [f"* {header_comment or 'Monolithic SPICE netlist export'}"]
    for mname in sorted(mods):
        blocks.append(
            _emit_module_spice(
                mods[mname],
                reverse_devices=(mname == reverse_module_name),
            ).rstrip()
        )
    return "\n\n".join(blocks) + "\n"


def _dump_ckt(doc: dict[str, Any], *, canonical: bool = True) -> str:
    if canonical:
        return json.dumps(format_ckt_dict(doc), indent=2) + "\n"
    return json.dumps(doc, indent=2) + "\n"


def _get_mod_container(doc: dict[str, Any]) -> dict[str, Any]:
    if "modules" in doc and isinstance(doc["modules"], dict):
        return doc["modules"][next(iter(doc["modules"]))]
    return doc


def _build_hierarchy_design(mods: dict[str, dict[str, Any]], root_name: str) -> Design:
    """Assemble a full multi-module Design from per-module CktIR dicts so SVS resolves child instances."""
    from cktir.model import Module, Port

    parsed = {m: parse_design_dict(d).root for m, d in mods.items()}
    for mod in list(parsed.values()):
        for inst in mod.instances.values():
            if inst.module_name not in parsed:
                stub_ports = {pk: Port(name=pk, direction="inout") for pk in inst.pin_bindings}
                parsed[inst.module_name] = Module(
                    name=inst.module_name,
                    kind="blackbox",
                    ports=stub_ports,
                )
    return Design(root=parsed[root_name], modules=parsed, diagnostics=[])


def _load_serdes_hierarchies() -> list[tuple[str, dict[str, dict[str, Any]]]]:
    out: list[tuple[str, dict[str, dict[str, Any]]]] = []
    for hid, fname in _SERDES_FIXTURES:
        text = (_FIXTURES_DIR / fname).read_text(encoding="utf-8")
        out.append((hid, import_spice_text(text)))
    return out


# ---------------------------------------------------------------------------
# Sub-Experiment E1: Real 3-Way Git Merge (3 Tiers × 3 Arms)
# ---------------------------------------------------------------------------


def _run_git_merge_trial(
    *,
    base_files: dict[str, str],
    branch_a_files: dict[str, str],
    branch_b_files: dict[str, str],
    enable_cktir_merge_driver: bool = False,
) -> tuple[bool, int, dict[str, str]]:
    """Execute a real ``git merge --no-edit`` of two parallel branches in a temp repo."""
    with tempfile.TemporaryDirectory() as tmpdir:
        repo = Path(tmpdir) / "repo"
        _init_repo(repo)
        if enable_cktir_merge_driver:
            driver_cmd = (
                f'"{sys.executable}" -c '
                '"import sys; from pathlib import Path; '
                'from cktir.merge_driver import run_git_merge_driver; '
                'sys.exit(run_git_merge_driver(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])))" '
                "%O %A %B"
            )
            _git(repo, "config", "merge.cktir.name", "CktIR semantic JSON merge driver")
            _git(repo, "config", "merge.cktir.driver", driver_cmd)
            (repo / ".gitattributes").write_text("*.ckt.json merge=cktir\n", encoding="utf-8")
        for rel, content in base_files.items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        _commit_all(repo, "base")

        _git(repo, "checkout", "-b", "feat/branch_a")
        for rel, content in branch_a_files.items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        _commit_all(repo, "branch A edit")

        _git(repo, "checkout", "main")
        _git(repo, "checkout", "-b", "feat/branch_b")
        for rel, content in branch_b_files.items():
            p = repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        _commit_all(repo, "branch B edit")

        _git(repo, "checkout", "main")
        _git(repo, "merge", "--no-edit", "feat/branch_a")
        proc = _git(repo, "merge", "--no-edit", "feat/branch_b", check=False)
        clean = proc.returncode == 0

        merged_files: dict[str, str] = {}
        conflict_hunks = 0
        for rel in sorted(set(base_files) | set(branch_a_files) | set(branch_b_files)):
            p = repo / rel
            if p.is_file():
                txt = p.read_text(encoding="utf-8")
                merged_files[rel] = txt
                conflict_hunks += txt.count("<<<<<<<")
        return clean, conflict_hunks, merged_files


def run_e1_parallel_merge(
    corpus: list[CorpusCircuit],
    serdes_hierarchies: list[tuple[str, dict[str, dict[str, Any]]]],
) -> tuple[list[GitMergeCaseResult], dict[str, dict[str, Any]]]:
    """Run E1 real 3-way git merge across same-module disjoint, adjacent, and multi-module tiers."""
    results: list[GitMergeCaseResult] = []

    eligible: list[tuple[CorpusCircuit, dict[str, Any], list[str]]] = []
    for item in corpus:
        doc = format_ckt_dict(json.loads(item.raw_ckt_text))
        mod = _get_mod_container(doc)
        dev_keys = list((mod.get("devices") or {}).keys())
        if len(dev_keys) >= 4:
            eligible.append((item, doc, dev_keys))
        if len(eligible) == 12:
            break

    # Tiers 1 & 2: same_module_disjoint and same_module_adjacent
    for tier, idx_b_fn in (
        ("same_module_disjoint", lambda keys: len(keys) - 1),
        ("same_module_adjacent", lambda keys: 1),
    ):
        tier_typed: ExpEMergeTier = tier  # type: ignore[assignment]
        for item, base_doc, dev_keys in eligible:
            d_a = dev_keys[0]
            d_b = dev_keys[idx_b_fn(dev_keys)]

            doc_a = copy.deepcopy(base_doc)
            mod_a = _get_mod_container(doc_a)
            new_spec_a, key_a, val_a = _mutate_device_spec(mod_a["devices"][d_a], step_index=1)
            mod_a["devices"][d_a] = new_spec_a

            doc_b = copy.deepcopy(base_doc)
            mod_b = _get_mod_container(doc_b)
            new_spec_b, key_b, val_b = _mutate_device_spec(mod_b["devices"][d_b], step_index=2)
            mod_b["devices"][d_b] = new_spec_b

            golden_doc = copy.deepcopy(base_doc)
            mod_g = _get_mod_container(golden_doc)
            mod_g["devices"][d_a] = new_spec_a
            mod_g["devices"][d_b] = new_spec_b
            golden_design = parse_design_dict(golden_doc, source_path=item.source_path, resolve_imports=True)

            # Arm 1: xschem_sch (Branch A edits d_a + realistic GUI canvas reflow +20,0; Branch B edits d_b)
            base_mod = _get_mod_container(base_doc)
            sch_base = emit_xschem_sch(base_mod)
            sch_a = emit_xschem_sch(mod_a, pan_dx=20, pan_dy=0)
            sch_b = emit_xschem_sch(mod_b, pan_dx=0, pan_dy=0)
            clean, hunks, merged = _run_git_merge_trial(
                base_files={"cell.sch": sch_base},
                branch_a_files={"cell.sch": sch_a},
                branch_b_files={"cell.sch": sch_b},
            )
            valid_sch, comps = _parse_xschem_components(merged["cell.sch"])
            both_ok = bool(
                clean
                and valid_sch
                and comps.get(d_a, {}).get(key_a) == val_a
                and comps.get(d_b, {}).get(key_b) == val_b
            )
            results.append(
                GitMergeCaseResult(
                    case_id=f"{tier}:{item.circuit_id}:xschem_sch",
                    circuit_id=item.circuit_id,
                    tier=tier_typed,
                    arm="xschem_sch",
                    clean_merge=clean,
                    conflict_hunks=hunks,
                    both_edits_preserved=both_ok,
                    post_merge_valid=bool(clean and valid_sch),
                    silent_corruption=bool(clean and not both_ok),
                    detail=f"d_a={d_a}, d_b={d_b}",
                )
            )

            # Arm 2: raw_spice (Branch A edits d_a + netlist re-export header/order; Branch B edits d_b)
            sp_base = _emit_module_spice(base_mod, header_comment="Exported rev 1")
            sp_a = _emit_module_spice(mod_a, header_comment="Exported rev 2 (branch_a)", reverse_devices=True)
            sp_b = _emit_module_spice(mod_b, header_comment="Exported rev 1")
            clean, hunks, merged = _run_git_merge_trial(
                base_files={"cell.sp": sp_base},
                branch_a_files={"cell.sp": sp_a},
                branch_b_files={"cell.sp": sp_b},
            )
            merged_sp = merged["cell.sp"]
            no_markers = "<<<<<<<" not in merged_sp
            both_sp = bool(clean and no_markers and f"{key_a}={val_a}" in merged_sp and f"{key_b}={val_b}" in merged_sp)
            results.append(
                GitMergeCaseResult(
                    case_id=f"{tier}:{item.circuit_id}:raw_spice",
                    circuit_id=item.circuit_id,
                    tier=tier_typed,
                    arm="raw_spice",
                    clean_merge=clean,
                    conflict_hunks=hunks,
                    both_edits_preserved=both_sp,
                    post_merge_valid=bool(clean and no_markers),
                    silent_corruption=bool(clean and not both_sp),
                    detail=f"d_a={d_a}, d_b={d_b}",
                )
            )

            # Arm 3: cktir (canonical cktir fmt on both branches)
            ckt_base = _dump_ckt(base_doc, canonical=True)
            ckt_a = _dump_ckt(doc_a, canonical=True)
            ckt_b = _dump_ckt(doc_b, canonical=True)
            clean, hunks, merged = _run_git_merge_trial(
                base_files={"cell.ckt.json": ckt_base},
                branch_a_files={"cell.ckt.json": ckt_a},
                branch_b_files={"cell.ckt.json": ckt_b},
            )
            post_valid = False
            both_ckt = False
            if clean:
                try:
                    m_doc = json.loads(merged["cell.ckt.json"])
                    m_design = parse_design_dict(m_doc, source_path=item.source_path, resolve_imports=True)
                    post_valid = bool(m_design.ok)
                    both_ckt = bool(m_design.ok and check_svs(golden_design, m_design).equivalent)
                except Exception:
                    post_valid = False
                    both_ckt = False
            results.append(
                GitMergeCaseResult(
                    case_id=f"{tier}:{item.circuit_id}:cktir",
                    circuit_id=item.circuit_id,
                    tier=tier_typed,
                    arm="cktir",
                    clean_merge=clean,
                    conflict_hunks=hunks,
                    both_edits_preserved=both_ckt,
                    post_merge_valid=post_valid,
                    silent_corruption=bool(clean and not both_ckt),
                    detail=f"d_a={d_a}, d_b={d_b}",
                )
            )

            # Arm 4: cktir_merge_driver (canonical .ckt.json + semantic 3-way Git merge driver)
            clean_d, hunks_d, merged_d = _run_git_merge_trial(
                base_files={"cell.ckt.json": ckt_base},
                branch_a_files={"cell.ckt.json": ckt_a},
                branch_b_files={"cell.ckt.json": ckt_b},
                enable_cktir_merge_driver=True,
            )
            post_valid_d = False
            both_ckt_d = False
            if clean_d:
                try:
                    m_doc_d = json.loads(merged_d["cell.ckt.json"])
                    m_design_d = parse_design_dict(m_doc_d, source_path=item.source_path, resolve_imports=True)
                    post_valid_d = bool(m_design_d.ok)
                    both_ckt_d = bool(m_design_d.ok and check_svs(golden_design, m_design_d).equivalent)
                except Exception:
                    post_valid_d = False
                    both_ckt_d = False
            results.append(
                GitMergeCaseResult(
                    case_id=f"{tier}:{item.circuit_id}:cktir_merge_driver",
                    circuit_id=item.circuit_id,
                    tier=tier_typed,
                    arm="cktir_merge_driver",
                    clean_merge=clean_d,
                    conflict_hunks=hunks_d,
                    both_edits_preserved=both_ckt_d,
                    post_merge_valid=post_valid_d,
                    silent_corruption=bool(clean_d and not both_ckt_d),
                    detail=f"d_a={d_a}, d_b={d_b}",
                )
            )

    # Tier 3: multi_module_disjoint (4 SerDes hierarchies × 3 disjoint module pairs = 12 merges)
    for hid, base_mods in serdes_hierarchies:
        dev_mods = [m for m in sorted(base_mods) if base_mods[m].get("devices")]
        cand_pairs: list[tuple[str, str]] = []
        for i in range(len(dev_mods)):
            for j in range(len(dev_mods) - 1, i, -1):
                cand_pairs.append((dev_mods[i], dev_mods[j]))
                if len(cand_pairs) == 3:
                    break
            if len(cand_pairs) == 3:
                break

        for p_idx, (ma, mb) in enumerate(cand_pairs):
            mods_a = copy.deepcopy(base_mods)
            da = next(iter(sorted(mods_a[ma]["devices"])))
            spec_a, key_a, val_a = _mutate_device_spec(mods_a[ma]["devices"][da], step_index=1)
            mods_a[ma]["devices"][da] = spec_a

            mods_b = copy.deepcopy(base_mods)
            db = next(iter(sorted(mods_b[mb]["devices"])))
            spec_b, key_b, val_b = _mutate_device_spec(mods_b[mb]["devices"][db], step_index=2)
            mods_b[mb]["devices"][db] = spec_b

            # Arm 1: xschem_sch (per-module .sch files — fair hierarchical baseline)
            sch_base_files = {f"sch/{m}.sch": emit_xschem_sch(base_mods[m]) for m in sorted(base_mods)}
            sch_a_files = {f"sch/{ma}.sch": emit_xschem_sch(mods_a[ma], pan_dx=20, pan_dy=0)}
            sch_b_files = {f"sch/{mb}.sch": emit_xschem_sch(mods_b[mb], pan_dx=0, pan_dy=20)}
            clean, hunks, merged = _run_git_merge_trial(
                base_files=sch_base_files,
                branch_a_files=sch_a_files,
                branch_b_files=sch_b_files,
            )
            ok_a, ca = _parse_xschem_components(merged[f"sch/{ma}.sch"])
            ok_b, cb = _parse_xschem_components(merged[f"sch/{mb}.sch"])
            both_ok = bool(clean and ok_a and ok_b and ca.get(da, {}).get(key_a) == val_a and cb.get(db, {}).get(key_b) == val_b)
            results.append(
                GitMergeCaseResult(
                    case_id=f"multi_module_disjoint:{hid}:p{p_idx}:xschem_sch",
                    circuit_id=f"{hid}#p{p_idx}",
                    tier="multi_module_disjoint",
                    arm="xschem_sch",
                    clean_merge=clean,
                    conflict_hunks=hunks,
                    both_edits_preserved=both_ok,
                    post_merge_valid=bool(clean and ok_a and ok_b),
                    silent_corruption=bool(clean and not both_ok),
                    detail=f"ma={ma}.{da}, mb={mb}.{db}",
                )
            )

            # Arm 2: raw_spice (monolithic .spice matching serdes_sky130 repo with export header)
            sp_base = _emit_hierarchy_spice(base_mods, header_comment=f"{hid} export rev 1")
            sp_a = _emit_hierarchy_spice(mods_a, header_comment=f"{hid} export rev 2 (branch_a)")
            sp_b = _emit_hierarchy_spice(mods_b, header_comment=f"{hid} export rev 2 (branch_b)")
            clean, hunks, merged = _run_git_merge_trial(
                base_files={f"{hid}.spice": sp_base},
                branch_a_files={f"{hid}.spice": sp_a},
                branch_b_files={f"{hid}.spice": sp_b},
            )
            msp = merged[f"{hid}.spice"]
            no_m = "<<<<<<<" not in msp
            both_sp = bool(clean and no_m and f"{key_a}={val_a}" in msp and f"{key_b}={val_b}" in msp)
            results.append(
                GitMergeCaseResult(
                    case_id=f"multi_module_disjoint:{hid}:p{p_idx}:raw_spice",
                    circuit_id=f"{hid}#p{p_idx}",
                    tier="multi_module_disjoint",
                    arm="raw_spice",
                    clean_merge=clean,
                    conflict_hunks=hunks,
                    both_edits_preserved=both_sp,
                    post_merge_valid=bool(clean and no_m),
                    silent_corruption=bool(clean and not both_sp),
                    detail=f"ma={ma}.{da}, mb={mb}.{db}",
                )
            )

            # Arm 3: cktir (modular per-module canonical .ckt.json files)
            ckt_base_files = {f"ir/{m}.ckt.json": _dump_ckt(base_mods[m], canonical=True) for m in sorted(base_mods)}
            ckt_a_files = {f"ir/{ma}.ckt.json": _dump_ckt(mods_a[ma], canonical=True)}
            ckt_b_files = {f"ir/{mb}.ckt.json": _dump_ckt(mods_b[mb], canonical=True)}
            clean, hunks, merged = _run_git_merge_trial(
                base_files=ckt_base_files,
                branch_a_files=ckt_a_files,
                branch_b_files=ckt_b_files,
            )
            post_valid = False
            both_ckt = False
            if clean:
                try:
                    merged_mods = {m: json.loads(merged[f"ir/{m}.ckt.json"]) for m in sorted(base_mods)}
                    golden_mods = copy.deepcopy(base_mods)
                    golden_mods[ma] = mods_a[ma]
                    golden_mods[mb] = mods_b[mb]
                    m_parsed = {m: parse_design_dict(d).root for m, d in merged_mods.items()}
                    g_parsed = {m: parse_design_dict(d).root for m, d in golden_mods.items()}
                    m_hashes = {e.name: e.merkle_hash for e in build_modules_index(m_parsed)}
                    g_hashes = {e.name: e.merkle_hash for e in build_modules_index(g_parsed)}
                    post_valid = len(m_hashes) == len(g_hashes)
                    both_ckt = bool(post_valid and m_hashes == g_hashes)
                except Exception:
                    post_valid = False
                    both_ckt = False
            results.append(
                GitMergeCaseResult(
                    case_id=f"multi_module_disjoint:{hid}:p{p_idx}:cktir",
                    circuit_id=f"{hid}#p{p_idx}",
                    tier="multi_module_disjoint",
                    arm="cktir",
                    clean_merge=clean,
                    conflict_hunks=hunks,
                    both_edits_preserved=both_ckt,
                    post_merge_valid=post_valid,
                    silent_corruption=bool(clean and not both_ckt),
                    detail=f"ma={ma}.{da}, mb={mb}.{db}",
                )
            )

            # Arm 4: cktir_merge_driver (modular per-module .ckt.json + semantic merge driver)
            clean_d, hunks_d, merged_d = _run_git_merge_trial(
                base_files=ckt_base_files,
                branch_a_files=ckt_a_files,
                branch_b_files=ckt_b_files,
                enable_cktir_merge_driver=True,
            )
            post_valid_d = False
            both_ckt_d = False
            if clean_d:
                try:
                    merged_mods_d = {m: json.loads(merged_d[f"ir/{m}.ckt.json"]) for m in sorted(base_mods)}
                    golden_mods_d = copy.deepcopy(base_mods)
                    golden_mods_d[ma] = mods_a[ma]
                    golden_mods_d[mb] = mods_b[mb]
                    m_parsed_d = {m: parse_design_dict(d).root for m, d in merged_mods_d.items()}
                    g_parsed_d = {m: parse_design_dict(d).root for m, d in golden_mods_d.items()}
                    m_hashes_d = {e.name: e.merkle_hash for e in build_modules_index(m_parsed_d)}
                    g_hashes_d = {e.name: e.merkle_hash for e in build_modules_index(g_parsed_d)}
                    post_valid_d = len(m_hashes_d) == len(g_hashes_d)
                    both_ckt_d = bool(post_valid_d and m_hashes_d == g_hashes_d)
                except Exception:
                    post_valid_d = False
                    both_ckt_d = False
            results.append(
                GitMergeCaseResult(
                    case_id=f"multi_module_disjoint:{hid}:p{p_idx}:cktir_merge_driver",
                    circuit_id=f"{hid}#p{p_idx}",
                    tier="multi_module_disjoint",
                    arm="cktir_merge_driver",
                    clean_merge=clean_d,
                    conflict_hunks=hunks_d,
                    both_edits_preserved=both_ckt_d,
                    post_merge_valid=post_valid_d,
                    silent_corruption=bool(clean_d and not both_ckt_d),
                    detail=f"ma={ma}.{da}, mb={mb}.{db}",
                )
            )

    summary: dict[str, dict[str, Any]] = {}
    for tier in ("same_module_disjoint", "same_module_adjacent", "multi_module_disjoint"):
        for arm in ("xschem_sch", "raw_spice", "cktir", "cktir_merge_driver"):
            sub = [r for r in results if r.tier == tier and r.arm == arm]
            n = len(sub)
            clean_cnt = sum(1 for r in sub if r.clean_merge)
            conflict_cnt = n - clean_cnt
            preserved_cnt = sum(1 for r in sub if r.both_edits_preserved)
            silent_cnt = sum(1 for r in sub if r.silent_corruption)
            summary[f"{tier}:{arm}"] = {
                "tier": tier,
                "arm": arm,
                "trials": n,
                "clean_merges": clean_cnt,
                "conflicts": conflict_cnt,
                "conflict_rate": round(conflict_cnt / max(1, n), 4),
                "both_edits_preserved_rate": round(preserved_cnt / max(1, n), 4),
                "silent_corruptions": silent_cnt,
            }

    return results, summary


# ---------------------------------------------------------------------------
# Sub-Experiment E2: Cosmetic Schematic Churn Hiding 1 Real Electrical Bug
# ---------------------------------------------------------------------------


def _run_pr_diff_pair(
    *,
    circuit_id: str,
    base_doc: dict[str, Any],
    source_path: Path | None,
    hierarchy_mods: dict[str, dict[str, Any]] | None = None,
    root_name: str | None = None,
) -> list[PrHiddenBugCaseResult]:
    """Run both a Bug-Hidden PR and a Pure-Cosmetic Control PR in real git repos."""
    base_doc_canon = format_ckt_dict(base_doc)
    base_mod = _get_mod_container(base_doc_canon)
    dev_keys = list((base_mod.get("devices") or {}).keys())
    target_dev = dev_keys[len(dev_keys) // 2]

    if hierarchy_mods is not None and root_name is not None:
        base_mods_copy = copy.deepcopy(hierarchy_mods)
        base_mods_copy[root_name] = base_doc_canon
        base_design = _build_hierarchy_design(base_mods_copy, root_name)
    else:
        base_design = parse_design_dict(base_doc_canon, source_path=source_path, resolve_imports=True)

    base_sch = emit_xschem_sch(base_mod)
    base_sp = _emit_module_spice(base_mod, header_comment="base rev")
    base_ckt = _dump_ckt(base_doc_canon, canonical=True)

    out: list[PrHiddenBugCaseResult] = []
    for is_control in (False, True):
        pr_doc = copy.deepcopy(base_doc_canon)
        pr_mod = _get_mod_container(pr_doc)
        if not is_control:
            new_spec, _, _ = _mutate_device_spec(pr_mod["devices"][target_dev], step_index=1)
            pr_mod["devices"][target_dev] = new_spec

        # Cosmetic churn across all 3 formats:
        pr_sch = emit_xschem_sch(pr_mod, pan_dx=40, pan_dy=20, reverse_wires=True, comment="schematic tidy")
        pr_sp = _emit_module_spice(pr_mod, header_comment="cosmetic tidy export", reverse_devices=True)
        pr_doc_churned = copy.deepcopy(pr_doc)
        cm = _get_mod_container(pr_doc_churned)
        cm["devices"] = dict(reversed(list(cm["devices"].items())))
        sem = dict(cm.get("semantics") or {})
        notes = list(sem.get("intent_notes") or [])
        notes.append("Cosmetic layout tidy pass.")
        sem["intent_notes"] = notes
        cm["semantics"] = sem
        pr_ckt = _dump_ckt(pr_doc_churned, canonical=False)

        with tempfile.TemporaryDirectory() as tmpdir:
            repo = Path(tmpdir) / "pr_repo"
            _init_repo(repo)
            (repo / "cell.sch").write_text(base_sch, encoding="utf-8")
            (repo / "cell.sp").write_text(base_sp, encoding="utf-8")
            (repo / "cell.ckt.json").write_text(base_ckt, encoding="utf-8")
            _commit_all(repo, "main base")

            _git(repo, "checkout", "-b", "pr/review")
            (repo / "cell.sch").write_text(pr_sch, encoding="utf-8")
            (repo / "cell.sp").write_text(pr_sp, encoding="utf-8")
            (repo / "cell.ckt.json").write_text(pr_ckt, encoding="utf-8")
            _commit_all(repo, "pr branch")

            xschem_lines = _count_git_diff_lines(repo, "main..HEAD", "cell.sch")
            spice_lines = _count_git_diff_lines(repo, "main..HEAD", "cell.sp")
            cktir_raw_lines = _count_git_diff_lines(repo, "main..HEAD", "cell.ckt.json")

        t0 = time.perf_counter()
        if hierarchy_mods is not None and root_name is not None:
            pr_mods_copy = copy.deepcopy(hierarchy_mods)
            pr_mods_copy[root_name] = pr_doc_churned
            pr_design = _build_hierarchy_design(pr_mods_copy, root_name)
        else:
            pr_design = parse_design_dict(pr_doc_churned, source_path=source_path, resolve_imports=True)
        sdiff = diff_designs(base_design, pr_design)
        diff_ms = (time.perf_counter() - t0) * 1000.0

        delta_e = (
            0
            if sdiff.electrical_invariant
            else (
                len(sdiff.added_devices)
                + len(sdiff.removed_devices)
                + len(sdiff.modified_devices)
                + len(sdiff.added_instances)
                + len(sdiff.removed_instances)
                + len(sdiff.modified_instances)
            )
        )
        xschem_snr = round(1.0 / max(1, xschem_lines), 4) if not is_control else 0.0
        spice_snr = round(1.0 / max(1, spice_lines), 4) if not is_control else 0.0

        kind_tag = "control" if is_control else "hidden_bug"
        out.append(
            PrHiddenBugCaseResult(
                case_id=f"{circuit_id}:{kind_tag}",
                circuit_id=circuit_id,
                is_control=is_control,
                xschem_diff_lines=xschem_lines,
                spice_diff_lines=spice_lines,
                cktir_raw_diff_lines=cktir_raw_lines,
                cktir_delta_e_count=delta_e,
                xschem_snr=xschem_snr,
                spice_snr=spice_snr,
                cktir_delta_e_detected=(not sdiff.electrical_invariant),
                cktir_svs_equivalent=sdiff.svs_equivalent,
                cktir_diff_ms=round(diff_ms, 3),
            )
        )
    return out


def run_e2_pr_hidden_bug(
    corpus: list[CorpusCircuit],
    serdes_hierarchies: list[tuple[str, dict[str, dict[str, Any]]]],
) -> tuple[list[PrHiddenBugCaseResult], dict[str, Any]]:
    """Run E2 PR hidden-bug vs pure-cosmetic control benchmark across 24 real circuits."""
    cases: list[PrHiddenBugCaseResult] = []
    for item in corpus:
        doc = json.loads(item.raw_ckt_text)
        if _get_mod_container(doc).get("devices"):
            cases.extend(_run_pr_diff_pair(circuit_id=item.circuit_id, base_doc=doc, source_path=item.source_path))

    for hid, mods in serdes_hierarchies:
        target_m = max(
            (m for m in sorted(mods) if mods[m].get("devices")),
            key=lambda m: len(mods[m].get("devices", {})),
        )
        cases.extend(
            _run_pr_diff_pair(
                circuit_id=f"{hid}/{target_m}",
                base_doc=mods[target_m],
                source_path=None,
                hierarchy_mods=mods,
                root_name=target_m,
            )
        )

    bugs = [c for c in cases if not c.is_control]
    ctrls = [c for c in cases if c.is_control]
    summary = {
        "bug_pr_count": len(bugs),
        "control_pr_count": len(ctrls),
        "xschem_median_diff_lines_bug": round(statistics.median(c.xschem_diff_lines for c in bugs), 1),
        "spice_median_diff_lines_bug": round(statistics.median(c.spice_diff_lines for c in bugs), 1),
        "cktir_raw_median_diff_lines_bug": round(statistics.median(c.cktir_raw_diff_lines for c in bugs), 1),
        "cktir_median_delta_e_bug": round(statistics.median(c.cktir_delta_e_count for c in bugs), 1),
        "xschem_median_snr": round(statistics.median(c.xschem_snr for c in bugs), 4),
        "spice_median_snr": round(statistics.median(c.spice_snr for c in bugs), 4),
        "cktir_bug_recall": round(sum(1 for c in bugs if c.cktir_delta_e_detected) / max(1, len(bugs)), 4),
        "cktir_control_fpr": round(sum(1 for c in ctrls if c.cktir_delta_e_detected) / max(1, len(ctrls)), 4),
        "xschem_raw_git_control_noisy_rate": round(sum(1 for c in ctrls if c.xschem_diff_lines > 0) / max(1, len(ctrls)), 4),
        "spice_raw_git_control_noisy_rate": round(sum(1 for c in ctrls if c.spice_diff_lines > 0) / max(1, len(ctrls)), 4),
        "median_cktir_diff_ms": round(statistics.median(c.cktir_diff_ms for c in cases), 3),
    }
    return cases, summary


# ---------------------------------------------------------------------------
# Sub-Experiment E3: Module-Level Merkle Incremental Reuse Across Git History
# ---------------------------------------------------------------------------


def _ancestor_cone(changed_mods: set[str], used_by: dict[str, tuple[str, ...]]) -> set[str]:
    """Compute transitive ancestor invalidation cone for a set of modified modules."""
    invalid = set(changed_mods)
    stack = list(changed_mods)
    while stack:
        cur = stack.pop()
        for parent in used_by.get(cur, ()):
            if parent not in invalid:
                invalid.add(parent)
                stack.append(parent)
    return invalid


def _write_e3_snapshot(
    *,
    hid: str,
    cur_mods: dict[str, dict[str, Any]],
    pan_offset: dict[str, int],
    sch_comment: dict[str, str],
    repo_sp: Path,
    repo_sch: Path,
    repo_ir: Path,
    msg: str,
    sp_comment: str,
) -> None:
    (repo_sp / f"{hid}.spice").write_text(
        _emit_hierarchy_spice(cur_mods, header_comment=sp_comment),
        encoding="utf-8",
    )
    _commit_all(repo_sp, msg)

    for m in sorted(cur_mods):
        p_sch = repo_sch / "sch" / f"{m}.sch"
        p_sch.parent.mkdir(parents=True, exist_ok=True)
        p_sch.write_text(
            emit_xschem_sch(cur_mods[m], pan_dx=pan_offset[m], comment=sch_comment[m]),
            encoding="utf-8",
        )
    _commit_all(repo_sch, msg)

    for m in sorted(cur_mods):
        p_ir = repo_ir / "ir" / f"{m}.ckt.json"
        p_ir.parent.mkdir(parents=True, exist_ok=True)
        p_ir.write_text(_dump_ckt(cur_mods[m], canonical=True), encoding="utf-8")
    _commit_all(repo_ir, msg)


def run_e3_merkle_reuse(
    serdes_hierarchies: list[tuple[str, dict[str, dict[str, Any]]]],
) -> tuple[list[MerkleCommitReuseResult], dict[str, Any]]:
    """Run E3 6-commit real git history incremental cache reuse on all 4 SerDes hierarchies."""
    commits_out: list[MerkleCommitReuseResult] = []

    for hid, base_mods in serdes_hierarchies:
        total = len(base_mods)
        parsed_base = {m: parse_design_dict(d).root for m, d in base_mods.items()}
        base_idx = build_modules_index(parsed_base)
        used_by = {e.name: e.used_by for e in base_idx}
        topo_order = [e.name for e in base_idx]

        dev_topo = [m for m in topo_order if base_mods[m].get("devices")]
        leaf1 = dev_topo[0]
        leaf2 = dev_topo[-1] if len(dev_topo) > 1 else leaf1
        mid_m = dev_topo[len(dev_topo) // 2]
        top_m = topo_order[-1]

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            repo_sp = root / "spice_mono"
            repo_sch = root / "xschem_per_mod"
            repo_ir = root / "cktir_mod"
            for r in (repo_sp, repo_sch, repo_ir):
                _init_repo(r)

            cur_mods = copy.deepcopy(base_mods)
            # Cumulative per-module cosmetic state so electrical commits don't revert prior tidy passes
            pan_offset: dict[str, int] = {m: 0 for m in cur_mods}
            sch_comment: dict[str, str] = {m: f"cell={m}" for m in cur_mods}

            _write_e3_snapshot(
                hid=hid,
                cur_mods=cur_mods,
                pan_offset=pan_offset,
                sch_comment=sch_comment,
                repo_sp=repo_sp,
                repo_sch=repo_sch,
                repo_ir=repo_ir,
                msg="base",
                sp_comment=f"{hid} base",
            )
            prev_merkle = {e.name: e.merkle_hash for e in base_idx}

            plan: list[tuple[str, bool]] = [
                ("cosmetic_all", True),
                ("leaf_sizing", False),
                ("cosmetic_leaf", True),
                ("mid_sizing", False),
                ("top_comment", True),
                ("second_leaf_sizing", False),
            ]

            for c_idx, (ckind, is_cosmetic) in enumerate(plan, start=1):
                if ckind == "cosmetic_all":
                    for m in cur_mods:
                        pan_offset[m] += 20
                        sch_comment[m] = f"tidy c{c_idx}"
                        sem = dict(cur_mods[m].get("semantics") or {})
                        sem["intent_notes"] = [f"global tidy c{c_idx}"]
                        cur_mods[m]["semantics"] = sem
                elif ckind == "leaf_sizing":
                    d0 = next(iter(sorted(cur_mods[leaf1]["devices"])))
                    ns, _, _ = _mutate_device_spec(cur_mods[leaf1]["devices"][d0], step_index=1)
                    cur_mods[leaf1]["devices"][d0] = ns
                elif ckind == "cosmetic_leaf":
                    pan_offset[leaf1] += 20
                    sch_comment[leaf1] = f"leaf tidy c{c_idx}"
                    sem = dict(cur_mods[leaf1].get("semantics") or {})
                    sem["intent_notes"] = [f"leaf tidy c{c_idx}"]
                    cur_mods[leaf1]["semantics"] = sem
                elif ckind == "mid_sizing":
                    d0 = next(iter(sorted(cur_mods[mid_m]["devices"])))
                    ns, _, _ = _mutate_device_spec(cur_mods[mid_m]["devices"][d0], step_index=1)
                    cur_mods[mid_m]["devices"][d0] = ns
                elif ckind == "top_comment":
                    pan_offset[top_m] += 20
                    sch_comment[top_m] = f"top doc update c{c_idx}"
                    sem = dict(cur_mods[top_m].get("semantics") or {})
                    sem["intent_notes"] = [f"top doc update c{c_idx}"]
                    cur_mods[top_m]["semantics"] = sem
                elif ckind == "second_leaf_sizing":
                    d0 = next(iter(sorted(cur_mods[leaf2]["devices"])))
                    ns, _, _ = _mutate_device_spec(cur_mods[leaf2]["devices"][d0], step_index=2)
                    cur_mods[leaf2]["devices"][d0] = ns

                _write_e3_snapshot(
                    hid=hid,
                    cur_mods=cur_mods,
                    pan_offset=pan_offset,
                    sch_comment=sch_comment,
                    repo_sp=repo_sp,
                    repo_sch=repo_sch,
                    repo_ir=repo_ir,
                    msg=ckind,
                    sp_comment=f"{hid} {ckind} c{c_idx}",
                )

                # 1) Monolithic Raw SPICE file-level git diff invalidation
                sp_changed = _changed_files_in_commit(repo_sp)
                sp_reused = 0 if sp_changed else total

                # 2) Per-module Xschem .sch file-level git diff + ancestor-cone invalidation
                sch_changed_files = _changed_files_in_commit(repo_sch)
                sch_changed_mods = {Path(f).stem for f in sch_changed_files if f.endswith(".sch")}
                sch_invalid = _ancestor_cone(sch_changed_mods, used_by)
                sch_reused = total - len(sch_invalid)

                # 3) CktIR module-level topological Merkle hash diff
                t0 = time.perf_counter()
                parsed_cur = {m: parse_design_dict(d).root for m, d in cur_mods.items()}
                cur_idx = build_modules_index(parsed_cur)
                idx_ms = (time.perf_counter() - t0) * 1000.0
                cur_merkle = {e.name: e.merkle_hash for e in cur_idx}
                cktir_reused = sum(1 for m in cur_merkle if cur_merkle[m] == prev_merkle.get(m))
                prev_merkle = cur_merkle

                commits_out.append(
                    MerkleCommitReuseResult(
                        hierarchy_id=hid,
                        commit_index=c_idx,
                        commit_kind=ckind,
                        is_cosmetic=is_cosmetic,
                        total_modules=total,
                        spice_mono_reused=sp_reused,
                        xschem_file_reused=sch_reused,
                        cktir_merkle_reused=cktir_reused,
                        spice_mono_reuse_rate=round(sp_reused / max(1, total), 4),
                        xschem_file_reuse_rate=round(sch_reused / max(1, total), 4),
                        cktir_merkle_reuse_rate=round(cktir_reused / max(1, total), 4),
                        cktir_index_ms=round(idx_ms, 3),
                    )
                )

    cosmetic_rows = [c for c in commits_out if c.is_cosmetic]
    elec_rows = [c for c in commits_out if not c.is_cosmetic]

    def _weighted_rate(rows: list[MerkleCommitReuseResult], attr: str) -> float:
        tot_m = sum(r.total_modules for r in rows)
        reused = sum(getattr(r, attr) for r in rows)
        return round(reused / max(1, tot_m), 4)

    summary = {
        "hierarchies": len(serdes_hierarchies),
        "total_commits": len(commits_out),
        "total_module_evaluations": sum(r.total_modules for r in commits_out),
        "overall_spice_mono_reuse_rate": _weighted_rate(commits_out, "spice_mono_reused"),
        "overall_xschem_file_reuse_rate": _weighted_rate(commits_out, "xschem_file_reused"),
        "overall_cktir_merkle_reuse_rate": _weighted_rate(commits_out, "cktir_merkle_reused"),
        "cosmetic_xschem_file_reuse_rate": _weighted_rate(cosmetic_rows, "xschem_file_reused"),
        "cosmetic_cktir_merkle_reuse_rate": _weighted_rate(cosmetic_rows, "cktir_merkle_reused"),
        "electrical_xschem_file_reuse_rate": _weighted_rate(elec_rows, "xschem_file_reused"),
        "electrical_cktir_merkle_reuse_rate": _weighted_rate(elec_rows, "cktir_merkle_reused"),
        "median_cktir_index_ms": round(statistics.median(r.cktir_index_ms for r in commits_out), 3),
    }
    return commits_out, summary


def run_experiment_e(corpus: list[CorpusCircuit] | None = None) -> ExperimentEReport:
    """Run all three sub-experiments (E1, E2, E3) of the Git Collaborative Management Benchmark."""
    if corpus is None:
        corpus = load_benchmark_corpus(include_sar=True)
    serdes_hierarchies = _load_serdes_hierarchies()

    merge_cases, merge_summary = run_e1_parallel_merge(corpus, serdes_hierarchies)
    pr_cases, pr_summary = run_e2_pr_hidden_bug(corpus, serdes_hierarchies)
    merkle_commits, merkle_summary = run_e3_merkle_reuse(serdes_hierarchies)

    return ExperimentEReport(
        git_version=get_git_version(),
        merge_cases=merge_cases,
        merge_summary_by_tier_arm=merge_summary,
        pr_bug_cases=pr_cases,
        pr_bug_summary=pr_summary,
        merkle_commits=merkle_commits,
        merkle_summary=merkle_summary,
    )
