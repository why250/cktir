"""Ruff-style AST/IR linter, TOML config loader, and SVS-verified auto-fixer for CktIR."""
from __future__ import annotations

import copy
import difflib
import json
import re
import tomllib
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from .erc import _GROUND_RAILS_UP, _POWER_RAILS_UP, lint_design
from .fmt import format_ckt_dict
from .model import Design, Module
from .parser import load_design, parse_design_dict
from .svs import check_svs

Fixability = Literal["none", "safe", "unsafe"]
_CKTIR_SUFFIXES = (".ckt.json", ".ckt.jsonc", ".ckt.yaml", ".ckt.yml")
_SKIP_DIRS = frozenset({".git", ".cktir_cache", "__pycache__", "node_modules", ".venv", "venv"})
_BULK_PIN_RE = re.compile(r"\b(B|SUB)=([^\s)]+)")


@dataclass(frozen=True)
class RuleSpec:
    code: str
    legacy_codes: tuple[str, ...]
    category: str
    severity: Literal["error", "warning"]
    fixable: Fixability
    summary: str


RULE_CATALOG: tuple[RuleSpec, ...] = (
    RuleSpec("E001", ("DANGLING_NET",), "E", "warning", "none", "Net connected to only one terminal (possible typo or floating node)."),
    RuleSpec("E002", ("INVERTED_BULK_TIE",), "E", "warning", "unsafe", "MOSFET bulk pin tied to inverted supply rail."),
    RuleSpec("E003", ("IMPLICIT_BULK_RAIL",), "E", "warning", "none", "MOSFET omits bulk pin when default rail does not exist in module."),
    RuleSpec("E004", ("UNUSED_PORT",), "E", "warning", "none", "Declared port is not connected to any device or instance."),
    RuleSpec("E005", ("NONEMPTY_BLACKBOX",), "E", "error", "none", "Blackbox module declares devices or instances."),
    RuleSpec("E006", ("MUTUAL_MISSING_INDUCTOR", "MUTUAL_UNKNOWN_INDUCTOR"), "E", "error", "none", "Mutual coupling references missing or unknown inductor."),
    RuleSpec("P001", ("UNDEFINED_PARAM",), "P", "error", "none", "Expression references an undeclared parameter."),
    RuleSpec("P002", ("CYCLIC_PARAM",), "P", "error", "none", "Cyclic dependency in module parameters."),
    RuleSpec("P003", ("UNKNOWN_INSTANCE_PARAM",), "P", "error", "none", "Instance overrides parameter not declared on target module."),
    RuleSpec("M001", ("MATCH_PARAM_DRIFT",), "M", "warning", "unsafe", "Matched devices in @match group have mismatched w/l sizing."),
    RuleSpec("M002", ("MATCH_UNKNOWN_DEVICE",), "M", "error", "none", "@match constraint references nonexistent device."),
    RuleSpec("M003", ("MATCH_KIND_MISMATCH",), "M", "warning", "none", "@match constraint mixes different device kinds."),
    RuleSpec("M004", ("INVALID_MATCH_GROUP",), "M", "warning", "none", "@match group contains fewer than 2 devices."),
    RuleSpec("S001", ("SEM_DANGLING_REF", "SEM_STALE_REF", "SEM_INVALID"), "S", "warning", "none", "Stale or dangling reference in module semantics."),
    RuleSpec("S002", ("MODULE_TOO_LARGE",), "S", "warning", "none", "Module exceeds max_devices_per_module threshold."),
    RuleSpec("F001", ("UNFORMATTED_IR",), "F", "warning", "safe", "File is not in canonical `cktir fmt` form (key order or engineering units)."),
    RuleSpec("F002", ("DUPLICATE_MATCH_GROUP",), "F", "warning", "safe", "Duplicate @match constraint group entry."),
)
_RULE_BY_CODE = {r.code: r for r in RULE_CATALOG}
_LEGACY_TO_RULE = {leg: r for r in RULE_CATALOG for leg in r.legacy_codes}


@dataclass(frozen=True)
class LintConfig:
    select: tuple[str, ...] = ("E", "P", "M", "S", "F")
    ignore: tuple[str, ...] = ()
    max_devices_per_module: int = 100
    config_source: str = "default"

    def is_enabled(self, rule_code: str, legacy_code: str = "") -> bool:
        toks = {rule_code.upper()} | ({legacy_code.upper()} if legacy_code else set())

        def _hit(pats: Sequence[str]) -> bool:
            return any((p := x.strip().upper()) and (p == "ALL" or p in toks or (len(p) == 1 and any(t.startswith(p) for t in toks))) for x in pats)

        return (not self.select or _hit(self.select)) and not (self.ignore and _hit(self.ignore))


@dataclass(frozen=True)
class LintFinding:
    file: str
    rule_code: str
    legacy_code: str
    severity: str
    location: str
    message: str
    fixable: Fixability = "none"
    fixed: bool = False

    def format_line(self) -> str:
        loc = f":{self.location}" if self.location else ""
        badge = " [*]" if self.fixable == "safe" else (" [unsafe-fix]" if self.fixable == "unsafe" else "")
        return f"{self.file}{loc}: {self.rule_code} [{self.legacy_code}] {self.message}{badge}{' (fixed)' if self.fixed else ''}"


@dataclass(frozen=True)
class CheckReport:
    files_checked: int
    findings: list[LintFinding]
    fixed_count: int
    remaining_count: int
    diffs: dict[str, str] = field(default_factory=dict)
    config_source: str = "default"

    @property
    def ok(self) -> bool:
        return self.remaining_count == 0

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "files_checked": self.files_checked, "fixed_count": self.fixed_count, "remaining_count": self.remaining_count, "config_source": self.config_source, "findings": [asdict(f) for f in self.findings], "diffs": self.diffs}


def load_lint_config(start_dir: Path | None = None, *, config_path: Path | None = None, select_override: Sequence[str] | None = None, ignore_override: Sequence[str] | None = None, max_devices_override: int | None = None) -> LintConfig:
    raw_cfg: dict[str, Any] = {}
    source = "default"
    if config_path is not None:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
        raw_cfg, source = data.get("tool", {}).get("cktir", {}).get("lint", data.get("lint", data)), str(config_path)
    else:
        cur = (start_dir or Path.cwd()).resolve()
        for parent in (cur, *cur.parents):
            if (ct := parent / "cktir.toml").is_file():
                raw_cfg, source = tomllib.loads(ct.read_text(encoding="utf-8")).get("lint", tomllib.loads(ct.read_text(encoding="utf-8"))), str(ct)
                break
            if (pp := parent / "pyproject.toml").is_file():
                lint_sec = tomllib.loads(pp.read_text(encoding="utf-8")).get("tool", {}).get("cktir", {}).get("lint")
                if isinstance(lint_sec, dict):
                    raw_cfg, source = lint_sec, str(pp)
                    break
    select = tuple(select_override) if select_override is not None else tuple(str(x) for x in raw_cfg.get("select", ("E", "P", "M", "S", "F")))
    ignore = tuple(ignore_override) if ignore_override is not None else tuple(str(x) for x in raw_cfg.get("ignore", ()))
    max_devs = int(max_devices_override if max_devices_override is not None else raw_cfg.get("max-devices-per-module", raw_cfg.get("max_devices_per_module", 100)))
    return LintConfig(select=select, ignore=ignore, max_devices_per_module=max_devs, config_source=source)


def discover_cktir_files(paths: Iterable[Path]) -> list[Path]:
    found: set[Path] = set()
    for raw in paths:
        p = raw.resolve()
        if p.is_file():
            found.add(p)
        elif p.is_dir():
            found.update(
                c.resolve()
                for c in p.rglob("*")
                if c.is_file() and not any(part in _SKIP_DIRS for part in c.relative_to(p).parts) and any(c.name.lower().endswith(s) for s in _CKTIR_SUFFIXES)
            )
    return sorted(found)


def _iter_mods(doc: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    if isinstance(doc.get("modules"), dict):
        return [(str(k), v) for k, v in doc["modules"].items() if isinstance(v, dict)]
    return [(str(doc.get("module") or "ROOT"), doc)]


def _collect_file(path: Path, cfg: LintConfig) -> tuple[list[LintFinding], Design | None, dict[str, Any] | None, str]:
    raw_text, design = path.read_text(encoding="utf-8"), load_design(path)
    findings, seen = [], set()
    diags = list(design.diagnostics) + (lint_design(design, max_devices_per_module=cfg.max_devices_per_module) if design.ok else [])
    for d in diags:
        if (k := (d.code, d.location, d.message)) in seen:
            continue
        seen.add(k)
        rule = _LEGACY_TO_RULE.get(d.code) or (_RULE_BY_CODE["S001"] if d.code.startswith("SEM_") else RuleSpec(d.code, (d.code,), "E", "error", "none", d.code))
        if cfg.is_enabled(rule.code, d.code):
            findings.append(LintFinding(str(path), rule.code, d.code, d.severity, d.location, d.message, rule.fixable))
    doc: dict[str, Any] | None = None
    if path.name.lower().endswith(".ckt.json"):
        try:
            parsed = json.loads(raw_text)
            if isinstance(parsed, dict):
                doc = parsed
                if cfg.is_enabled("F001", "UNFORMATTED_IR") and raw_text != json.dumps(format_ckt_dict(doc, normalize_numbers=True), indent=2, ensure_ascii=False) + "\n":
                    findings.append(LintFinding(str(path), "F001", "UNFORMATTED_IR", "warning", "", "File is not canonically formatted (`cktir fmt`).", "safe"))
                if cfg.is_enabled("F002", "DUPLICATE_MATCH_GROUP"):
                    for mname, mdoc in _iter_mods(doc):
                        mg = (mdoc.get("constraints") or {}).get("match") if isinstance(mdoc.get("constraints"), dict) else None
                        if isinstance(mg, list):
                            seen_m: set[tuple[str, ...]] = set()
                            for i, g in enumerate(mg):
                                if isinstance(g, list) and (sig := tuple(sorted(str(x) for x in g))) in seen_m:
                                    findings.append(LintFinding(str(path), "F002", "DUPLICATE_MATCH_GROUP", "warning", f"{mname}.constraints.match[{i}]", f"Duplicate @match group {g}.", "safe"))
                                elif isinstance(g, list):
                                    seen_m.add(sig)
        except json.JSONDecodeError:
            pass
    return findings, design, doc, raw_text


def _rail(mod: Module, pwr: bool) -> str:
    rset = _POWER_RAILS_UP if pwr else _GROUND_RAILS_UP
    return next((n for n in [*mod.ports, *(v for d in mod.devices.values() for v in d.pins.values())] if n.strip().upper() in rset), "VDD" if pwr else "VSS")


def _fix_e002(doc: dict[str, Any], design: Design) -> int:
    fixed = 0
    for mname, mdoc in _iter_mods(doc):
        mod, devs_raw = design.modules.get(mname), mdoc.get("devices")
        if mod is None or not isinstance(devs_raw, dict):
            continue
        pwr_r, gnd_r = _rail(mod, True), _rail(mod, False)
        for ref, dev in mod.devices.items():
            bulk = dev.pins.get("B") or dev.pins.get("SUB")
            if dev.kind not in ("nmos", "pmos") or bulk is None or ref not in devs_raw:
                continue
            exp = gnd_r if (dev.kind == "nmos" and bulk.strip().upper() in _POWER_RAILS_UP) else (pwr_r if (dev.kind == "pmos" and bulk.strip().upper() in _GROUND_RAILS_UP) else None)
            if exp is None:
                continue
            raw_e = devs_raw[ref]
            if isinstance(raw_e, str):
                new_e, n = _BULK_PIN_RE.subn(rf"\1={exp}", raw_e, count=1)
                if n == 0 and (mp := re.search(r"\(([^)]+)\)", raw_e)) and len(pt := mp.group(1).split()) == 4 and pt[3] == bulk:
                    new_e, n = raw_e[: mp.start(1)] + " ".join([*pt[:3], exp]) + raw_e[mp.end(1) :], 1
                if n > 0 and new_e != raw_e:
                    devs_raw[ref], fixed = new_e, fixed + 1
            elif isinstance(raw_e, dict) and isinstance(raw_e.get("pins"), dict):
                for pk in ("B", "SUB"):
                    if pk in raw_e["pins"]:
                        raw_e["pins"][pk], fixed = exp, fixed + 1
                        break
    return fixed


def _fix_m001(doc: dict[str, Any], design: Design) -> int:
    fixed = 0
    for mname, mdoc in _iter_mods(doc):
        mod, devs_raw, cons = design.modules.get(mname), mdoc.get("devices"), mdoc.get("constraints")
        if mod is None or not isinstance(devs_raw, dict) or not isinstance(cons, dict) or not isinstance(cons.get("match"), list):
            continue
        for grp in cons["match"]:
            matched = [mod.devices[str(r)] for r in grp if str(r) in mod.devices] if isinstance(grp, list) else []
            if len(matched) < 2:
                continue
            for skey in ("w", "l"):
                vbr = [(d.ref, str(v).strip()) for d in matched for k, v in d.params.items() if k.lower() == skey]
                norms = [v.lower() for _, v in vbr]
                if len(vbr) < 2 or len(set(norms)) <= 1:
                    continue
                top_n, top_c = Counter(norms).most_common(1)[0]
                canon = next(v for _, v in vbr if v.lower() == top_n) if top_c > 1 else vbr[0][1]
                for ref, cur_v in vbr:
                    if cur_v.lower() != canon.lower() and ref in devs_raw:
                        re_e = devs_raw[ref]
                        if isinstance(re_e, str):
                            pat = re.compile(rf"\b({re.escape(skey)})=([^\s]+)", flags=re.IGNORECASE)
                            devs_raw[ref] = pat.sub(rf"\1={canon}", re_e, count=1) if pat.search(re_e) else f"{re_e} {skey}={canon}"
                        elif isinstance(re_e, dict):
                            p = dict(re_e.get("params") or {})
                            p[next((k for k in p if k.lower() == skey), skey)] = canon
                            re_e["params"] = p
                        fixed += 1
    return fixed


def _fix_f002(doc: dict[str, Any]) -> int:
    fixed = 0
    for _, mdoc in _iter_mods(doc):
        cons = mdoc.get("constraints")
        if isinstance(cons, dict) and isinstance(cons.get("match"), list):
            seen: set[tuple[str, ...]] = set()
            out: list[Any] = []
            for g in cons["match"]:
                if isinstance(g, list) and (sig := tuple(sorted(str(x) for x in g))) in seen:
                    fixed += 1
                else:
                    if isinstance(g, list):
                        seen.add(sig)
                    out.append(g)
            cons["match"] = out
    return fixed


def check_paths(paths: Sequence[Path], *, config: LintConfig | None = None, fix: bool = False, unsafe_fixes: bool = False, show_diff: bool = False) -> CheckReport:
    cfg, files = config or load_lint_config(), discover_cktir_files(paths)
    all_f, diffs, total_fixed = [], {}, 0
    for fpath in files:
        findings, design, doc, raw_text = _collect_file(fpath, cfg)
        if not (fix or show_diff) or doc is None or design is None:
            all_f.extend(findings)
            continue
        mut, did_safe, did_unsafe = copy.deepcopy(doc), False, False
        if any(f.rule_code == "F002" for f in findings) and _fix_f002(mut) > 0:
            did_safe = True
        if unsafe_fixes:
            if any(f.rule_code == "E002" for f in findings) and _fix_e002(mut, design) > 0:
                did_unsafe = True
            if any(f.rule_code == "M001" for f in findings) and _fix_m001(mut, design) > 0:
                did_unsafe = True
        if any(f.rule_code == "F001" for f in findings) or did_safe or did_unsafe:
            mut = format_ckt_dict(mut, normalize_numbers=True)
        new_text = json.dumps(mut, indent=2, ensure_ascii=False) + "\n"
        if new_text == raw_text or (not did_unsafe and design.ok and not ((cd := parse_design_dict(mut, source_path=fpath, resolve_imports=True)).ok and check_svs(design, cd).equivalent)):
            all_f.extend(findings)
            continue
        if show_diff and (ud := "".join(difflib.unified_diff(raw_text.splitlines(keepends=True), new_text.splitlines(keepends=True), fromfile=f"a/{fpath.name}", tofile=f"b/{fpath.name}"))):
            diffs[str(fpath)] = ud
        if fix and not show_diff:
            fpath.write_text(new_text, encoding="utf-8")
            after, _, _, _ = _collect_file(fpath, cfg)
            akeys = {(f.rule_code, f.location, f.message) for f in after}
            for f in findings:
                if (f.rule_code, f.location, f.message) not in akeys:
                    total_fixed += 1
                    all_f.append(LintFinding(**{**asdict(f), "fixed": True}))
            all_f.extend(after)
        else:
            all_f.extend(findings)
    return CheckReport(len(files), all_f, total_fixed, sum(1 for f in all_f if not f.fixed), diffs, cfg.config_source)


def format_rules_table() -> str:
    return "\n".join(["Code | Legacy ERC Code(s) | Sev | Fix | Summary", "---|---|---|---|---", *(f"{r.code} | {', '.join(r.legacy_codes)} | {r.severity} | {r.fixable} | {r.summary}" for r in RULE_CATALOG)]) + "\n"
