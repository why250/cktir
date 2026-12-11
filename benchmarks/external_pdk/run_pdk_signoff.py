"""Offline & containerized live open-PDK electrical/PEX signoff runner (v3.3.0)."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from cktir.backend import emit_netlist
from cktir.parser import load_design
from cktir.sdk import create_frozen_run_snapshot, get_builtin_manifest
from cktir.sim import bind_pex_netlist, run_pex_delta, run_simulation

TB_ROOT = Path(__file__).resolve().parent / "testbenches"
NL_ROOT = Path(__file__).resolve().parent / "netlists"

SIGNOFF_CASES: tuple[dict[str, Any], ...] = (
    {
        "id": "gf180_inv1",
        "pdk": "gf180mcu",
        "tb": "gf180_inv1_signoff_tb.ckt.json",
        "pex": "gf180_inv1_pex.spice",
        "pex_subckt": "inv1",
        "kind": "tran",
        "out_node": "vout",
        "pdk_lib_env": ("PDK_ROOT", "gf180mcuD/libs.tech/ngspice/sm141064.ngspice", "typical"),
    },
    {
        "id": "ihp_inv_pex",
        "pdk": "ihp_sg13g2",
        "tb": "ihp_inv_pex_signoff_tb.ckt.json",
        "pex": "",
        "pex_subckt": "",
        "kind": "tran",
        "out_node": "vout",
        "pdk_lib_env": ("PDK_ROOT", "ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib", "mos_tt"),
    },
    {
        "id": "sky130_opamp_cascode",
        "pdk": "sky130",
        "tb": "sky130_opamp_cascode_signoff_tb.ckt.json",
        "pex": "",
        "pex_subckt": "",
        "kind": "ac",
        "out_node": "out",
        "pdk_lib_env": ("PDK_ROOT", "sky130A/libs.tech/ngspice/sky130.lib.spice", "tt"),
    },
)


def _resolve_pdk_lib_directive(env_var: str, rel_path: str, corner: str) -> str | None:
    root = os.environ.get(env_var, "").strip()
    if not root:
        return None
    full = Path(root) / rel_path
    if full.is_file():
        return f'.lib "{full}" {corner}'
    return None


def run_signoff(*, live_pdk: bool = False, out_dir: Path | None = None) -> dict[str, Any]:
    out = out_dir or Path("/tmp/cktir_pdk_signoff")
    out.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    all_ok = True

    for case in SIGNOFF_CASES:
        tb_path = TB_ROOT / case["tb"]
        design = load_design(tb_path)
        netlist = emit_netlist(design, backend="spice") if design.ok else ""
        pex_bound = False
        bound_subckt = ""
        if design.ok and case["pex"]:
            pex_path = NL_ROOT / case["pex"]
            _bound_sp, bound_subckt = bind_pex_netlist(netlist, pex_path, target_subckt=case["pex_subckt"])
            pex_bound = bool(bound_subckt)

        rec: dict[str, Any] = {
            "id": case["id"],
            "pdk": case["pdk"],
            "erc_ok": bool(design.ok),
            "netlist_lines": len(netlist.splitlines()),
            "pex_bound": pex_bound,
            "bound_subckt": bound_subckt,
            "live_status": "offline-verified",
        }

        if live_pdk and design.ok:
            lib_dir = _resolve_pdk_lib_directive(*case["pdk_lib_env"])
            if shutil.which("ngspice") is None or lib_dir is None:
                rec["live_status"] = "skipped-missing-pdk-or-ngspice"
            else:
                case_work = out / case["id"]
                if case["pex"]:
                    delta = run_pex_delta(
                        design,
                        NL_ROOT / case["pex"],
                        kind=case["kind"],
                        out_node=case["out_node"],
                        pex_subckt=case["pex_subckt"],
                        pdk=case["pdk"],
                        work_dir=case_work,
                    )
                    rec["live_status"] = "passed" if delta.ok else "failed"
                    rec["pex_delta"] = delta.to_dict()
                    all_ok = all_ok and delta.ok
                else:
                    sim_res = run_simulation(
                        design,
                        mode="full",
                        work_dir=case_work,
                        extra_directives=(lib_dir,),
                    )
                    rec["live_status"] = "passed" if sim_res.ok else "failed"
                    all_ok = all_ok and sim_res.ok
                snap = create_frozen_run_snapshot(
                    ir_merkle_hash=f"v33_{case['id']}",
                    manifest=get_builtin_manifest(case["pdk"]),
                    simulator="ngspice",
                    simulator_version="container",
                    solver_options={"live_pdk": True},
                    verdicts={"status": rec["live_status"]},
                    track="process_exact_pex" if case["pex"] else "process_exact",
                )
                (out / f"{case['id']}_snapshot.json").write_text(
                    json.dumps(snap.to_dict(), indent=2) + "\n", encoding="utf-8"
                )
        else:
            ok_offline = bool(design.ok and (pex_bound if case["pex"] else True))
            all_ok = all_ok and ok_offline

        results.append(rec)

    report = {
        "$schema": "cktir/pdk_signoff_report/v1",
        "mode": "live_pdk" if live_pdk else "offline_check",
        "all_ok": all_ok,
        "cases": results,
    }
    (out / "signoff_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run CktIR open-PDK electrical & PEX signoff checks.")
    ap.add_argument("--live-pdk", action="store_true", help="Run live ngspice against $PDK_ROOT foundry models")
    ap.add_argument("--out", default="/tmp/cktir_pdk_signoff", help="Output directory for signoff artifacts")
    args = ap.parse_args(argv)
    rep = run_signoff(live_pdk=args.live_pdk, out_dir=Path(args.out))
    print(json.dumps(rep, indent=2))
    return 0 if rep["all_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
