"""Lossless flat-to-hierarchical IR refactoring with 1-WL deduplication and SVS proof."""
from __future__ import annotations

import copy
from collections import Counter, defaultdict

from .expr import resolve_module_params
from .hierarchy_types import HierarchyGroup, HierarchyPlan, HierarchyRefactorResult
from .model import Design, Device, Instance, Module, Port
from .motifs import classify_rails, detect_motifs
from .svs import (
    FlatDevice,
    _BipartiteGraph,
    _build_bipartite,
    _device_param_signature,
    _ir_search,
    _refine_colors,
    check_svs,
)

_GATE_PINS = frozenset({"G", "CP", "CN"})
_OUT_PINS = frozenset({"D", "C", "OUT", "Y", "Q"})


def _pins_with_bulk(dev: Device) -> dict[str, str]:
    pins = dict(dev.pins)
    if dev.kind in ("nmos", "pmos") and "B" not in pins and "SUB" not in pins:
        pins["B"] = "VSS" if dev.kind == "nmos" else "VDD"
    return pins


def _derive_boundary_ports(
    parent: Module, group: HierarchyGroup, power_rails: set[str], ground_rails: set[str],
) -> tuple[tuple[str, ...], list[str]]:
    gset, all_rails = set(group.devices), power_rails | ground_rails
    gnets: set[str] = set()
    gate_nets: set[str] = set()
    out_nets: set[str] = set()
    for ref in group.devices:
        dev = parent.devices[ref]
        pins = _pins_with_bulk(dev)
        gnets.update(pins.values())
        for pn, net in pins.items():
            pu = pn.upper()
            if pu in _GATE_PINS or (dev.kind in ("npn", "pnp") and pu == "B"):
                gate_nets.add(net)
            elif pu in _OUT_PINS:
                out_nets.add(net)
    outside: set[str] = set(parent.ports.keys())
    for ref, dev in parent.devices.items():
        if ref not in gset:
            outside.update(_pins_with_bulk(dev).values())
    for inst in parent.instances.values():
        outside.update(inst.pin_bindings.values())
    boundary = gnets & outside
    diags, ordered, seen = [], [], set()
    for p in group.port_order:
        if p in boundary and p not in seen:
            ordered.append(p)
            seen.add(p)
        elif p not in boundary:
            diags.append(f"Group '{group.name}' port_order entry '{p}' is not a boundary port.")
    rem = boundary - seen
    ins = sorted(n for n in rem if n not in all_rails and ((n in gate_nets and n not in out_nets) or (n in parent.ports and parent.ports[n].direction == "in")))
    seen.update(ins)
    rem -= seen
    outs = sorted(n for n in rem if n not in all_rails and (n in out_nets or (n in parent.ports and parent.ports[n].direction == "out")))
    seen.update(outs)
    rem -= seen
    ordered.extend(ins + outs + sorted(n for n in rem if n not in all_rails) + sorted(n for n in rem if n in power_rails) + sorted(n for n in rem if n in ground_rails))
    return tuple(ordered), diags


def _subgraph_sig(
    parent: Module, devices: tuple[str, ...], boundary: tuple[str, ...], scope: dict[str, float],
) -> tuple[tuple[object, ...], _BipartiteGraph, dict[str, int], dict[str, int]]:
    fdevs = [
        FlatDevice(ref, parent.devices[ref].kind, _pins_with_bulk(parent.devices[ref]), _device_param_signature(parent.devices[ref], scope) + (("__variant__", parent.devices[ref].variant),))
        for ref in sorted(devices)
    ]
    g = _build_bipartite(fdevs, set(boundary), allow_port_rename=True)
    dc, nc = _refine_colors(g, g.init_dev_colors, g.init_net_colors)
    key = (len(fdevs), len(boundary), tuple(sorted(Counter(dc.values()).items())), tuple(sorted(Counter(nc.values()).items())))
    return key, g, dc, nc


def _match_ports(
    rep: tuple[_BipartiteGraph, dict[str, int], dict[str, int], tuple[str, ...]],
    cand: tuple[_BipartiteGraph, dict[str, int], dict[str, int], tuple[str, ...]],
) -> dict[str, str] | None:
    rg, rdc, rnc, rports = rep
    cg, cdc, cnc, cports = cand
    pmap, exceeded = _ir_search(rg, cg, rdc, rnc, cdc, cnc, max_depth=64)
    if pmap is None or exceeded or set(pmap.values()) != set(cports):
        return None
    return {rp: pmap[rp] for rp in rports}


def extract_hierarchy(
    design: Design, plan: HierarchyPlan, *, verify_svs: bool = True,
) -> HierarchyRefactorResult:
    """Losslessly extract functional device groups into deduplicated child modules with SVS proof."""
    work = copy.deepcopy(design)
    if work.root.name in work.modules:
        work.modules[work.root.name] = work.root
    parent = work.root if plan.root_module == work.root.name else work.modules.get(plan.root_module)
    if parent is None:
        raise ValueError(f"Root module '{plan.root_module}' not found in Design.")
    for grp in plan.groups:
        missing = [r for r in grp.devices if r not in parent.devices]
        if missing:
            raise ValueError(f"Group '{grp.name}' references unknown device(s): {missing}.")
        inst_name = grp.instance_name or grp.name
        if inst_name in parent.instances:
            raise ValueError(f"Instance name '{inst_name}' already exists in '{parent.name}'.")

    power_rails, ground_rails = classify_rails(parent)
    all_rails, scope = power_rails | ground_rails, resolve_module_params(parent)
    reps_by_key: dict[tuple[object, ...], list[tuple[str, _BipartiteGraph, dict[str, int], dict[str, int], tuple[str, ...]]]] = defaultdict(list)
    reps_by_type: dict[str, tuple[tuple[object, ...], _BipartiteGraph, dict[str, int], dict[str, int], tuple[str, ...]]] = {}
    extracted: list[str] = []
    insts_by_type: dict[str, list[str]] = defaultdict(list)
    new_insts: list[Instance] = []
    grouped: set[str] = set()
    diags: list[str] = []

    for grp in plan.groups:
        inst_name = grp.instance_name or grp.name
        ports, gdiags = _derive_boundary_ports(parent, grp, power_rails, ground_rails)
        diags.extend(gdiags)
        key, graph, dc, nc = _subgraph_sig(parent, grp.devices, ports, scope)
        matched_mod: str | None = None
        bindings: dict[str, str] | None = None

        if grp.module_type and grp.module_type in reps_by_type:
            rkey, rg, rdc, rnc, rports = reps_by_type[grp.module_type]
            if rkey != key:
                raise ValueError(f"Group '{grp.name}' is not isomorphic to explicit module_type '{grp.module_type}'.")
            bindings = _match_ports((rg, rdc, rnc, rports), (graph, dc, nc, ports))
            if bindings is None:
                raise ValueError(f"Group '{grp.name}' failed port alignment for module_type '{grp.module_type}'.")
            matched_mod = grp.module_type
        elif plan.deduplicate_isomorphic and not grp.module_type:
            for rname, rg, rdc, rnc, rports in reps_by_key.get(key, ()):
                bindings = _match_ports((rg, rdc, rnc, rports), (graph, dc, nc, ports))
                if bindings is not None:
                    matched_mod = rname
                    break

        if matched_mod is None:
            mod_name = grp.module_type or grp.name
            if mod_name in work.modules:
                raise ValueError(f"Target child module '{mod_name}' already exists in Design.")
            cports = {p: Port(p, parent.ports[p].direction if p in parent.ports else "inout", "power" if p in all_rails else "signal") for p in ports}
            work.modules[mod_name] = Module(name=mod_name, kind="module", ports=cports, devices={r: copy.deepcopy(parent.devices[r]) for r in grp.devices})
            extracted.append(mod_name)
            reps_by_key[key].append((mod_name, graph, dc, nc, ports))
            if grp.module_type:
                reps_by_type[grp.module_type] = (key, graph, dc, nc, ports)
            matched_mod, bindings = mod_name, {p: p for p in ports}

        new_insts.append(Instance(name=inst_name, module_name=matched_mod, pin_bindings=bindings or {}))
        insts_by_type[matched_mod].append(inst_name)
        grouped.update(grp.devices)

    for ref in grouped:
        del parent.devices[ref]
    for inst in new_insts:
        parent.instances[inst.name] = inst

    svs_ok, svs_summary = False, "SKIPPED"
    if verify_svs:
        svs_res = check_svs(design, work, allow_port_rename=False)
        svs_ok, svs_summary = svs_res.equivalent, svs_res.summary
        if not svs_ok:
            raise ValueError(f"Hierarchy refactor failed SVS: {svs_res.summary}; mismatches={svs_res.mismatches}")

    dedup = {m: tuple(v) for m, v in insts_by_type.items() if len(v) >= 2}
    return HierarchyRefactorResult(work, tuple(extracted), dedup, svs_ok, svs_summary, tuple(diags))


def suggest_hierarchy_plan(
    design: Design, *, target_max_devices: int = 24, min_group_size: int = 2,
) -> HierarchyPlan:
    """Propose a valid HierarchyPlan by clustering non-rail motif components and detecting repeats."""
    mod = design.root
    if len(mod.devices) < min_group_size:
        return HierarchyPlan(root_module=mod.name, groups=(), deduplicate_isomorphic=True)
    power_rails, ground_rails = classify_rails(mod)
    all_rails, refs = power_rails | ground_rails, sorted(mod.devices)
    uf = {r: r for r in refs}

    def _find(x: str) -> str:
        while uf[x] != x:
            uf[x] = uf[uf[x]]
            x = uf[x]
        return x

    def _union(a: str, b: str) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            uf[max(ra, rb)] = min(ra, rb)

    for motif in detect_motifs(mod):
        mrefs = [r for r in motif.devices if r in uf]
        for r in mrefs[1:]:
            _union(mrefs[0], r)
    net_to_refs: dict[str, list[str]] = defaultdict(list)
    for ref in refs:
        for net in set(mod.devices[ref].pins.values()):
            if net not in all_rails:
                net_to_refs[net].append(ref)
    for nrefs in net_to_refs.values():
        if 2 <= len(nrefs) <= 16:
            for r in nrefs[1:]:
                _union(nrefs[0], r)

    comps: dict[str, list[str]] = defaultdict(list)
    for r in refs:
        comps[_find(r)].append(r)
    clusters: list[tuple[str, ...]] = []
    for members in sorted(comps.values(), key=lambda c: c[0]):
        for i in range(0, len(members), target_max_devices):
            chunk = members[i : i + target_max_devices]
            if len(chunk) >= min_group_size:
                clusters.append(tuple(chunk))
    if not clusters:
        return HierarchyPlan(root_module=mod.name, groups=(), deduplicate_isomorphic=True)

    scope = resolve_module_params(mod)
    sig_groups: dict[int, list[int]] = defaultdict(list)
    reps: list[tuple[tuple[object, ...], _BipartiteGraph, dict[str, int], dict[str, int], tuple[str, ...]]] = []
    for idx, devs in enumerate(clusters):
        ports, _ = _derive_boundary_ports(mod, HierarchyGroup(f"g{idx}", None, devs), power_rails, ground_rails)
        key, graph, dc, nc = _subgraph_sig(mod, devs, ports, scope)
        found = next((rid for rid, (rk, rg, rdc, rnc, rp) in enumerate(reps) if rk == key and _match_ports((rg, rdc, rnc, rp), (graph, dc, nc, ports)) is not None), -1)
        if found < 0:
            found = len(reps)
            reps.append((key, graph, dc, nc, ports))
        sig_groups[found].append(idx)

    cell_i, blk_i, type_by_idx = 0, 0, {}
    for idxs in sig_groups.values():
        if len(idxs) >= 2:
            for i in idxs:
                type_by_idx[i] = f"cell_{cell_i}"
            cell_i += 1
        else:
            type_by_idx[idxs[0]] = f"blk_{blk_i}"
            blk_i += 1
    groups = tuple(HierarchyGroup(f"grp_{i}", type_by_idx[i], devs, f"X{type_by_idx[i]}_{i}") for i, devs in enumerate(clusters))
    return HierarchyPlan(root_module=mod.name, groups=groups, deduplicate_isomorphic=True)
