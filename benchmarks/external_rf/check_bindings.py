"""Opt-in replay harness verifying external_rf PEX bindings match dry-run simulation decks."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from cktir.backend import emit_netlist
import sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from benchmarks.external_fetch import resolve_external_file
from cktir.import_spice import import_spice_file
from cktir.parser import load_design
from cktir.sim import run_simulation
from cktir.sim_pex import PexInterfaceError, _extract_subckt_blocks, bind_pex_netlist

MANIFEST_PATH = Path(__file__).resolve().parent / "sources.json"


def check_bindings(
    *,
    manifest_path: Path = MANIFEST_PATH,
    external_dir: Path | None = None,
    external_cache: Path | None = None,
) -> dict[str, Any]:
    """Replay every PEX binding in sources.json through bind_pex_netlist and run_simulation dry-run."""
    if external_dir is None and external_cache is None:
        raise ValueError("Provide --external-cache or --external-dir.")
    root_check = external_dir if external_dir is not None else external_cache
    assert root_check is not None
    if not root_check.is_dir():
        raise FileNotFoundError(f"External corpus directory/cache not found: '{root_check}'.")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    results: list[dict[str, Any]] = []
    mismatches: list[str] = []

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        for s_idx, src in enumerate(manifest.get("sources", [])):
            pdk = str(src.get("pdk") or "auto")
            src_libs = list(src.get("lib_paths") or [])
            for t_idx, item in enumerate(src.get("tasks", [])):
                if not item.get("pex_path"):
                    continue
                task_id = str(item["id"])
                top_mod = str(item["top_module"])
                pex_src = str(item.get("pex_subckt") or "")
                port_map = item.get("pex_port_map")

                sp_file = resolve_external_file(
                    src, str(item["spice_path"]), external_dir=external_dir, cache_dir=external_cache,
                    fetch=False, expected_sha256=str(item.get("sha256") or ""),
                )
                pex_file = resolve_external_file(
                    src, str(item["pex_path"]), external_dir=external_dir, cache_dir=external_cache,
                    fetch=False, expected_sha256=str(item.get("pex_sha256") or ""),
                )
                if sp_file is None or pex_file is None:
                    mismatches.append(f"{task_id}: missing cached input file")
                    results.append({"task_id": task_id, "status": "missing"})
                    continue

                wdir = td_path / f"b_{s_idx}_{t_idx}"
                lib_chunks = []
                for lp in [*src_libs, *list(item.get("lib_paths") or [])]:
                    lf = resolve_external_file(src, str(lp), external_dir=external_dir, cache_dir=external_cache, fetch=False)
                    if lf is None:
                        mismatches.append(f"{task_id}: missing cached library '{lp}'")
                        break
                    lib_chunks.append(lf.read_text(encoding="utf-8"))
                in_sp = sp_file
                if lib_chunks:
                    wdir.mkdir(parents=True, exist_ok=True)
                    in_sp = wdir / "_combined.spice"
                    in_sp.write_text("\n".join([*lib_chunks, sp_file.read_text(encoding="utf-8")]), encoding="utf-8")
                import_spice_file(in_sp, wdir, pdk_profile=pdk)
                design = load_design(wdir / f"{top_mod.lower()}.ckt.json")
                emitted = emit_netlist(design, backend="spice")

                low_deck: str | None = None
                low_reason: str | None = None
                try:
                    low_deck, _ = bind_pex_netlist(
                        emitted, pex_file, target_subckt=top_mod, pex_subckt=pex_src, port_map=port_map,
                    )
                except PexInterfaceError as exc:
                    low_reason = exc.reason

                sim_deck: str | None = None
                sim_reason: str | None = None
                try:
                    sim_res = run_simulation(
                        design, mode="dry-run", work_dir=wdir / "dry", pex_path=pex_file,
                        pex_subckt=top_mod, pex_source_subckt=pex_src, pex_port_map=port_map,
                    )
                    sim_deck = sim_res.netlist_path.read_text(encoding="utf-8")
                except PexInterfaceError as exc:
                    sim_reason = exc.reason

                if low_reason != sim_reason:
                    mismatches.append(f"{task_id}: bind reason={low_reason!r} != dry-run reason={sim_reason!r}")
                elif low_deck is not None and sim_deck is not None:
                    low_blk = _extract_subckt_blocks(low_deck).get(top_mod.lower())
                    sim_blk = _extract_subckt_blocks(sim_deck).get(top_mod.lower())
                    if low_blk != sim_blk:
                        mismatches.append(f"{task_id}: dry-run bound subckt body differs from bind_pex_netlist")

                results.append(
                    {
                        "task_id": task_id,
                        "verified": low_reason is None and sim_reason is None,
                        "reason": low_reason,
                    }
                )

    verified_count = sum(1 for r in results if r.get("verified"))
    rejected_count = sum(1 for r in results if r.get("reason") is not None)
    return {
        "total_pex_tasks": len(results),
        "verified": verified_count,
        "rejected": rejected_count,
        "mismatches": mismatches,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay external_rf PEX bindings through bind_pex_netlist and dry-run sim.")
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    parser.add_argument("--external-dir", type=Path, default=None)
    parser.add_argument("--external-cache", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        rep = check_bindings(
            manifest_path=args.manifest, external_dir=args.external_dir, external_cache=args.external_cache,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(rep, indent=2))
    if rep["mismatches"] or rep["verified"] != 8 or rep["rejected"] != 7:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
