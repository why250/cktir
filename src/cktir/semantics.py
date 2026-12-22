"""Optional zero-hash circuit semantics: canonical HIR, signal-graph audit & LLM summary."""
from __future__ import annotations

import copy
import hashlib
import json
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from .model import Diagnostic, Module
from .motifs import classify_rails, detect_motifs, find_symmetry_safe_feedback_nets

SEMANTICS_SCHEMA = "cktir-semantics/v0.2"
_KNOWN_SCHEMAS = ("cktir-semantics/v0.1", "cktir-semantics/v0.2")
_RAIL_KEYS = ("power", "ground", "mid")
_SUBSTRATE_PINS = frozenset({"B", "SUB", "DNW", "ISO"})
_ALWAYS_SUBSTRATE_PINS = frozenset({"SUB", "DNW", "ISO"})
_LIST_SECTIONS = ("motifs", "blocks", "signal_paths", "feedback_nets", "matching", "intent_notes")


@dataclass(frozen=True)
class SignalGraph:
    """Rail- and substrate-stripped universal signal bipartite graph G_sig."""

    power_rails: frozenset[str]
    ground_rails: frozenset[str]
    known_refs: frozenset[str]
    known_nets: frozenset[str]
    ref_nets: dict[str, frozenset[str]]
    net_refs: dict[str, frozenset[str]]
    mutual_adj: dict[str, frozenset[str]]

    @property
    def rails(self) -> frozenset[str]:
        return self.power_rails | self.ground_rails

    def are_adjacent(self, u: str, v: str) -> bool:
        if u == v:
            return False
        if u in self.known_refs and v in self.known_refs:
            return bool(self.ref_nets.get(u, frozenset()) & self.ref_nets.get(v, frozenset())) or v in self.mutual_adj.get(u, frozenset())
        if (u in self.known_nets) != (v in self.known_nets):
            net, ref = (u, v) if u in self.known_nets else (v, u)
            return ref in self.known_refs and net in self.ref_nets.get(ref, frozenset())
        return u in self.known_nets and v in self.known_nets and bool(self.net_refs.get(u, frozenset()) & self.net_refs.get(v, frozenset()))

    def is_connected_subset(self, refs: Sequence[str]) -> bool:
        subset = {r for r in refs if r in self.known_refs}
        if len(subset) <= 1:
            return True
        start = next(iter(subset))
        seen, q = {start}, deque([start])
        while q:
            cur = q.popleft()
            nbrs = (set(self.mutual_adj.get(cur, ())) | {r for n in self.ref_nets.get(cur, ()) for r in self.net_refs.get(n, ())}) & subset
            for nxt in nbrs - seen:
                seen.add(nxt)
                q.append(nxt)
        return len(seen) == len(subset)


@dataclass(frozen=True)
class SemanticsAuditReport:
    """Two-tier audit summary: Tier-W warnings block --strict; Tier-I advisories are info-only."""

    fresh_count: int
    stale_count: int
    dangling_count: int
    diagnostics: tuple[Diagnostic, ...] = ()
    warning_count: int = 0
    advisory_count: int = 0

    @property
    def ok(self) -> bool:
        return not any(d.severity in ("warning", "error") for d in self.diagnostics)

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "fresh_count": self.fresh_count, "stale_count": self.stale_count, "dangling_count": self.dangling_count, "warning_count": self.warning_count, "advisory_count": self.advisory_count, "diagnostics": [d.to_dict() for d in self.diagnostics]}


def _expand(tokens: Sequence[Any]) -> list[str]:
    from .parser import _expand_bus_token
    return [x for t in tokens for x in (_expand_bus_token(str(t)) or [str(t)])]


def _is_seq(v: Any) -> bool:
    return isinstance(v, Sequence) and not isinstance(v, (str, bytes))


def compute_local_topo_hash(module: Module, device_refs: Sequence[str]) -> str:
    """Compatibility shim (v5.x): 12-char SHA-256 local connectivity fingerprint."""
    recs = [["D", d.ref, d.kind, d.variant, sorted(d.pins.items())] if r in module.devices and (d := module.devices[r]) else ["I", i.name, i.module_name, sorted(i.pin_bindings.items())] for r in sorted({str(x) for x in device_refs}) if r in module.devices or (r in module.instances and (i := module.instances[r]))]
    return hashlib.sha256(json.dumps(recs, separators=(",", ":"), sort_keys=True).encode()).hexdigest()[:12]


def build_signal_graph(module: Module) -> SignalGraph:
    """Build universal signal graph G_sig excluding rails and B/SUB/DNW/ISO pins."""
    power, ground = classify_rails(module)
    sr = (module.semantics or {}).get("rails") if isinstance(module.semantics, Mapping) else None
    if isinstance(sr, Mapping):
        if _is_seq(sr.get("power")) and sr["power"]:
            power = set(_expand(sr["power"]))
        if _is_seq(sr.get("ground")) and sr["ground"]:
            ground = set(_expand(sr["ground"]))
    all_rails, known_nets = power | ground, set(module.ports)
    ref_nets: dict[str, set[str]] = {}
    net_refs: dict[str, set[str]] = {}
    mutual: dict[str, set[str]] = {}

    for dev in module.devices.values():
        known_nets.update(dev.pins.values())
        if dev.kind == "mutual":
            for pk in ("l1", "l2", "L1", "L2"):
                if t := dev.params.get(pk):
                    mutual.setdefault(dev.ref, set()).add(str(t))
                    mutual.setdefault(str(t), set()).add(dev.ref)
            ref_nets[dev.ref] = set()
            continue
        sig = {n for p, n in dev.pins.items() if p.upper() not in _SUBSTRATE_PINS and n not in all_rails}
        ref_nets[dev.ref] = sig
        for n in sig:
            net_refs.setdefault(n, set()).add(dev.ref)
    for inst in module.instances.values():
        known_nets.update(inst.pin_bindings.values())
        skip_pins = _ALWAYS_SUBSTRATE_PINS if any(p.upper() == "A" for p in inst.pin_bindings) else _SUBSTRATE_PINS
        sig = {n for p, n in inst.pin_bindings.items() if p.upper() not in skip_pins and n not in all_rails}
        ref_nets[inst.name] = sig
        for n in sig:
            net_refs.setdefault(n, set()).add(inst.name)

    return SignalGraph(frozenset(power), frozenset(ground), frozenset(module.devices) | frozenset(module.instances), frozenset(known_nets), {k: frozenset(v) for k, v in ref_nets.items()}, {k: frozenset(v) for k, v in net_refs.items()}, {k: frozenset(v) for k, v in mutual.items()})


def normalize_semantics(module: Module) -> dict[str, Any]:
    """Lower compact v0.2 surface syntax and legacy v0.1 entries into canonical Mapping HIR."""
    sem = module.semantics
    if not isinstance(sem, Mapping) or not sem:
        return {}
    out: dict[str, Any] = {"schema": str(sem.get("schema") or SEMANTICS_SCHEMA)}
    if isinstance(rails := sem.get("rails"), Mapping):
        if r_out := {rk: _expand(rails[rk]) for rk in _RAIL_KEYS if _is_seq(rails.get(rk)) and rails[rk]}:
            out["rails"] = r_out
    if isinstance(blocks := sem.get("blocks"), Mapping):
        out["blocks"] = [{"id": str(k), "devices": _expand(v)} for k, v in blocks.items() if _is_seq(v)]
    elif _is_seq(blocks):
        out["blocks"] = [{**copy.deepcopy(dict(b)), "devices": _expand(b.get("devices") or ())} for b in blocks if isinstance(b, Mapping)]
    for sec, fk, ik in (("signal_paths", "path", "id"), ("matching", "devices", "")):
        if _is_seq(items := sem.get(sec)):
            norm = [{**copy.deepcopy(dict(x)), fk: _expand(x.get(fk) or ())} if isinstance(x, Mapping) else ({ik: f"path_{i}", fk: _expand(x)} if ik else {fk: _expand(x)}) for i, x in enumerate(items, 1) if isinstance(x, Mapping) or _is_seq(x)]
            if norm:
                out[sec] = norm
    if _is_seq(fbs := sem.get("feedback_nets")):
        norm_fb = [{"net": n} if isinstance(fb, str) else {**copy.deepcopy(dict(fb)), "net": n, **({"devices": _expand(fb["devices"])} if _is_seq(fb.get("devices")) else {})} for fb in fbs if isinstance(fb, (str, Mapping)) for n in (_expand([fb]) if isinstance(fb, str) else (_expand([fb["net"]]) if fb.get("net") else [""]))]
        if norm_fb:
            out["feedback_nets"] = norm_fb
    for sec, rk in (("motifs", "devices"), ("intent_notes", "refs")):
        if _is_seq(items := sem.get(sec)):
            norm = [{**copy.deepcopy(dict(it)), **({rk: _expand(it[rk])} if it.get(rk) else {})} for it in items if isinstance(it, Mapping)]
            if norm:
                out[sec] = norm
    return out


def _has_feedback_loop(module: Module, g: SignalGraph, net: str, branch_devs: Sequence[str], scc_cache: list[set[str]]) -> bool:
    if net in g.rails:
        return False
    if branch_devs and (endpoints := {n for d in branch_devs for n in g.ref_nets.get(d, ()) if n != net}):
        excluded, seen_n, q = set(branch_devs), {net}, deque([net])
        while q:
            for ref in g.net_refs.get(q.popleft(), ()):
                if ref not in excluded:
                    for nxt in g.ref_nets.get(ref, ()):
                        if nxt in endpoints:
                            return True
                        if nxt not in seen_n:
                            seen_n.add(nxt)
                            q.append(nxt)
        return False
    if not scc_cache:
        scc_cache.append(find_symmetry_safe_feedback_nets(module, detect_motifs(module), set(g.power_rails), set(g.ground_rails)))
    return net in scc_cache[0]


def _check_entry(module: Module, g: SignalGraph, section: str, idx: int, entry: Mapping[str, Any], scc_cache: list[set[str]], include_advisories: bool) -> tuple[bool, bool, bool, list[Diagnostic]]:
    loc, warns, infos = f"{module.name}.semantics.{section}[{idx}]", [], []
    dangling = stale = False
    if section in ("motifs", "blocks", "matching"):
        devs = [str(d) for d in (entry.get("devices") or ())]
        if missing := [d for d in devs if d not in g.known_refs]:
            dangling = True
            warns.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown device/instance ref(s): {missing}.", loc))
        if section == "motifs" and isinstance(entry.get("nets"), Mapping) and (bn := [str(n) for n in entry["nets"].values() if str(n) not in g.known_nets]):
            dangling = True
            warns.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown net ref(s): {bn}.", loc))
        if not missing and section == "blocks" and include_advisories and not g.is_connected_subset(devs):
            infos.append(Diagnostic("SEMANTICS_BLOCK_DISCONNECTED", "info", f"Block '{entry.get('id', idx)}' has disconnected devices in G_sig.", loc))
        if not missing and section == "matching" and len(devs) >= 2:
            kinds = {("dev", module.devices[r].kind) if r in module.devices else ("inst", module.instances[r].module_name) for r in devs}
            d_objs = [module.devices[r] for r in devs if r in module.devices]
            if len(kinds) > 1:
                stale = True
                warns.append(Diagnostic("SEMANTICS_MATCH_KIND_MISMATCH", "warning", f"Matching group {devs} mixes incompatible device/instance kinds.", loc))
            elif include_advisories and d_objs:
                from .fmt import parse_eng_number
                l_vals = {(f"{lv:.9g}" if (lv := parse_eng_number(rl)) is not None else rl) for d in d_objs if d.kind in ("nmos", "pmos") for rl in (d.params.get("L") or d.params.get("l") or "",)}
                if len({d.variant for d in d_objs}) > 1 or len(l_vals) > 1:
                    infos.append(Diagnostic("SEMANTICS_MATCH_PARAM_DIFF", "info", f"Matching group {devs} differs in variant or MOSFET L.", loc))
    elif section == "signal_paths":
        tokens = [str(t) for t in (entry.get("path") or ())]
        if missing := [t for t in tokens if t not in g.known_refs and t not in g.known_nets]:
            dangling = True
            warns.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown path token(s): {missing}.", loc))
        elif bad := next(((u, v) for u, v in zip(tokens, tokens[1:], strict=False) if not g.are_adjacent(u, v)), None):
            stale = True
            warns.append(Diagnostic("SEMANTICS_PATH_BROKEN", "warning", f"Broken signal-path hop '{bad[0]}' -> '{bad[1]}' in G_sig.", loc))
    elif section == "feedback_nets":
        net, devs = str(entry.get("net") or ""), [str(d) for d in (entry.get("devices") or ())]
        if not net or net not in g.known_nets:
            dangling = True
            warns.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown feedback net '{net}'.", loc))
        if md := [d for d in devs if d not in g.known_refs]:
            dangling = True
            warns.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown feedback device(s): {md}.", loc))
        if not dangling and include_advisories and not _has_feedback_loop(module, g, net, devs, scc_cache):
            infos.append(Diagnostic("SEMANTICS_FEEDBACK_OPEN_LOOP", "info", f"No cycle witness found for feedback net '{net}' in G_sig.", loc))
    elif section == "intent_notes" and (missing := [str(r) for r in (entry.get("refs") or ()) if str(r) not in g.known_refs and str(r) not in g.known_nets]):
        dangling = True
        warns.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown note ref(s): {missing}.", loc))
    return bool(warns), dangling, stale, warns + infos


def audit_semantics(module: Module, *, include_advisories: bool = True) -> SemanticsAuditReport:
    """Audit optional module.semantics via two-tier compile-time G_sig verification."""
    norm = normalize_semantics(module)
    if not norm:
        return SemanticsAuditReport(0, 0, 0, (), 0, 0)
    g, diags, scc_cache, fresh, stale, dangling = build_signal_graph(module), [], [], 0, 0, 0
    if (schema := str(norm.get("schema") or "")) and schema not in _KNOWN_SCHEMAS:
        diags.append(Diagnostic("SEMANTICS_SCHEMA_UNKNOWN", "warning", f"Unknown semantics schema '{schema}'.", f"{module.name}.semantics.schema"))
    if isinstance(rails := norm.get("rails"), Mapping):
        for n in sorted(set(rails.get("power") or ()) & set(rails.get("ground") or ())):
            diags.append(Diagnostic("SEMANTICS_RAIL_CONFLICT", "warning", f"Net '{n}' listed in both power and ground rails.", f"{module.name}.semantics.rails"))
        for rk in _RAIL_KEYS:
            for net in rails.get(rk) or ():
                if str(net) in g.known_nets:
                    fresh += 1
                else:
                    dangling += 1
                    diags.append(Diagnostic("SEMANTICS_DANGLING_REF", "warning", f"Unknown rail net '{net}' in rails.{rk}.", f"{module.name}.semantics.rails.{rk}"))
    for sec in _LIST_SECTIONS:
        for idx, it in enumerate(norm.get(sec) or ()):
            has_w, is_d, is_s, idgs = _check_entry(module, g, sec, idx, it, scc_cache, include_advisories)
            diags.extend(idgs)
            if has_w:
                dangling += int(is_d)
                stale += int(is_s and not is_d)
            else:
                fresh += 1
    return SemanticsAuditReport(fresh, stale, dangling, tuple(diags), sum(d.severity in ("warning", "error") for d in diags), sum(d.severity == "info" for d in diags))


def filter_fresh_semantics(module: Module) -> dict[str, Any]:
    """Return canonical Mapping-based HIR with only Tier-W invalid entries removed."""
    norm = normalize_semantics(module)
    if not norm:
        return {}
    g, out = build_signal_graph(module), {"schema": norm["schema"]}
    if isinstance(rails := norm.get("rails"), Mapping):
        bad = set(rails.get("power") or ()) & set(rails.get("ground") or ())
        if clean_r := {k: v for k in _RAIL_KEYS if (v := [n for n in rails.get(k, ()) if n in g.known_nets and n not in bad])}:
            out["rails"] = clean_r
    for sec in _LIST_SECTIONS:
        if kept := [copy.deepcopy(it) for idx, it in enumerate(norm.get(sec) or ()) if not _check_entry(module, g, sec, idx, it, [], False)[0]]:
            out[sec] = kept
    return out if len(out) > 1 else {}


def synthesize_semantics(module: Module) -> dict[str, Any]:
    """Fuse live rails/motifs, constraints.match, legacy hints.flow & verified inline semantics."""
    out: dict[str, Any] = copy.deepcopy(filter_fresh_semantics(module)) or {"schema": SEMANTICS_SCHEMA}
    power, ground = classify_rails(module)
    r_obj = {**dict(out.get("rails") or {}), **({"power": sorted(set((out.get("rails") or {}).get("power") or ()) | power)} if power else {}), **({"ground": sorted(set((out.get("rails") or {}).get("ground") or ()) | ground)} if ground else {})}
    if r_obj:
        out["rails"] = r_obj
    if not out.get("motifs") and (lm := [{"id": f"{m.kind}_{i}", "kind": m.kind, "devices": list(m.devices), "nets": dict(m.nets)} for i, m in enumerate(detect_motifs(module), 1)]):
        out["motifs"] = lm
    if _is_seq(cm := (module.constraints or {}).get("match")):
        m_list = list(out.get("matching") or ())
        seen_m = {tuple(g.get("devices") or ()) for g in m_list if isinstance(g, Mapping)}
        m_list.extend({"devices": list(k)} for g in cm if _is_seq(g) and (k := tuple(_expand(g))) not in seen_m and not seen_m.add(k))
        if m_list:
            out["matching"] = m_list
    if _is_seq(hf := (module.hints or {}).get("flow")) and not out.get("signal_paths"):
        out["signal_paths"] = [{"id": f"hint_flow_{i}", "path": _expand(p)} for i, p in enumerate(hf, 1) if _is_seq(p)]
    return out


def strip_semantics(module_or_dict: Module | Mapping[str, Any]) -> Module | dict[str, Any]:
    """Strip optional semantics cleanly to fall back to the SPICE-equivalent electrical baseline."""
    if isinstance(module_or_dict, Module):
        return replace(module_or_dict, semantics={})
    out = dict(module_or_dict)
    out.pop("semantics", None)
    return out


def seed_semantics_from_motifs(module: Module, *, merge: bool = True, include_motifs: bool = False) -> dict[str, Any]:
    """Seed zero-hash minimal semantics skeleton; deterministic motifs stay live unless include_motifs=True."""
    out: dict[str, Any] = copy.deepcopy(dict(module.semantics)) if (merge and isinstance(module.semantics, Mapping)) else {}
    out["schema"] = SEMANTICS_SCHEMA
    power, ground = classify_rails(module)
    ex_r = out.get("rails") if isinstance(out.get("rails"), Mapping) else {}
    if rails := {k: v for k, v in (("power", sorted(power | set(ex_r.get("power") or ()))), ("ground", sorted(ground | set(ex_r.get("ground") or ()))), ("mid", sorted(set(ex_r.get("mid") or ())))) if v}:
        out["rails"] = rails
    if include_motifs:
        det = [{"id": f"{m.kind}_{i}", "kind": m.kind, "devices": list(m.devices), "nets": dict(m.nets)} for i, m in enumerate(detect_motifs(module), 1)]
        kept = [it for it in (out.get("motifs") or ()) if isinstance(it, Mapping) and it.get("source") != "deterministic"]
        if det or kept:
            out["motifs"] = det + kept
    return out


def render_semantics_summary(module: Module, *, include_stale: bool = False, include_live_motifs: bool = True) -> str:
    """Render a compact token-efficient YAML-like summary block for focal LLM context."""
    sem = normalize_semantics(module) if include_stale else (synthesize_semantics(module) if include_live_motifs else filter_fresh_semantics(module))
    if not sem or (len(sem) == 1 and "schema" in sem):
        return f"module: {module.name}\nsemantics: none\n"
    lines = [f"module: {module.name}"]
    if isinstance(rails := sem.get("rails"), Mapping) and any(rails.get(k) for k in _RAIL_KEYS):
        r_parts = [f"{k}=[{', '.join(map(str, rails[k]))}]" for k in _RAIL_KEYS if rails.get(k)]
        lines.append(f"rails: {{{', '.join(r_parts)}}}")
    if sem.get("motifs"):
        lines.append("motifs:")
        for m in sem["motifs"]:
            nets = ", ".join(f"{k}={v}" for k, v in (m.get("nets") or {}).items())
            lines.append(f"  - {m.get('kind', 'motif')}({', '.join(map(str, m.get('devices') or ()))})" + (f" | {nets}" if nets else ""))
    if sem.get("blocks"):
        lines.append("blocks:")
        for b in sem["blocks"]:
            lines.append(f"  - {b.get('id', 'blk')}: [{', '.join(map(str, b.get('devices') or ()))}]")
    if sem.get("signal_paths") or sem.get("feedback_nets"):
        lines.append("flows:")
        for sp in sem.get("signal_paths") or ():
            lines.append(f"  - signal: {' -> '.join(map(str, sp.get('path') or ()))}")
        for fb in sem.get("feedback_nets") or ():
            f_devs = fb.get("devices") or ()
            lines.append(f"  - feedback: {fb.get('net', '')}" + (f" via [{', '.join(map(str, f_devs))}]" if f_devs else ""))
    if sem.get("matching"):
        lines.append("matching:")
        for grp in sem["matching"]:
            lines.append(f"  - [{', '.join(map(str, grp.get('devices') or ()))}]")
    if sem.get("intent_notes"):
        lines.append("intent_notes:")
        for n in sem["intent_notes"]:
            n_refs = n.get("refs") or ()
            lines.append(f'  - "{n.get("text", "")}"' + (f" [refs: {', '.join(map(str, n_refs))}]" if n_refs else ""))
    return "\n".join(lines) + "\n"
