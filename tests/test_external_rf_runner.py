"""Offline unit and integration tests for PR-RF2 non-vendored external_rf benchmark runner."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from benchmarks.external_fetch import _raw_github_url, resolve_external_file
from benchmarks.run_bench import main as bench_main
from benchmarks.run_bench import run_benchmark_suite

REPO_ROOT = Path(__file__).resolve().parents[1]
EXTERNAL_RF_DIR = REPO_ROOT / "benchmarks" / "external_rf"


def test_external_rf_manifest_integrity_and_no_vendored_netlists() -> None:
    """Manifest must be metadata-only with zero vendored .spice/.sch files."""
    manifest = json.loads((EXTERNAL_RF_DIR / "sources.json").read_text(encoding="utf-8"))
    assert manifest["$schema"] == "cktir/external_sources/v1"
    assert len(manifest["sources"]) == 2
    src = manifest["sources"][0]
    assert src["id"] == "sg13g2_2p4ghz_lc_vco_fpll"
    assert src["vendoring_allowed"] is False
    assert len(src["commit"]) == 40
    assert len(src["tasks"]) == 10
    assert sum(1 for t in src["tasks"] if t.get("pex_path")) == 5

    vendored_files = [p for p in EXTERNAL_RF_DIR.rglob("*") if p.is_file() and p.suffix.lower() in (".spice", ".sp", ".cir", ".sch")]
    assert vendored_files == [], f"Unlicensed upstream files must not be vendored: {vendored_files}"


def test_external_fetch_rejects_path_traversal_and_bad_hosts(tmp_path: Path) -> None:
    src = {"id": "demo", "repo": "https://github.com/why250/demo", "commit": "a" * 40}
    for bad in ("../etc/passwd", "/etc/passwd", "spice/../../secret.spice", "spice\\a.spice"):
        with pytest.raises(ValueError):
            resolve_external_file(src, bad, external_dir=tmp_path)

    with pytest.raises(ValueError):
        _raw_github_url("http://github.com/why250/demo", "a" * 40, Path("spice/a.spice"))
    with pytest.raises(ValueError):
        _raw_github_url("https://evil.example.com/why250/demo", "a" * 40, Path("spice/a.spice"))


def test_external_fetch_sha256_and_offline_skip(tmp_path: Path) -> None:
    local_repo = tmp_path / "repo"
    sp = local_repo / "spice" / "INV.spice"
    sp.parent.mkdir(parents=True)
    sp.write_text(".subckt INV IN OUT VDD VSS\n.ends\n", encoding="utf-8")
    good_sha = hashlib.sha256(sp.read_bytes()).hexdigest()

    src = {"id": "demo", "repo": "https://github.com/why250/demo", "commit": "b" * 40}
    assert resolve_external_file(src, "spice/INV.spice", external_dir=local_repo, expected_sha256=good_sha) == sp.resolve()
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        resolve_external_file(src, "spice/INV.spice", external_dir=local_repo, expected_sha256="0" * 64)

    # Without external_dir and with fetch=False, returns None cleanly with zero network access
    assert resolve_external_file(src, "spice/INV.spice", cache_dir=tmp_path / "empty_cache", fetch=False) is None


def test_external_rf_suite_offline_skip_and_local_dir_with_pex(tmp_path: Path) -> None:
    # 1. Offline skip against real manifest with empty cache (zero network calls)
    rep_skip = run_benchmark_suite(
        suite="external_rf",
        benchmarks_root=REPO_ROOT / "benchmarks",
        external_cache=tmp_path / "empty_cache",
        fetch_external=False,
    )
    assert rep_skip["suite"] == "external_rf"
    assert rep_skip["task_count"] == 22
    assert all(t.get("skipped") is True for t in rep_skip["tasks"])

    # 2. End-to-end local --external-dir run with synthetic SPICE + Magic RC PEX pair
    bench_root = tmp_path / "bench"
    ext_rf = bench_root / "external_rf"
    ext_rf.mkdir(parents=True)
    local_repo = tmp_path / "local_rf_repo"
    (local_repo / "spice").mkdir(parents=True)
    (local_repo / "pex").mkdir(parents=True)

    (local_repo / "spice" / "MINI_AMP.spice").write_text(
        ".subckt MINI_AMP IN OUT VDD VSS\n"
        "MM1 OUT IN VSS VSS sg13_lv_nmos w=2u l=0.13u ng=1\n"
        "MM2 OUT IN VDD VDD sg13_lv_pmos w=4u l=0.13u ng=1\n"
        ".ends\n",
        encoding="utf-8",
    )
    (local_repo / "pex" / "MINI_AMP.pex.spice").write_text(
        ".subckt MINI_AMP_PEX IN OUT VDD VSS\n"
        "MM1 OUT IN VSS VSS sg13_lv_nmos w=2u l=0.13u ng=1\n"
        "MM2 OUT IN VDD VDD sg13_lv_pmos w=4u l=0.13u ng=1\n"
        "C_p1 OUT VSS 3.5f\n"
        ".ends\n",
        encoding="utf-8",
    )
    (ext_rf / "sources.json").write_text(
        json.dumps(
            {
                "$schema": "cktir/external_sources/v1",
                "sources": [
                    {
                        "id": "mini_rf",
                        "repo": "https://github.com/why250/mini_rf",
                        "commit": "c" * 40,
                        "license": "UNSPECIFIED_DO_NOT_VENDOR",
                        "vendoring_allowed": False,
                        "pdk": "ihp_sg13g2",
                        "tasks": [
                            {
                                "id": "mini_amp",
                                "spice_path": "spice/MINI_AMP.spice",
                                "top_module": "MINI_AMP",
                                "pex_path": "pex/MINI_AMP.pex.spice",
                                "expected_motifs": [],
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    from cktir import list_schematic_compilers

    skip_render = not bool(list_schematic_compilers())
    rep = run_benchmark_suite(
        suite="external_rf",
        benchmarks_root=bench_root,
        external_dir=local_repo,
        skip_render=skip_render,
    )
    assert rep["task_count"] == 1
    assert rep["metrics"]["pass_at_1"] == 1.0
    t = rep["tasks"][0]
    assert t["import_complete"] is True
    assert t["erc_ok"] is True
    assert t["svs_clean"] is True
    assert t["hard_gates_passed"] is (None if skip_render else True)
    assert t["render_status"] == ("skipped_by_flag" if skip_render else "passed")
    assert t["pex_bound"] is True

    # 3. CLI smoke test
    out_json = tmp_path / "bench_out.json"
    cli_args = [
        "--suite", "external_rf", "--benchmarks-root", str(bench_root),
        "--external-dir", str(local_repo), "--format", "json", "-o", str(out_json),
    ]
    if skip_render:
        cli_args.append("--skip-render")
    rc = bench_main(cli_args)
    assert rc == 0
    cli_rep = json.loads(out_json.read_text(encoding="utf-8"))
    assert cli_rep["metrics"]["pass_at_1"] == 1.0


def test_e1_external_rf_pex_status_dispositions_and_port_map(tmp_path: Path) -> None:
    """Verify pex_status reports verified, interface_mismatch, missing, invalid, and not_requested accurately."""
    bench_root = tmp_path / "bench"
    ext_rf = bench_root / "external_rf"
    ext_rf.mkdir(parents=True)
    local_repo = tmp_path / "repo"
    (local_repo / "spice").mkdir(parents=True)
    (local_repo / "pex").mkdir(parents=True)

    (local_repo / "spice" / "INV.spice").write_text(
        ".subckt INV IN OUT VDD VSS\n"
        "MM1 OUT IN VSS VSS sg13_lv_nmos w=2u l=0.13u ng=1\n"
        "MM2 OUT IN VDD VDD sg13_lv_pmos w=4u l=0.13u ng=1\n"
        ".ends\n",
        encoding="utf-8",
    )
    (local_repo / "pex" / "INV_SWAPPED.pex.spice").write_text(
        ".subckt INV OUT IN VDD GND\n"
        "MM1 OUT IN GND GND sg13_lv_nmos w=2u l=0.13u ng=1\n"
        "MM2 OUT IN VDD VDD sg13_lv_pmos w=4u l=0.13u ng=1\n"
        "C1 OUT GND 1f\n"
        ".ends\n",
        encoding="utf-8",
    )
    (local_repo / "pex" / "INV_EMPTY.pex.spice").write_text(
        ".subckt INV IN OUT VDD VSS\n.ends\n",
        encoding="utf-8",
    )
    (ext_rf / "sources.json").write_text(
        json.dumps(
            {
                "$schema": "cktir/external_sources/v1",
                "sources": [
                    {
                        "id": "pex_disp",
                        "repo": "https://github.com/why250/pex_disp",
                        "commit": "d" * 40,
                        "license": "UNSPECIFIED_DO_NOT_VENDOR",
                        "vendoring_allowed": False,
                        "pdk": "ihp_sg13g2",
                        "tasks": [
                            {"id": "no_pex", "spice_path": "spice/INV.spice", "top_module": "INV"},
                            {
                                "id": "mismatch_pex",
                                "spice_path": "spice/INV.spice",
                                "top_module": "INV",
                                "pex_path": "pex/INV_SWAPPED.pex.spice",
                            },
                            {
                                "id": "mapped_pex",
                                "spice_path": "spice/INV.spice",
                                "top_module": "INV",
                                "pex_path": "pex/INV_SWAPPED.pex.spice",
                                "pex_port_map": {"IN": "IN", "OUT": "OUT", "VDD": "VDD", "VSS": "GND"},
                            },
                            {
                                "id": "missing_pex",
                                "spice_path": "spice/INV.spice",
                                "top_module": "INV",
                                "pex_path": "pex/NO_SUCH.pex.spice",
                            },
                            {
                                "id": "invalid_pex",
                                "spice_path": "spice/INV.spice",
                                "top_module": "INV",
                                "pex_path": "pex/INV_EMPTY.pex.spice",
                            },
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rep = run_benchmark_suite(suite="external_rf", benchmarks_root=bench_root, external_dir=local_repo, skip_render=True)
    by_id = {t["task_id"]: t for t in rep["tasks"]}
    assert by_id["no_pex"]["pex_bound"] is None and by_id["no_pex"]["pex_status"] == "not_requested" and by_id["no_pex"]["passed"] is True
    assert by_id["mismatch_pex"]["pex_bound"] is False and by_id["mismatch_pex"]["pex_status"] == "interface_mismatch" and by_id["mismatch_pex"]["pex_reason"] == "port_name_mismatch" and by_id["mismatch_pex"]["passed"] is False
    assert by_id["mapped_pex"]["pex_bound"] is True and by_id["mapped_pex"]["pex_status"] == "verified" and by_id["mapped_pex"]["passed"] is True
    assert by_id["missing_pex"]["pex_bound"] is False and by_id["missing_pex"]["pex_status"] == "missing" and by_id["missing_pex"]["passed"] is False
    assert by_id["invalid_pex"]["pex_bound"] is False and by_id["invalid_pex"]["pex_status"] == "invalid" and by_id["invalid_pex"]["pex_reason"] == "empty_subckt" and by_id["invalid_pex"]["passed"] is False


def test_e4_external_rf_retains_manifest_skip_and_reports_not_reached(tmp_path: Path) -> None:
    """E4: manifest skip_schematic retains skipped_by_manifest even under global skip_render=True."""
    bench_root = tmp_path / "bench"
    ext_rf = bench_root / "external_rf"
    ext_rf.mkdir(parents=True)
    local_repo = tmp_path / "repo"
    (local_repo / "spice").mkdir(parents=True)
    (local_repo / "spice" / "INV.spice").write_text(
        ".subckt INV IN OUT VDD VSS\n"
        "MM1 OUT IN VSS VSS sg13_lv_nmos w=2u l=0.13u ng=1\n"
        "MM2 OUT IN VDD VDD sg13_lv_pmos w=4u l=0.13u ng=1\n"
        ".ends\n",
        encoding="utf-8",
    )
    (ext_rf / "sources.json").write_text(
        json.dumps(
            {
                "$schema": "cktir/external_sources/v1",
                "sources": [
                    {
                        "id": "e4_demo",
                        "repo": "https://github.com/why250/e4_demo",
                        "commit": "e" * 40,
                        "license": "MIT",
                        "vendoring_allowed": False,
                        "pdk": "ihp_sg13g2",
                        "tasks": [
                            {"id": "manifest_skip", "spice_path": "spice/INV.spice", "top_module": "INV", "skip_schematic": True},
                            {"id": "flag_skip", "spice_path": "spice/INV.spice", "top_module": "INV"},
                            {"id": "missing_src", "spice_path": "spice/MISSING.spice", "top_module": "INV"},
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rep = run_benchmark_suite(suite="external_rf", benchmarks_root=bench_root, external_dir=local_repo, skip_render=True)
    assert rep["$schema"] == "cktir/bench_report/v2"
    by_id = {t["task_id"]: t for t in rep["tasks"]}
    assert by_id["manifest_skip"]["render_status"] == "skipped_by_manifest"
    assert by_id["manifest_skip"]["layout_score"] is None
    assert by_id["flag_skip"]["render_status"] == "skipped_by_flag"
    assert by_id["flag_skip"]["layout_score"] is None
    assert by_id["missing_src"]["render_status"] == "not_reached"
    assert by_id["missing_src"]["hard_gates_passed"] is None
    m = rep["metrics"]
    assert m["render_measured"] == 0 and m["render_passed"] == 0 and m["render_skipped"] == 2
    assert m["hard_gate_pass_rate"] is None
