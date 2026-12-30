"""Tests for hierarchical Merkle-pruned SVS (src/cktir/svs.py)."""
from __future__ import annotations

import copy
import time
from pathlib import Path
from typing import Any

from cktir.import_spice import import_spice_text
from cktir.model import Design, Module, Port
from cktir.parser import load_design, parse_design_dict
from cktir.svs import check_svs, flatten_design

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PLL_FIXTURE = _REPO_ROOT / "benchmarks" / "spice_vs_cktir" / "fixtures" / "serdes_sky130" / "pll_top_r6_v4p2_saff_full.spice"


def _build_design_from_modules(mod_docs: dict[str, dict[str, Any]], root_name: str) -> Design:
    parsed: dict[str, Module] = {}
    for mname, doc in mod_docs.items():
        d = parse_design_dict(doc, resolve_imports=False)
        parsed[mname] = d.root
    for mod in list(parsed.values()):
        for inst in mod.instances.values():
            if inst.module_name not in parsed:
                stub_ports = {pk: Port(name=pk, direction="inout") for pk in inst.pin_bindings}
                parsed[inst.module_name] = Module(name=inst.module_name, kind="blackbox", ports=stub_ports)
    return Design(root=parsed[root_name], modules=parsed, diagnostics=[])


def test_pll_clock_frontend_r6_saff_hierarchical_svs_fast() -> None:
    """pll_clock_frontend_r6_saff (1,556 flat devices) completes in < 100 ms for identical and 1-device-mutated."""
    spice_text = _PLL_FIXTURE.read_text(encoding="utf-8")
    mod_docs = import_spice_text(spice_text)
    design_a = _build_design_from_modules(mod_docs, "pll_clock_frontend_r6_saff")

    # Sanity check: full flattening produces > 1000 devices
    flat_devs, _ = flatten_design(design_a)
    assert len(flat_devs) >= 1000

    # 1) Identical comparison with hierarchical_prune=True must finish in < 100 ms
    t0 = time.perf_counter()
    res_eq = check_svs(design_a, design_a, hierarchical_prune=True)
    elapsed_eq_ms = (time.perf_counter() - t0) * 1000.0
    assert res_eq.equivalent is True
    assert elapsed_eq_ms < 100.0, f"Identical hierarchical SVS took {elapsed_eq_ms:.1f} ms (>= 100 ms)"

    # 2) 1-device mutation in root module must be caught in < 100 ms
    mut_docs = copy.deepcopy(mod_docs)
    root_devs = mut_docs["pll_clock_frontend_r6_saff"]["devices"]
    first_ref = next(iter(root_devs))
    orig_line = root_devs[first_ref]
    root_devs[first_ref] = orig_line.replace("{cclk}", "999f") if "{cclk}" in orig_line else orig_line + " m=2"
    design_b = _build_design_from_modules(mut_docs, "pll_clock_frontend_r6_saff")

    t1 = time.perf_counter()
    res_neq = check_svs(design_a, design_b, hierarchical_prune=True)
    elapsed_neq_ms = (time.perf_counter() - t1) * 1000.0
    assert res_neq.equivalent is False
    assert elapsed_neq_ms < 100.0, f"Mutated hierarchical SVS took {elapsed_neq_ms:.1f} ms (>= 100 ms)"


def test_parent_pin_swap_on_identical_child_module_is_caught() -> None:
    """Swapping parent instance pin bindings on an identical opaque child module MUST return equivalent=False."""
    child_doc = {
        "$schema": "cktir/v0.2",
        "module": "inv_sub",
        "kind": "module",
        "ports": {"IN": "in signal", "OUT": "out signal", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "MP1": "pmos.svt (OUT IN VDD B=VDD) w=4u l=180n",
            "MN1": "nmos.svt (OUT IN VSS B=VSS) w=2u l=180n",
        },
    }
    parent_a = {
        "$schema": "cktir/v0.2",
        "module": "buf_top",
        "kind": "module",
        "ports": {"A": "in signal", "Y": "out signal", "VDD": "inout power", "VSS": "inout power"},
        "instances": {
            "X1": "inv_sub (IN=A OUT=MID VDD=VDD VSS=VSS)",
            "X2": "inv_sub (IN=MID OUT=Y VDD=VDD VSS=VSS)",
        },
    }
    parent_swapped = copy.deepcopy(parent_a)
    parent_swapped["instances"]["X2"] = "inv_sub (IN=Y OUT=MID VDD=VDD VSS=VSS)"

    da = _build_design_from_modules({"inv_sub": child_doc, "buf_top": parent_a}, "buf_top")
    db = _build_design_from_modules({"inv_sub": child_doc, "buf_top": parent_swapped}, "buf_top")

    assert check_svs(da, da, hierarchical_prune=True).equivalent is True
    assert check_svs(da, db, hierarchical_prune=True).equivalent is False
    assert check_svs(da, db, hierarchical_prune=False).equivalent is False


def test_parity_with_full_flatten_across_builtin_circuits() -> None:
    """100% equivalence parity between hierarchical_prune=True and False across all >= 22 built-in circuits."""
    circuit_paths = sorted(
        list((_REPO_ROOT / "benchmarks" / "analog_ip").glob("*.ckt.json"))
        + list((_REPO_ROOT / "benchmarks" / "sar_adc").glob("*.ckt.json"))
    )
    assert len(circuit_paths) >= 22

    checked = 0
    for path in circuit_paths:
        design = load_design(path)
        if not design.ok:
            continue
        res_pruned = check_svs(design, design, hierarchical_prune=True)
        res_flat = check_svs(design, design, hierarchical_prune=False)
        assert res_pruned.equivalent == res_flat.equivalent is True, f"Parity failed on {path.name}"
        checked += 1

    assert checked >= 22


def test_compute_design_merkle_hashes_matches_index_and_prunes_unreachable() -> None:
    """compute_design_merkle_hashes must match build_design_index on reachable modules and skip unreachable ones."""
    from cktir.index import build_design_index, compute_design_merkle_hashes

    spice_text = _PLL_FIXTURE.read_text(encoding="utf-8")
    mod_docs = import_spice_text(spice_text)
    design = _build_design_from_modules(mod_docs, "pll_clock_frontend_r6_saff")

    full_hashes = {e.name: e.merkle_hash for e in build_design_index(design)}
    pruned_hashes = compute_design_merkle_hashes(design)
    assert pruned_hashes
    assert len(pruned_hashes) < len(full_hashes)
    for name, digest in pruned_hashes.items():
        assert digest == full_hashes[name]
