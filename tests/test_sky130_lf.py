"""Offline unit and integration tests for R4 (MIM X-call preservation and SKY130 loop-filter AC harness)."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

from cktir.backend import emit_netlist
from cktir.import_spice import import_spice_file
from cktir.parser import load_design, parse_design_dict

REPO_ROOT = Path(__file__).resolve().parents[1]
EXT_RF_DIR = REPO_ROOT / "benchmarks" / "external_rf"
if str(EXT_RF_DIR) not in sys.path:
    sys.path.insert(0, str(EXT_RF_DIR))

from run_sky130_lf import count_mim_subckt_calls, extract_ac_filter_metrics, run_case  # noqa: E402


def test_r4_backend_preserves_x_subckt_mim_cap_calls_and_keeps_ideal_primitive_caps(tmp_path: Path) -> None:
    """R4: 2-terminal modeled X-subckt capacitors emit X-calls while ideal/primitive C devices keep C prefix."""
    sp = tmp_path / "lf_mim.spice"
    sp.write_text(
        ".subckt lf_5g_prog_pdk vctrl_cp vctrl rz_sel0 rz_sel1 vdd vss\n"
        "R1 vctrl_cp vctrl 1k\n"
        "Xci_m0 vctrl vss sky130_fd_pr__cap_mim_m3_1 w=10 l=10 m=1\n"
        "Xci_m1 vctrl vss sky130_fd_pr__cap_mim_m3_1 w=10 l=10 m=1\n"
        "Xci_m2 vctrl vss sky130_fd_pr__cap_mim_m3_1 w=10 l=10 m=1\n"
        "Xci_m3 vctrl vss sky130_fd_pr__cap_mim_m3_1 w=10 l=10 m=1\n"
        "Xcp vctrl_cp vss sky130_fd_pr__cap_mim_m3_1 w=8 l=8 m=1\n"
        "Xc3 vctrl vss sky130_fd_pr__cap_mim_m3_1 w=5 l=5 m=1\n"
        "C_ideal vctrl vss 210f\n"
        ".ends lf_5g_prog_pdk\n",
        encoding="utf-8",
    )
    import_spice_file(sp, tmp_path / "ir", pdk_profile="sky130")
    design = load_design(tmp_path / "ir" / "lf_5g_prog_pdk.ckt.json")
    assert design.ok
    deck = emit_netlist(design, backend="spice")
    assert count_mim_subckt_calls(deck) == 6
    assert "C_Xci_m0" not in deck
    assert "C_ideal vctrl vss 210f" in deck

    # Separate primitive modeled capacitor (non-X ref) still keeps C prefix
    prim_design = parse_design_dict(
        {
            "$schema": "cktir/v0.2",
            "module": "PRIM_CAP",
            "ports": {"A": "in", "B": "out"},
            "devices": {"C1": "cap (A B) md=cmod_prim w=2u l=2u"},
        },
        resolve_imports=False,
    )
    assert prim_design.ok
    prim_deck = emit_netlist(prim_design, backend="spice")
    assert "C1 A B cmod_prim w=2u l=2u" in prim_deck


def _make_synthetic_lf_corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    repo = tmp_path / "serdes_repo"
    for rel in (
        "analog/common/devices/spice/sky130_primitives.spice",
        "analog/common/devices/spice/sky130_pfet_lvt.spice",
        "analog/common/devices/spice/cmos_logic.spice",
        "analog/common/devices/spice/cmos_dff_reset.spice",
    ):
        f = repo / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("* stub lib\n", encoding="utf-8")

    sch_file = repo / "analog/pll/loop_filter/spice/passive_rc_5g_prog.spice"
    sch_file.parent.mkdir(parents=True, exist_ok=True)
    sch_file.write_text(
        ".subckt lf_5g_prog_pdk vctrl_cp vctrl rz_sel0 rz_sel1 vdd vss\n"
        "R1 vctrl_cp vctrl 1k\n"
        "Xci_m0 vctrl vss sky130_fd_pr__cap_mim_m3_1 w=10 l=10 m=1\n"
        "Xci_m1 vctrl vss sky130_fd_pr__cap_mim_m3_1 w=10 l=10 m=1\n"
        "Xci_m2 vctrl vss sky130_fd_pr__cap_mim_m3_1 w=10 l=10 m=1\n"
        "Xci_m3 vctrl vss sky130_fd_pr__cap_mim_m3_1 w=10 l=10 m=1\n"
        "Xcp vctrl_cp vss sky130_fd_pr__cap_mim_m3_1 w=8 l=8 m=1\n"
        "Xc3 vctrl vss sky130_fd_pr__cap_mim_m3_1 w=5 l=5 m=1\n"
        ".ends lf_5g_prog_pdk\n",
        encoding="utf-8",
    )
    pex_file = repo / "analog/pll/loop_filter/layout/variants/prog_5g_pdk/lf_5g_prog_pdk_pex.spice"
    pex_file.parent.mkdir(parents=True, exist_ok=True)
    pex_file.write_text(
        sch_file.read_text(encoding="utf-8").replace(".ends", "C_pex_par vctrl vss 12f\n.ends"),
        encoding="utf-8",
    )
    pdk_root = tmp_path / "pdk"
    lib_spice = pdk_root / "sky130A/libs.tech/ngspice/sky130.lib.spice"
    lib_spice.parent.mkdir(parents=True, exist_ok=True)
    lib_spice.write_text("* synthetic sky130 lib\n", encoding="utf-8")

    manifest_path = tmp_path / "sources.json"
    manifest_data = json.loads((EXT_RF_DIR / "sources.json").read_text(encoding="utf-8"))
    manifest_path.write_text(json.dumps(manifest_data), encoding="utf-8")
    return repo, pdk_root, manifest_path


def test_r4_run_sky130_lf_dry_run_and_strict_live_pass_fail_invalid(tmp_path: Path) -> None:
    """R4: exercise dry-run prepared, strict-live passed/failed/invalid, and log-freq AC metric extraction."""
    repo, pdk_root, manifest_path = _make_synthetic_lf_corpus(tmp_path)

    # 1. Dry-run emits prepared with 6/6 MIM calls and null measurements
    rep_dry = run_case(None, None, tmp_path / "out_dry", strict_live=False, external_dir=repo, manifest_path=manifest_path)
    assert rep_dry["$schema"] == "cktir/sky130_lf/v1"
    assert rep_dry["status"] == "prepared"
    assert rep_dry["mim_call_counts"] == {"pre": 6, "post": 6}
    assert rep_dry["pre"] is None and rep_dry["post"] is None

    # 2. Strict-live with missing pdk_root returns invalid
    rep_nopdk = run_case(None, tmp_path / "empty_pdk", tmp_path / "out_nopdk", strict_live=True, external_dir=repo, manifest_path=manifest_path, ngspice_bin=sys.executable)
    assert rep_nopdk["status"] == "invalid"

    # 3. Stub ngspice script emitting 1st-order RC AC traces (pre f3db=100 MHz, post f3db=92 MHz -> pass; 50 MHz -> fail)
    def _make_stub_ngspice(name: str, post_f3db_hz: float, *, flat: bool = False) -> Path:
        script = tmp_path / f"{name}.sh"
        py_code = f"""
import math, sys
from pathlib import Path
if "-v" in sys.argv:
    print("ngspice-stub 43")
    sys.exit(0)
raw_path = Path(sys.argv[sys.argv.index("-r") + 1])
deck_path = Path(sys.argv[-1])
is_post = "post" in deck_path.name
fc = {post_f3db_hz} if is_post else 100e6
freqs = [10.0 ** (4.0 + i * (9.30103 - 4.0) / 530.0) for i in range(531)]
lines = [
    "Title: lf_ac", "Plotname: AC Analysis", "Flags: complex",
    "No. Variables: 3", f"No. Points: {{len(freqs)}}", "Variables:",
    "\\t0\\tfrequency\\tfrequency", "\\t1\\tv(vctrl)\\tvoltage", "\\t2\\tv(vctrl_cp)\\tvoltage", "Values:",
]
for i, f in enumerate(freqs):
    if {flat}:
        vo = 1.0 + 0j
    else:
        vo = 1.0 / complex(1.0, f / fc)
    lines.extend([f" {{i}}\\t{{f:.12e}},0.0", f"\\t{{vo.real:.12e}},{{vo.imag:.12e}}", "\\t1.0,0.0"])
raw_path.write_text("\\n".join(lines) + "\\n", encoding="utf-8")
"""
        py_file = tmp_path / f"{name}.py"
        py_file.write_text(py_code.strip() + "\n", encoding="utf-8")
        script.write_text(f"#!/bin/sh\nexec {sys.executable} {py_file} \"$@\"\n", encoding="utf-8")
        script.chmod(0o755)
        return script

    # Passing live pair (post f3db=92 MHz => -8% delta, within ±20% and ±3 dB)
    stub_pass = _make_stub_ngspice("stub_pass", 92e6)
    rep_pass = run_case(None, pdk_root, tmp_path / "out_pass", strict_live=True, external_dir=repo, manifest_path=manifest_path, ngspice_bin=str(stub_pass))
    assert (tmp_path / "out_pass" / ".spiceinit").is_file()
    assert rep_pass["status"] == "passed"
    assert abs(rep_pass["pre"]["f3db_hz"] - 100e6) / 100e6 < 0.01
    assert abs(rep_pass["post"]["f3db_hz"] - 92e6) / 92e6 < 0.01
    assert math.isfinite(rep_pass["deltas"]["delta_f3db_pct"])

    # Failing live pair (post f3db=50 MHz => -50% delta, exceeds ±20%)
    stub_fail = _make_stub_ngspice("stub_fail", 50e6)
    rep_fail = run_case(None, pdk_root, tmp_path / "out_fail", strict_live=True, external_dir=repo, manifest_path=manifest_path, ngspice_bin=str(stub_fail))
    assert rep_fail["status"] == "failed"
    assert "delta_f3db_pct" in (rep_fail["reason"] or "")

    # Invalid live pair (flat trace with no -3 dB crossing)
    stub_flat = _make_stub_ngspice("stub_flat", 100e6, flat=True)
    rep_flat = run_case(None, pdk_root, tmp_path / "out_flat", strict_live=True, external_dir=repo, manifest_path=manifest_path, ngspice_bin=str(stub_flat))
    assert rep_flat["status"] == "invalid"
    assert "crossing" in (rep_flat["reason"] or "").lower()

    # Verify extract_ac_filter_metrics rejects missing AC plot
    from cktir.raw_parser import RawFile

    with pytest.raises(ValueError, match="No AC Analysis"):
        extract_ac_filter_metrics(RawFile(plots=[]))
