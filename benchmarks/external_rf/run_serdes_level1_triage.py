"""Level-0 -> Level-1 progressive SPICE triage harness for SerDes SKY130 blocks (Wave 1D)."""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cktir.import_spice import import_spice_file
from cktir.parser import load_design
from cktir.semantics import audit_semantics

OVERLAY_DIR = Path(__file__).resolve().parent / "semantics_overlays"

SERDES_LEVEL1_TARGETS: tuple[dict[str, str], ...] = (
    {
        "id": "ctle_5g",
        "overlay": "sky130_serdes_ctle_5g.semantics.json",
        "top_module": "serdes_rx_ctle_shunt_5g_w3_pdk",
        "spice_rel": "analog/rx/cmos_rx/spice/rx_ctle_shunt_5g_pdk.spice",
    },
    {
        "id": "lc_vco_5g",
        "overlay": "sky130_serdes_lc_vco_5g.semantics.json",
        "top_module": "vco5g_lc_div2_oct_pdk",
        "spice_rel": "analog/pll/vco_5g/spice/lc_5g_div2_oct_pdk.spice",
    },
    {
        "id": "cp_v5",
        "overlay": "sky130_serdes_cp_v5.semantics.json",
        "top_module": "cp_5g_prog_pdk",
        "spice_rel": "analog/pll/cp/spice/charge_pump_steer_v5_prog.spice",
    },
    {
        "id": "slicer_5g",
        "overlay": "sky130_serdes_slicer_5g.semantics.json",
        "top_module": "serdes_rx_dt_slicer_5g",
        "spice_rel": "analog/rx/cmos_rx/spice/rx_dt_sampler_5g.spice",
    },
)


@dataclass(frozen=True)
class TriageResult:
    block_id: str
    top_module: str
    synthetic_pins: int
    design_ok: bool
    strict_warnings: int
    audit_ok: bool
    fresh_count: int
    stale_count: int
    dangling_count: int


def build_hermetic_serdes_fixtures(root: Path) -> dict[str, Path]:
    """Create hermetic multi-file .include SPICE fixtures for the 4 SerDes target blocks."""
    sub = root / "sub"
    sub.mkdir(parents=True, exist_ok=True)
    (sub / "serdes_leaves.spice").write_text(
        ".subckt ctle_core inp inn outp outn vbn vdd vss\n"
        "Mtail tail vbn vss vss nmos w=8u l=180n\n"
        "M1 outp inp tail vss nmos w=4u l=150n\n"
        "M2 outn inn tail vss nmos w=4u l=150n\n"
        "R1 vdd outp 250\n"
        "R2 vdd outn 250\n"
        ".ends ctle_core\n\n"
        ".subckt vco_core vctrl vp vn vdd vss\n"
        "L1 vdd vp 1.2n\n"
        "L2 vdd vn 1.2n\n"
        "C1 vp vctrl 120f\n"
        "C2 vn vctrl 120f\n"
        "M1 vp vn vss vss nmos w=6u l=150n\n"
        "M2 vn vp vss vss nmos w=6u l=150n\n"
        ".ends vco_core\n\n"
        ".subckt div2_quad vp vn ip in qp qn vdd vss\n"
        "M1 ip vp vss vss nmos w=2u l=150n\n"
        "M2 in vn vss vss nmos w=2u l=150n\n"
        "M3 qp vp vdd vdd pmos w=4u l=150n\n"
        "M4 qn vn vdd vdd pmos w=4u l=150n\n"
        ".ends div2_quad\n\n"
        ".subckt sa_comp inp inn clk outp_b outn_b vdd vss\n"
        "Mclk tail clk vss vss nmos w=4u l=150n\n"
        "M1 outp_b inp tail vss nmos w=2u l=150n\n"
        "M2 outn_b inn tail vss nmos w=2u l=150n\n"
        "Mp1 outp_b clk vdd vdd pmos w=2u l=150n\n"
        "Mp2 outn_b clk vdd vdd pmos w=2u l=150n\n"
        ".ends sa_comp\n\n"
        ".subckt sr_latch set rst qp qn vdd vss\n"
        "M1 qp set vss vss nmos w=2u l=150n\n"
        "M2 qn rst vss vss nmos w=2u l=150n\n"
        "M3 qp qn vdd vdd pmos w=4u l=150n\n"
        "M4 qn qp vdd vdd pmos w=4u l=150n\n"
        ".ends sr_latch\n",
        encoding="utf-8",
    )

    files: dict[str, Path] = {}
    ctle = root / "ctle_5g.spice"
    ctle.write_text(
        '.include "sub/serdes_leaves.spice"\n'
        ".subckt serdes_rx_ctle_shunt_5g_w3_pdk inp inn outp outn vbn vdd vss\n"
        "Xw3 inp inn outp outn vbn vdd vss ctle_core\n"
        ".ends serdes_rx_ctle_shunt_5g_w3_pdk\n.end\n",
        encoding="utf-8",
    )
    files["ctle_5g"] = ctle

    vco = root / "lc_vco_5g.spice"
    vco.write_text(
        '.include "sub/serdes_leaves.spice"\n'
        ".subckt vco5g_lc_div2_oct_pdk vctrl ip in qp qn vdd vss\n"
        "Xcore vctrl vp vn vdd vss vco_core\n"
        "Xdiv2 vp vn ip in qp qn vdd vss div2_quad\n"
        ".ends vco5g_lc_div2_oct_pdk\n.end\n",
        encoding="utf-8",
    )
    files["lc_vco_5g"] = vco

    cp = root / "cp_v5.spice"
    cp.write_text(
        ".subckt cp_5g_prog_pdk up dn vctrl vbn vbp vdd vss\n"
        "Mup_bias src_p vbp vdd vdd pmos w=4u l=360n\n"
        "Mup_sw vctrl up src_p vdd pmos w=2u l=150n\n"
        "Mdn_bias src_n vbn vss vss nmos w=2u l=360n\n"
        "Mdn_sw vctrl dn src_n vss nmos w=1u l=150n\n"
        ".ends cp_5g_prog_pdk\n.end\n",
        encoding="utf-8",
    )
    files["cp_v5"] = cp

    slicer = root / "slicer_5g.spice"
    slicer.write_text(
        '.include "sub/serdes_leaves.spice"\n'
        ".subckt serdes_rx_dt_slicer_5g inp inn clk qp qn vdd vss\n"
        "Xcomp inp inn clk outp_b outn_b vdd vss sa_comp\n"
        "Xsr outp_b outn_b qp qn vdd vss sr_latch\n"
        ".ends serdes_rx_dt_slicer_5g\n.end\n",
        encoding="utf-8",
    )
    files["slicer_5g"] = slicer
    return files


def _build_level1_semantics(block_id: str, overlay_doc: dict[str, Any]) -> dict[str, Any]:
    if block_id == "cp_v5":
        return {
            "schema": "cktir-semantics/v0.2",
            "rails": {"power": ["vdd"], "ground": ["vss"]},
            "blocks": {"up_branch": ["Mup_bias", "Mup_sw"], "dn_branch": ["Mdn_bias", "Mdn_sw"]},
            "signal_paths": [
                {"id": "up_charge", "path": ["up", "Mup_sw", "vctrl"]},
                {"id": "dn_discharge", "path": ["dn", "Mdn_sw", "vctrl"]},
            ],
        }
    return {k: v for k, v in overlay_doc.items() if k in ("schema", "rails", "blocks", "signal_paths", "intent_notes")}


def run_triage(work_dir: Path, *, serdes_root: Path | None = None) -> list[TriageResult]:
    """Run Level-0 multi-file SPICE import + Level-1 semantics audit across all 4 SerDes targets."""
    fixture_map = {} if serdes_root else build_hermetic_serdes_fixtures(work_dir / "fixtures")
    results: list[TriageResult] = []
    for target in SERDES_LEVEL1_TARGETS:
        bid = target["id"]
        top_mod = target["top_module"]
        spice_path = (serdes_root / target["spice_rel"]) if serdes_root else fixture_map[bid]
        out_dir = work_dir / "ir" / bid
        import_spice_file(
            spice_path,
            out_dir,
            pdk_profile="sky130",
            resolve_includes=True,
            sandbox_root=serdes_root or (work_dir / "fixtures"),
        )
        top_json = out_dir / f"{top_mod.lower()}.ckt.json"
        doc = json.loads(top_json.read_text(encoding="utf-8"))
        synth_pins = sum(1 for decl in (doc.get("instances") or {}).values() if "P1=" in str(decl))

        overlay_doc = json.loads((OVERLAY_DIR / target["overlay"]).read_text(encoding="utf-8"))
        doc["$schema"] = "cktir/v0.2"
        doc["semantics"] = overlay_doc if serdes_root else _build_level1_semantics(bid, overlay_doc)
        top_json.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        design = load_design(top_json)
        strict_warns = sum(1 for d in design.diagnostics if d.severity == "warning")
        audit = audit_semantics(design.root)
        results.append(
            TriageResult(
                block_id=bid,
                top_module=top_mod,
                synthetic_pins=synth_pins,
                design_ok=design.ok,
                strict_warnings=strict_warns,
                audit_ok=audit.ok,
                fresh_count=audit.fresh_count,
                stale_count=audit.stale_count,
                dangling_count=audit.dangling_count,
            )
        )
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Level-0 -> Level-1 SerDes SPICE triage benchmark.")
    ap.add_argument("--work-dir", default="/tmp/serdes_level1_triage")
    ap.add_argument("--serdes-root", default="")
    args = ap.parse_args()
    res = run_triage(Path(args.work_dir), serdes_root=Path(args.serdes_root) if args.serdes_root else None)
    for r in res:
        print(
            f"[{'PASS' if r.design_ok and r.audit_ok and r.strict_warnings == 0 else 'FAIL'}] "
            f"{r.block_id} ({r.top_module}): synth_pins={r.synthetic_pins} "
            f"fresh={r.fresh_count} stale={r.stale_count} dangling={r.dangling_count}"
        )
    return 0 if all(r.design_ok and r.audit_ok and r.strict_warnings == 0 for r in res) else 1


if __name__ == "__main__":
    raise SystemExit(main())
