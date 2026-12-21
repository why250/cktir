"""v5.1.0 tests: cktir.frontends protocol (U1), L1/L2/L3 interop matrix (U2), extensions & TargetProfile (U3)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from cktir import (
    FrontendPlugin,
    SpiceFrontend,
    apply_target_profile,
    check_svs,
    detect_frontend,
    evaluate_interop_pair,
    format_ckt_dict,
    format_ckt_json,
    format_matrix_markdown,
    get_frontend,
    list_backends,
    list_frontends,
    load_design,
    load_target_profile,
    parse_design_dict,
    run_interop_matrix,
)
from cktir.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[1]
BENCH_OTA = REPO_ROOT / "benchmarks" / "analog_ip" / "01_five_t_ota.ckt.json"


def test_u1_frontend_protocol_and_import_project_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert "spice" in list_frontends()
    fe = get_frontend("spice")
    assert isinstance(fe, FrontendPlugin)
    assert isinstance(fe, SpiceFrontend)
    assert detect_frontend(Path("demo.sp")).name == "spice"
    with pytest.raises(ValueError, match="No registered frontend"):
        detect_frontend(Path("unknown.xyz"))

    sp = tmp_path / "rc.sp"
    sp.write_text(".subckt RC_LPF IN OUT VSS\nR1 IN OUT 1k\nC1 OUT VSS 1p\n.ends RC_LPF\n", encoding="utf-8")
    out_dir = tmp_path / "out_ir"
    rc = cli_main(["import-project", str(sp), "-o", str(out_dir)])
    assert rc == 0
    assert (out_dir / "rc_lpf.ckt.json").is_file()

    assert cli_main(["info"]) == 0
    out = capsys.readouterr().out
    assert "Registered frontends:" in out and "spice" in out


def test_u2_interop_fidelity_matrix_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    design = load_design(BENCH_OTA)
    assert design.ok

    rep_spice = evaluate_interop_pair(design, "spice", tmp_path / "spice_pair", run_l2=False)
    assert rep_spice.l1_topology_svs is True
    assert rep_spice.tier == "L1"

    targets = [b for b in list_backends() if b in ("spice", "xschem", "kicad", "ltspice")]
    reports = run_interop_matrix(design, targets, tmp_path / "matrix")
    md = format_matrix_markdown(reports)
    assert "| Frontend | Backend | Design |" in md
    assert all(r.l1_topology_svs for r in reports)
    if "xschem" in targets:
        rx = next(r for r in reports if r.target_backend == "xschem")
        assert rx.l3_project_ready is True and rx.tier == "L3"

    rc = cli_main(["plugin-check", "spice", str(BENCH_OTA), "--matrix", "--format", "json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["reports"][0]["tier"] == "L1"


def test_u3_extensions_lossless_passthrough_and_svs_transparent(tmp_path: Path) -> None:
    base_doc = json.loads(BENCH_OTA.read_text(encoding="utf-8"))
    ext_doc = dict(base_doc)
    ext_doc["extensions"] = {
        "xschem": {"symbol": "sky130_fd_pr/nfet_01v8.sym"},
        "kicad": {"footprint": "Resistor_SMD:R_0402_1005Metric"},
    }
    p_ext = tmp_path / "ota_ext.ckt.json"
    p_ext.write_text(json.dumps(ext_doc, indent=2) + "\n", encoding="utf-8")

    formatted = format_ckt_json(p_ext)
    p_fmt = tmp_path / "ota_ext_fmt.ckt.json"
    p_fmt.write_text(formatted, encoding="utf-8")

    d_base = load_design(BENCH_OTA)
    d_ext = load_design(p_fmt)
    assert d_ext.ok
    assert d_ext.root.extensions == ext_doc["extensions"]
    assert check_svs(d_base, d_ext).equivalent is True

    # Empty extensions omitted by format_ckt_dict
    cleaned = format_ckt_dict(dict(base_doc, extensions={}))
    assert "extensions" not in cleaned


def test_u3_target_profile_retargeting_sky130_and_gf180mcu() -> None:
    d_orig = load_design(BENCH_OTA)
    assert d_orig.ok

    for pname, exp_nmos, exp_pmos in (
        ("sky130", "sky130_fd_pr__nfet_01v8", "sky130_fd_pr__pfet_01v8"),
        ("gf180mcu", "gf180mcu_fd_pr__nfet_03v3", "gf180mcu_fd_pr__pfet_03v3"),
    ):
        prof = load_target_profile(pname)
        retargeted = apply_target_profile(d_orig, prof)
        assert retargeted.ok
        assert retargeted.root.devices["M1"].params["md"] == exp_nmos
        assert retargeted.root.devices["M3"].params["md"] == exp_pmos
        assert retargeted.root.extensions["profile"]["name"] == pname
        # Source design remains unmutated
        assert "md" not in d_orig.root.devices["M1"].params

    # Validate v0.2 schema allows extensions
    d_v02 = parse_design_dict({
        "$schema": "cktir/v0.2",
        "module": "RC_EXT",
        "ports": {"IN": "in", "OUT": "out", "VSS": "inout"},
        "devices": {"R1": "res (IN OUT) 1k", "C1": "cap (OUT VSS) 1p"},
        "extensions": {"kicad": {"sheet": "root"}},
    })
    assert d_v02.ok and d_v02.root.extensions == {"kicad": {"sheet": "root"}}


def test_evaluate_interop_pair_handles_invalid_reimport_gracefully(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import cktir.interop_matrix as im_mod

    design = load_design(BENCH_OTA)
    assert design.ok
    bad_ir = tmp_path / "bad_reimp.ckt.json"
    bad_ir.write_text(
        json.dumps({
            "$schema": "cktir/v0.1",
            "module": "FIVE_T_OTA",
            "ports": {"INP": "in", "OUT": "out", "VDD": "inout", "VSS": "inout"},
            "devices": {"R1": "res (INP OUT) {UNDEFINED_PARAM}"},
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(im_mod, "_load_reimported_design", lambda *_args, **_kwargs: load_design(bad_ir))
    rep = evaluate_interop_pair(design, "spice", tmp_path / "bad_pair", run_l2=False)
    assert rep.l1_topology_svs is False
    assert rep.tier == "FAIL"
    assert "UNDEFINED_PARAM" in rep.details or "undefined parameter" in rep.details.lower()


def test_v56_target_profile_manifest_bridge_fold_geometry_and_validate() -> None:
    from cktir import (
        TargetProfile,
        gf180mcu_manifest,
        resolve_manifest,
        validate_target_profile,
    )

    sky_prof = load_target_profile("sky130")
    gf_prof = load_target_profile("gf180mcu")
    lt_prof = load_target_profile("ltspice")

    assert resolve_manifest(sky_prof) is not None and resolve_manifest(sky_prof).name == "sky130"
    assert resolve_manifest(gf_prof) is not None and resolve_manifest(gf_prof).name == "gf180mcu"
    assert resolve_manifest(lt_prof) is None

    # Explicit pdk_manifest override takes precedence over pdk
    custom_prof = TargetProfile(name="custom_sky", pdk="generic", pdk_manifest="sky130")
    assert resolve_manifest(custom_prof) is not None and resolve_manifest(custom_prof).name == "sky130"

    # Preserve distinct GF180MCU default model names between TargetProfile and DomainManifest
    gf_man = gf180mcu_manifest()
    assert gf_man.alignments[("nmos", "svt")].target_model == "nfet_03v3"
    assert gf_man.alignments[("pmos", "svt")].target_model == "pfet_03v3"

    # fold_geometry=True folds w=240u NMOS to m=3, nf=8, w_finger=10u and adds default bulk
    wide_design = parse_design_dict({
        "$schema": "cktir/v0.2",
        "module": "WIDE_DRV",
        "ports": {"IN": "in", "OUT": "out", "VSS": "inout"},
        "devices": {"M1": "nmos.svt (OUT IN VSS) w=240u l=180n"},
    })
    assert wide_design.ok
    folded = apply_target_profile(wide_design, sky_prof, fold_geometry=True)
    m1 = folded.root.devices["M1"]
    assert m1.params["md"] == "sky130_fd_pr__nfet_01v8"
    assert m1.params["m"] == "3"
    assert m1.params["nf"] == "8"
    assert m1.params["w"] == "10u"
    assert m1.pins["B"] == "VSS"
    # Source design remains unmutated
    assert wide_design.root.devices["M1"].params["w"] == "240u"
    assert "nf" not in wide_design.root.devices["M1"].params

    # validate_target_profile delegates to DomainManifest.validate_design
    assert validate_target_profile(wide_design, sky_prof) == []
    bad_l_design = parse_design_dict({
        "$schema": "cktir/v0.2",
        "module": "SHORT_L",
        "ports": {"IN": "in", "OUT": "out", "VSS": "inout"},
        "devices": {"M1": "nmos (OUT IN VSS B=VSS) w=2u l=100n"},
    })
    assert bad_l_design.ok
    diags = validate_target_profile(bad_l_design, sky_prof)
    assert any(d.code == "PDK_ENVELOPE_VIOLATION" and d.severity == "error" for d in diags)
    assert validate_target_profile(bad_l_design, lt_prof) == []
