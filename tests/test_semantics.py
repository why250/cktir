"""Unit, graph-audit, HIR-lowering, refactor, SVS invariance, CLI, and MCP tests for cktir semantics v0.2."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from cktir import (
    SEMANTICS_SCHEMA,
    audit_semantics,
    build_signal_graph,
    check_svs,
    compute_local_topo_hash,
    emit_netlist,
    filter_fresh_semantics,
    format_ckt_dict,
    handle_jsonrpc_request,
    load_design,
    normalize_semantics,
    parse_design_dict,
    rename_net,
    render_semantics_summary,
    seed_semantics_from_motifs,
    strip_semantics,
    synthesize_semantics,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_raw(rel_path: str) -> dict:
    return json.loads((REPO_ROOT / rel_path).read_text(encoding="utf-8"))


def test_backward_compat_no_semantics_omitted_in_fmt() -> None:
    raw = _load_raw("examples/diff_stage.ckt.json")
    assert "semantics" not in raw
    design = parse_design_dict(raw)
    assert design.ok and design.root.semantics == {}
    report = audit_semantics(design.root)
    assert report.ok and report.fresh_count == 0 and report.stale_count == 0 and report.dangling_count == 0
    assert filter_fresh_semantics(design.root) == {}
    assert "semantics: none" in render_semantics_summary(design.root, include_live_motifs=False)
    assert "motifs:" in render_semantics_summary(design.root, include_live_motifs=True)
    assert "semantics" not in format_ckt_dict({**raw, "semantics": {}}, normalize_numbers=False)


def test_invalid_semantics_type_warns_without_failing_parse() -> None:
    raw = _load_raw("examples/diff_stage.ckt.json")
    raw["semantics"] = ["not", "a", "dict"]
    design = parse_design_dict(raw)
    assert design.ok
    assert any(d.code == "INVALID_SEMANTICS_TYPE" and d.severity == "warning" for d in design.diagnostics)


@pytest.mark.parametrize(
    "rel_path",
    [
        "examples/diff_stage.ckt.json",
        "benchmarks/analog_ip/10_strongarm_comparator.ckt.json",
        "benchmarks/sar_adc/sar_adc_top.ckt.json",
        "examples/cross_eda_migration_showcase/fixtures/tb_serdes_tcoil_ctle_ac.ckt.json",
    ],
)
def test_svs_and_netlist_invariance_seed_strip(rel_path: str) -> None:
    src_path = REPO_ROOT / rel_path
    base_design = load_design(src_path)
    assert base_design.ok

    raw = json.loads(src_path.read_text(encoding="utf-8"))
    seeded_sem = seed_semantics_from_motifs(base_design.root)
    assert seeded_sem["schema"] == SEMANTICS_SCHEMA
    assert "topo_hash" not in json.dumps(seeded_sem)
    assert "motifs" not in seeded_sem  # deterministic motifs stay live by default

    enriched_design = parse_design_dict({**raw, "semantics": seeded_sem}, source_path=src_path, resolve_imports=True)
    assert enriched_design.ok
    assert emit_netlist(base_design) == emit_netlist(enriched_design)

    stripped_raw = strip_semantics({**raw, "semantics": seeded_sem})
    assert "semantics" not in stripped_raw
    stripped_design = parse_design_dict(stripped_raw, source_path=src_path, resolve_imports=True)
    assert check_svs(base_design, stripped_design).equivalent
    assert strip_semantics(enriched_design.root).semantics == {}


def test_surface_v02_lowering_to_canonical_mapping_hir_and_bus_slices() -> None:
    raw = {
        "cktir": "0.2",
        "module": "BUS_AMP",
        "ports": {"VIN": "in", "VOUT": "out", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "C<0:3>": "cap (VIN N<0:3>) 10f",
            "R1": "res (N0 VOUT) 1k",
        },
        "semantics": {
            "blocks": {"cap_bank": ["C<0:3>"]},
            "signal_paths": [["VIN", "C0", "N0", "R1", "VOUT"]],
            "feedback_nets": ["VOUT"],
            "intent_notes": [{"refs": ["C<0:1>"], "text": "Matched bank slice."}],
        },
    }
    mod = parse_design_dict(raw).root
    norm = normalize_semantics(mod)
    assert norm["blocks"] == [{"id": "cap_bank", "devices": ["C0", "C1", "C2", "C3"]}]
    assert norm["signal_paths"] == [{"id": "path_1", "path": ["VIN", "C0", "N0", "R1", "VOUT"]}]
    assert norm["feedback_nets"] == [{"net": "VOUT"}]
    assert norm["intent_notes"][0]["refs"] == ["C0", "C1"]
    fresh = filter_fresh_semantics(mod)
    assert isinstance(fresh["blocks"][0], dict)
    assert isinstance(fresh["signal_paths"][0], dict)
    assert isinstance(fresh["feedback_nets"][0], dict)


def test_graph_audit_tier_w_broken_path_dangling_and_rail_conflict() -> None:
    raw = _load_raw("examples/diff_stage.ckt.json")
    raw["semantics"] = {
        "rails": {"power": ["VDD"], "ground": ["VDD", "GHOST_RAIL"]},
        "signal_paths": [["INP", "C1"]],  # non-adjacent hop
        "blocks": {"bad_blk": ["NO_SUCH_DEV"]},
    }
    mod = parse_design_dict(raw).root
    rep = audit_semantics(mod)
    codes = {d.code for d in rep.diagnostics}
    assert not rep.ok
    assert "SEMANTICS_RAIL_CONFLICT" in codes
    assert "SEMANTICS_DANGLING_REF" in codes
    assert "SEMANTICS_PATH_BROKEN" in codes
    assert rep.warning_count >= 4
    fresh = filter_fresh_semantics(mod)
    assert "signal_paths" not in fresh
    assert "blocks" not in fresh


def test_graph_audit_matching_tier_w_vs_tier_i() -> None:
    raw = {
        "cktir": "0.2",
        "module": "MATCH_TEST",
        "ports": {"IN": "in", "OUT": "out", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "M1": "nmos (OUT IN VSS B=VSS) W=2u L=180n",
            "M2": "nmos (OUT IN VSS B=VSS) W=2u L=360n",
            "M3": "pmos (OUT IN VDD B=VDD) W=4u L=180n",
        },
        "semantics": {"matching": [["M1", "M2"]]},
    }
    mod_l = parse_design_dict(raw).root
    rep_l = audit_semantics(mod_l)
    assert rep_l.ok and rep_l.warning_count == 0 and rep_l.advisory_count == 1
    assert rep_l.diagnostics[0].code == "SEMANTICS_MATCH_PARAM_DIFF"
    assert rep_l.diagnostics[0].severity == "info"
    assert filter_fresh_semantics(mod_l).get("matching") == [{"devices": ["M1", "M2"]}]

    raw_bad = copy.deepcopy(raw)
    raw_bad["semantics"] = {"matching": [["M1", "M3"]]}
    rep_bad = audit_semantics(parse_design_dict(raw_bad).root)
    assert not rep_bad.ok and any(d.code == "SEMANTICS_MATCH_KIND_MISMATCH" for d in rep_bad.diagnostics)
    assert "matching" not in filter_fresh_semantics(parse_design_dict(raw_bad).root)


def test_graph_audit_substrate_stripping_and_disconnected_block_tier_i() -> None:
    raw = {
        "cktir": "0.2",
        "module": "DIFF_LOADS",
        "ports": {"VP": "in", "VN": "in", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "M1": "nmos (N1 VP VSS B=VSS) W=2u L=180n",
            "M2": "nmos (N2 VN VSS B=VSS) W=2u L=180n",
            "R1": "res (N1 VDD SUB=VSS) 1k",
            "R2": "res (N2 VDD SUB=VSS) 1k",
        },
        "semantics": {
            "blocks": {"diff_loads": ["R1", "R2"]},
            "signal_paths": [["M1", "M2"]],  # only share VSS/B, NOT a signal net
        },
    }
    mod = parse_design_dict(raw).root
    g = build_signal_graph(mod)
    assert not g.are_adjacent("M1", "M2")
    assert not g.is_connected_subset(["R1", "R2"])
    rep = audit_semantics(mod)
    codes = {d.code: d.severity for d in rep.diagnostics}
    assert codes["SEMANTICS_PATH_BROKEN"] == "warning"
    assert codes["SEMANTICS_BLOCK_DISCONNECTED"] == "info"
    # Tier-I disconnected block MUST be preserved by filter_fresh_semantics
    assert filter_fresh_semantics(mod).get("blocks") == [{"id": "diff_loads", "devices": ["R1", "R2"]}]


def test_signal_graph_mutual_inductor_coupling_edges() -> None:
    raw = {
        "cktir": "0.2",
        "module": "TCOIL",
        "ports": {"IN": "in", "MID": "inout", "OUT": "out", "VSS": "inout power"},
        "devices": {
            "L1": "ind (IN MID) 1n",
            "L2": "ind (MID OUT) 1n",
            "K1": "mutual () l1=L1 l2=L2 k=0.4",
        },
        "semantics": {"signal_paths": [["L1", "K1", "L2"]]},
    }
    mod = parse_design_dict(raw).root
    g = build_signal_graph(mod)
    assert g.are_adjacent("L1", "K1") and g.are_adjacent("K1", "L2")
    rep = audit_semantics(mod)
    assert rep.ok and rep.warning_count == 0


def test_feedback_loop_witness_open_vs_miller_closed() -> None:
    raw = {
        "cktir": "0.2",
        "module": "MILLER_LOOP",
        "ports": {"VIN": "in", "VOUT": "out", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "M1": "nmos (N1 VIN VSS B=VSS) W=4u L=180n",
            "R1": "res (VDD N1) 10k",
            "M2": "pmos (VOUT N1 VDD B=VDD) W=8u L=180n",
            "CC": "cap (N1 VOUT) 1p",
        },
        "semantics": {
            "feedback_nets": [{"net": "VOUT", "devices": ["CC"]}],
        },
    }
    mod = parse_design_dict(raw).root
    rep_closed = audit_semantics(mod)
    assert rep_closed.ok and rep_closed.advisory_count == 0

    raw_open = copy.deepcopy(raw)
    raw_open["devices"]["RL"] = "res (VOUT N_ISO) 1k"
    raw_open["semantics"] = {"feedback_nets": [{"net": "N_ISO", "devices": ["RL"]}]}
    rep_open = audit_semantics(parse_design_dict(raw_open).root)
    assert rep_open.ok  # Tier-I advisory never fails ok
    assert any(d.code == "SEMANTICS_FEEDBACK_OPEN_LOOP" and d.severity == "info" for d in rep_open.diagnostics)


def test_synthesize_semantics_fuses_constraints_and_hints() -> None:
    raw = {
        "cktir": "0.2",
        "module": "FUSED_AMP",
        "ports": {"VIN": "in", "VOUT": "out", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "M1": "nmos (N1 VIN VSS B=VSS) W=2u L=180n",
            "M2": "nmos (N1 VIN VSS B=VSS) W=2u L=180n",
            "R1": "res (VDD N1) 1k",
        },
        "constraints": {"match": [["M1", "M2"]]},
        "hints": {"flow": [["VIN", "M1", "N1"]]},
    }
    mod = parse_design_dict(raw).root
    syn = synthesize_semantics(mod)
    assert syn["rails"]["power"] == ["VDD"]
    assert syn["matching"] == [{"devices": ["M1", "M2"]}]
    assert syn["signal_paths"] == [{"id": "hint_flow_1", "path": ["VIN", "M1", "N1"]}]


def test_rename_net_updates_semantics_references(tmp_path: Path) -> None:
    src = tmp_path / "amp.ckt.json"
    raw = {
        "cktir": "0.2",
        "module": "REN_AMP",
        "ports": {"VIN": "in", "VOUT": "out", "VDD": "inout power", "VSS": "inout power"},
        "devices": {"R1": "res (VIN OLD_N) 1k", "R2": "res (OLD_N VOUT) 1k"},
        "semantics": {
            "rails": {"mid": ["OLD_N"]},
            "signal_paths": [["VIN", "R1", "OLD_N", "R2", "VOUT"]],
            "feedback_nets": ["OLD_N"],
            "intent_notes": [{"refs": ["OLD_N", "R1"], "text": "Center node"}],
        },
    }
    src.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    rename_net(src, "OLD_N", "NEW_N", write=True)
    updated = json.loads(src.read_text(encoding="utf-8"))
    assert updated["semantics"]["rails"]["mid"] == ["NEW_N"]
    assert updated["semantics"]["signal_paths"] == [["VIN", "R1", "NEW_N", "R2", "VOUT"]]
    assert updated["semantics"]["feedback_nets"] == ["NEW_N"]
    assert updated["semantics"]["intent_notes"][0]["refs"] == ["NEW_N", "R1"]
    assert audit_semantics(load_design(src).root).ok


def test_v01_legacy_compat_and_topo_hash_shim() -> None:
    raw = _load_raw("examples/diff_stage.ckt.json")
    base = parse_design_dict(raw)
    devs = list(base.root.devices)[:2]
    h = compute_local_topo_hash(base.root, devs)
    assert len(h) == 12
    raw["semantics"] = {
        "schema": "cktir-semantics/v0.1",
        "blocks": [{"id": "b1", "role": "input", "devices": devs, "source": "llm", "confidence": "high", "topo_hash": h}],
    }
    mod = parse_design_dict(raw).root
    rep = audit_semantics(mod)
    assert rep.ok and rep.fresh_count == 1
    assert filter_fresh_semantics(mod)["blocks"][0]["id"] == "b1"


def test_seed_merge_preserves_human_and_llm_entries() -> None:
    raw = _load_raw("examples/diff_stage.ckt.json")
    base = parse_design_dict(raw)
    first_dev = next(iter(base.root.devices))
    raw["semantics"] = {
        "schema": SEMANTICS_SCHEMA,
        "rails": {"mid": ["VCM"]},
        "motifs": [{"id": "llm_custom", "kind": "custom_stage", "devices": [first_dev], "source": "llm"}],
        "intent_notes": [{"text": "Startup note.", "refs": [first_dev]}],
    }
    mod = parse_design_dict(raw).root
    merged = seed_semantics_from_motifs(mod, merge=True, include_motifs=True)
    assert any(m.get("id") == "llm_custom" for m in merged["motifs"])
    assert merged["rails"]["mid"] == ["VCM"]
    assert merged["intent_notes"][0]["text"] == "Startup note."

    replaced = seed_semantics_from_motifs(mod, merge=False, include_motifs=False)
    assert "motifs" not in replaced and "intent_notes" not in replaced


def test_summary_compactness_and_determinism() -> None:
    src = REPO_ROOT / "benchmarks/analog_ip/10_strongarm_comparator.ckt.json"
    raw_bytes = len(src.read_bytes())
    mod = load_design(src).root
    s1 = render_semantics_summary(mod)
    s2 = render_semantics_summary(mod)
    assert s1 == s2 and "rails:" in s1 and "motifs:" in s1
    assert len(s1.encode("utf-8")) <= max(int(raw_bytes * 0.40), 450)


def test_cli_and_mcp_semantics_roundtrip(tmp_path: Path) -> None:
    src = REPO_ROOT / "examples/diff_stage.ckt.json"
    seeded = tmp_path / "diff_sem.ckt.json"
    stripped = tmp_path / "diff_stripped.ckt.json"
    env = {"PYTHONPATH": str(REPO_ROOT / "src")}

    r_seed = subprocess.run([sys.executable, "-m", "cktir", "semantics", "seed", str(src), "--out", str(seeded)], env=env, capture_output=True, text=True)
    assert r_seed.returncode == 0, r_seed.stderr
    assert "topo_hash" not in seeded.read_text(encoding="utf-8")

    r_aud = subprocess.run([sys.executable, "-m", "cktir", "semantics", "audit", str(seeded), "--format", "json"], env=env, capture_output=True, text=True)
    assert r_aud.returncode == 0, r_aud.stderr
    aud_data = json.loads(r_aud.stdout)
    assert aud_data["ok"] is True and aud_data["fresh_count"] >= 1

    r_sum = subprocess.run([sys.executable, "-m", "cktir", "semantics", "summary", str(seeded)], env=env, capture_output=True, text=True)
    assert r_sum.returncode == 0 and "module:" in r_sum.stdout

    r_str = subprocess.run([sys.executable, "-m", "cktir", "semantics", "strip", str(seeded), "--out", str(stripped)], env=env, capture_output=True, text=True)
    assert r_str.returncode == 0 and "semantics" not in json.loads(stripped.read_text(encoding="utf-8"))

    resp = handle_jsonrpc_request(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "cktir_semantics", "arguments": {"file": str(seeded), "action": "audit"}}}
    )
    assert resp is not None and "result" in resp
    mcp_payload = json.loads(resp["result"]["content"][0]["text"])
    assert mcp_payload["ok"] is True


def test_validate_strict_wires_tier_w_and_ignores_tier_i(tmp_path: Path) -> None:
    from cktir import WorkbenchKernel

    wb = WorkbenchKernel()
    # Tier-I advisory (disconnected diff load block) MUST pass validate --strict
    ok_file = tmp_path / "ok_diff.ckt.json"
    ok_raw = {
        "cktir": "0.2",
        "module": "DIFF_OK",
        "ports": {"VP": "in", "VN": "in", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "M1": "nmos (N1 VP VSS B=VSS) W=2u L=180n",
            "M2": "nmos (N2 VN VSS B=VSS) W=2u L=180n",
            "R1": "res (N1 VDD) 1k",
            "R2": "res (N2 VDD) 1k",
        },
        "semantics": {"blocks": {"loads": ["R1", "R2"]}},
    }
    ok_file.write_text(json.dumps(ok_raw, indent=2) + "\n", encoding="utf-8")
    res_ok = wb.validate(ok_file, strict=True)
    assert res_ok["ok"] is True

    # Tier-W definite error (broken signal path) MUST fail validate --strict
    bad_file = tmp_path / "bad_path.ckt.json"
    bad_raw = copy.deepcopy(ok_raw)
    bad_raw["semantics"]["signal_paths"] = [["VP", "R2"]]
    bad_file.write_text(json.dumps(bad_raw, indent=2) + "\n", encoding="utf-8")
    res_bad = wb.validate(bad_file, strict=True)
    assert res_bad["ok"] is False
    assert any(d["code"] == "SEMANTICS_PATH_BROKEN" for d in res_bad["diagnostics"])


def test_progressive_index_tier_1a_summary_and_tier_1b_semantic(tmp_path: Path) -> None:
    from cktir import WorkbenchKernel, build_design_index

    raw = _load_raw("examples/diff_stage.ckt.json")
    base_idx = build_design_index(parse_design_dict(raw))
    raw_sem = copy.deepcopy(raw)
    raw_sem["semantics"] = {
        "blocks": {"input_pair": ["M1", "M2", "M5"]},
        "signal_paths": [["INP", "M2", "OUT"]],
    }
    sem_file = tmp_path / "diff_sem.ckt.json"
    sem_file.write_text(json.dumps(raw_sem, indent=2) + "\n", encoding="utf-8")

    # Merkle hash must stay strictly electrical (invariant to semantics)
    sem_idx = build_design_index(load_design(sem_file))
    assert base_idx[0].merkle_hash == sem_idx[0].merkle_hash

    wb = WorkbenchKernel()
    t1a = wb.index(sem_file, view="summary")
    data_lines = [ln for ln in t1a["text"].splitlines() if ln and not ln.startswith("#")]
    assert len(data_lines) == 1
    assert len(data_lines[0]) <= 220
    assert "blocks=[input_pair]" in data_lines[0] and "flows=[INP->OUT]" in data_lines[0]

    # Tier-1B focal semantic card via Workbench & MCP
    t1b = wb.index(sem_file, module="DIFF_STAGE", view="semantic")
    assert t1b["module"] == "DIFF_STAGE"
    assert "motifs:" in t1b["semantics_summary"] and "input_pair" in t1b["semantics_summary"]
    assert len(t1b["semantics_summary"]) <= 600

    resp = handle_jsonrpc_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "cktir_index", "arguments": {"path": str(sem_file), "module": "DIFF_STAGE", "view": "semantic"}}}
    )
    assert resp is not None and "result" in resp
    mcp_idx = json.loads(resp["result"]["content"][0]["text"])
    assert "semantics_summary" in mcp_idx and "input_pair" in mcp_idx["semantics_summary"]


def test_self_loop_path_rejected_as_path_broken() -> None:
    raw = _load_raw("examples/diff_stage.ckt.json")
    raw["semantics"] = {"signal_paths": [["INP", "INP"], ["M1", "M1"]]}
    mod = parse_design_dict(raw).root
    g = build_signal_graph(mod)
    assert not g.are_adjacent("INP", "INP")
    assert not g.are_adjacent("M1", "M1")
    rep = audit_semantics(mod)
    assert not rep.ok
    assert sum(1 for d in rep.diagnostics if d.code == "SEMANTICS_PATH_BROKEN" and d.severity == "warning") == 2


def test_matching_hierarchical_instances_variants_and_eng_l() -> None:
    top_raw = _load_raw("benchmarks/sar_adc/sar_adc_top.ckt.json")
    top_path = REPO_ROOT / "benchmarks/sar_adc/sar_adc_top.ckt.json"

    # Homogeneous subcircuit instances pass cleanly
    top_ok = {**top_raw, "semantics": {"matching": [["XSWP", "XSWN"]]}}
    d_ok = parse_design_dict(top_ok, source_path=top_path, resolve_imports=True)
    rep_ok = audit_semantics(d_ok.root)
    assert rep_ok.ok and rep_ok.warning_count == 0 and rep_ok.advisory_count == 0

    # Heterogeneous subcircuit instances fail Tier-W
    top_bad = {**top_raw, "semantics": {"matching": [["XSWP", "XLOGIC"]]}}
    d_bad = parse_design_dict(top_bad, source_path=top_path, resolve_imports=True)
    rep_bad = audit_semantics(d_bad.root)
    assert not rep_bad.ok and any(d.code == "SEMANTICS_MATCH_KIND_MISMATCH" and d.severity == "warning" for d in rep_bad.diagnostics)

    # Mixed primitive device + subcircuit instance fails Tier-W
    mix_raw = {
        "$schema": "cktir/v0.2",
        "module": "MIX_MATCH",
        "ports": {"A": "in", "B": "out", "VDD": "inout power", "VSS": "inout power"},
        "devices": {"M1": "nmos.svt (B A VSS B=VSS) w=2u l=180n", "M2": "nmos.lvt (B A VSS B=VSS) w=2u l=0.18u"},
        "instances": {"X1": "SUB (A=A B=B)"},
        "semantics": {"matching": [["M1", "X1"]]},
    }
    mix_mod = parse_design_dict(mix_raw).root
    assert not audit_semantics(mix_mod).ok
    assert any(d.code == "SEMANTICS_MATCH_KIND_MISMATCH" for d in audit_semantics(mix_mod).diagnostics)

    # Same kind, different variant -> Tier-I advisory (preserved, never blocks ok); equivalent L (180n == 0.18u) OK
    var_raw = copy.deepcopy(mix_raw)
    var_raw["semantics"] = {"matching": [["M1", "M2"]]}
    var_mod = parse_design_dict(var_raw).root
    rep_var = audit_semantics(var_mod)
    assert rep_var.ok and rep_var.warning_count == 0 and rep_var.advisory_count == 1
    assert rep_var.diagnostics[0].code == "SEMANTICS_MATCH_PARAM_DIFF"
    assert rep_var.diagnostics[0].severity == "info"
    assert filter_fresh_semantics(var_mod).get("matching") == [{"devices": ["M1", "M2"]}]

    same_var_raw = copy.deepcopy(var_raw)
    same_var_raw["devices"]["M2"] = "nmos.svt (B A VSS B=VSS) w=2u l=0.18u"
    rep_same = audit_semantics(parse_design_dict(same_var_raw).root)
    assert rep_same.ok and rep_same.warning_count == 0 and rep_same.advisory_count == 0


def test_rails_and_feedback_nets_bus_slice_expansion_and_dedup() -> None:
    raw = {
        "$schema": "cktir/v0.2",
        "module": "SLICE_DEDUP",
        "ports": {"VIN": "in", "VOUT": "out", "VDD": "inout power", "VSS": "inout power"},
        "devices": {
            "C<0:1>": "cap (N<0:1> VSS) 10f",
            "R<0:1>": "res (VIN N<0:1>) 1k",
            "M1": "nmos.svt (VOUT VIN VSS B=VSS) w=2u l=180n",
            "M2": "nmos.svt (VOUT VIN VSS B=VSS) w=2u l=180n",
        },
        "constraints": {"match": [["M1", "M2"]]},
        "semantics": {
            "rails": {"mid": ["N<0:1>"]},
            "feedback_nets": ["N<0:1>"],
            "matching": [["M1", "M2"]],
        },
    }
    mod = parse_design_dict(raw).root
    norm = normalize_semantics(mod)
    assert norm["rails"]["mid"] == ["N0", "N1"]
    assert norm["feedback_nets"] == [{"net": "N0"}, {"net": "N1"}]
    syn = synthesize_semantics(mod)
    assert syn["matching"] == [{"devices": ["M1", "M2"]}]
    assert audit_semantics(mod).ok


def test_explicit_semantics_rails_override_heuristic_vp_vn() -> None:
    """Explicit semantics.rails overrides heuristic classify_rails so differential vp/vn stay in G_sig."""
    raw = {
        "$schema": "cktir/v0.2",
        "module": "LC_VCO_DIV2",
        "ports": {
            "vctrl": "in",
            "ip": "out",
            "in": "out",
            "vdd": "inout power",
            "vss": "inout power",
        },
        "instances": {
            "Xcore": "VCO_CORE (vctrl=vctrl vp=vp vn=vn vdd=vdd vss=vss)",
            "Xdiv2": "DIV2 (vp=vp vn=vn ip=ip in=in vdd=vdd vss=vss)",
        },
        "semantics": {
            "schema": "cktir-semantics/v0.2",
            "rails": {"power": ["vdd"], "ground": ["vss"]},
            "signal_paths": [
                {"id": "vco_p", "path": ["vctrl", "Xcore", "vp", "Xdiv2", "ip"]},
                {"id": "vco_n", "path": ["vctrl", "Xcore", "vn", "Xdiv2", "in"]},
            ],
        },
    }
    mod = parse_design_dict(raw).root
    g = build_signal_graph(mod)
    assert g.power_rails == frozenset({"vdd"})
    assert g.ground_rails == frozenset({"vss"})
    assert "vp" not in g.rails and "vn" not in g.rails
    assert g.are_adjacent("Xcore", "vp") and g.are_adjacent("vp", "Xdiv2")
    assert g.are_adjacent("Xcore", "vn") and g.are_adjacent("vn", "Xdiv2")
    rep = audit_semantics(mod)
    assert rep.ok and rep.warning_count == 0

    # Partial override (only ground declared) preserves heuristic power rail detection
    partial_raw = copy.deepcopy(raw)
    partial_raw["semantics"] = {"rails": {"ground": ["vss"]}}
    g_partial = build_signal_graph(parse_design_dict(partial_raw).root)
    assert "vdd" in g_partial.power_rails
    assert g_partial.ground_rails == frozenset({"vss"})
    assert "vn" not in g_partial.ground_rails


def test_instance_pin_b_preserved_when_pin_a_present_and_bulk_stripped_otherwise() -> None:
    """Two-terminal/tgate a/b subcircuits keep pin b in G_sig; bulk-bearing subcircuits still strip b."""
    raw = {
        "$schema": "cktir/v0.2",
        "module": "LDO_PIN_B",
        "ports": {"bg": "in", "fb_return": "out", "vdd": "inout power", "vss": "inout power"},
        "instances": {
            "Xrefgate": "TGATE (a=bg b=ref_start en=vdd sub=vss)",
            "Xrtop": "RES_SUB (a=ref_start b=fb_return sub=vss)",
            "Xm": "MOS_SUB (d=fb_return g=ref_start s=vss b=vbulk)",
        },
        "semantics": {
            "schema": "cktir-semantics/v0.2",
            "rails": {"power": ["vdd"], "ground": ["vss"]},
            "signal_paths": [
                {"id": "ref_to_fb", "path": ["bg", "Xrefgate", "ref_start", "Xrtop", "fb_return"]},
            ],
        },
    }
    mod = parse_design_dict(raw).root
    g = build_signal_graph(mod)
    assert g.are_adjacent("Xrefgate", "ref_start")
    assert g.are_adjacent("Xrtop", "fb_return")
    assert not g.are_adjacent("Xrefgate", "vss")
    assert not g.are_adjacent("Xm", "vbulk")
    rep = audit_semantics(mod)
    assert rep.ok and rep.warning_count == 0


def test_external_rf_semantics_overlays_ssot_contract() -> None:
    """All 20 real-world external_rf semantics overlays exist, match sources.json, and are coordinate-free v0.2."""
    sources_path = REPO_ROOT / "benchmarks" / "external_rf" / "sources.json"
    overlays_dir = REPO_ROOT / "benchmarks" / "external_rf" / "semantics_overlays"
    sources = json.loads(sources_path.read_text(encoding="utf-8"))
    valid_task_ids = {t["id"] for s in sources["sources"] for t in s["tasks"]}

    overlay_files = sorted(overlays_dir.glob("*.semantics.json"))
    assert len(overlay_files) == 20

    forbidden_keys = {
        "x", "y", "col", "row", "placements", "slots", "grid",
        "bbox", "width", "height", "orient", "rotation", "topo_hash",
    }

    def _check_no_forbidden(obj: object, path: str) -> None:
        if isinstance(obj, dict):
            bad = forbidden_keys & set(obj.keys())
            assert not bad, f"Forbidden coordinate/layout keys {sorted(bad)} in {path}"
            for k, v in obj.items():
                _check_no_forbidden(v, f"{path}.{k}")
        elif isinstance(obj, list):
            for idx, item in enumerate(obj):
                _check_no_forbidden(item, f"{path}[{idx}]")

    for ov_path in overlay_files:
        task_id = ov_path.name.removesuffix(".semantics.json")
        assert task_id in valid_task_ids, f"Overlay {ov_path.name} has no matching task in sources.json"
        data = json.loads(ov_path.read_text(encoding="utf-8"))
        assert data.get("schema") == SEMANTICS_SCHEMA
        _check_no_forbidden(data, ov_path.name)
