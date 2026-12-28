"""Shared corpus loader pairing CktIR .ckt.json circuits with emitted Raw SPICE."""

from __future__ import annotations

import json
from pathlib import Path

from cktir.backend import SpiceBackend
from cktir.import_spice import format_ckt_dict, import_spice_file
from cktir.parser import load_design

from .schema import CorpusCircuit

BENCHMARKS_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_CORE_TASK_IDS: tuple[str, ...] = (
    "analog_ip/01_five_t_ota",
    "analog_ip/02_two_stage_miller_ota",
    "analog_ip/04_folded_cascode_ota",
    "analog_ip/07_beta_multiplier_ref",
    "analog_ip/08_bandgap_ref",
    "analog_ip/09_high_psrr_ldo",
    "analog_ip/10_strongarm_comparator",
    "sar_adc/bootstrap_sw",
)


def _load_manifest_entries(include_sar: bool) -> list[dict[str, str]]:
    manifest_path = BENCHMARKS_ROOT / "agent_eval" / "manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    allowed_suites = {"analog_ip", "sar_adc"} if include_sar else {"analog_ip"}
    return [t for t in data.get("tasks", []) if t.get("suite") in allowed_suites]


def load_benchmark_corpus(
    *,
    include_sar: bool = True,
    golden_root: Path | None = None,
    only_task_ids: set[str] | None = None,
) -> list[CorpusCircuit]:
    """Load paired CktIR + Raw SPICE circuits from built-in suites and optional golden PDK corpus."""
    backend = SpiceBackend()
    circuits: list[CorpusCircuit] = []

    for entry in _load_manifest_entries(include_sar=include_sar):
        task_id = entry["task_id"]
        if only_task_ids is not None and task_id not in only_task_ids:
            continue
        ckt_path = BENCHMARKS_ROOT / entry["path"]
        raw_ckt_text = ckt_path.read_text(encoding="utf-8")
        design = load_design(ckt_path)
        raw_spice_text = backend.emit_netlist(design)
        circuits.append(
            CorpusCircuit(
                circuit_id=task_id,
                suite=entry["suite"],
                module_name=entry["module"],
                source_path=ckt_path,
                raw_ckt_text=raw_ckt_text,
                raw_spice_text=raw_spice_text,
            )
        )

    if golden_root is not None:
        cmos_dir = golden_root / "cmos_pdk"
        if cmos_dir.is_dir():
            for sp_path in sorted(cmos_dir.glob("*/source.sp")):
                cid = f"cmos_pdk/{sp_path.parent.name}"
                if only_task_ids is not None and cid not in only_task_ids:
                    continue
                raw_spice_text = sp_path.read_text(encoding="utf-8", errors="ignore")
                try:
                    design = import_spice_file(sp_path)
                    mod_name = design.top or next(iter(design.modules))
                    raw_ckt_text = json.dumps(format_ckt_dict(design), indent=2)
                except Exception:
                    continue
                circuits.append(
                    CorpusCircuit(
                        circuit_id=cid,
                        suite="cmos_pdk",
                        module_name=mod_name,
                        source_path=sp_path,
                        raw_ckt_text=raw_ckt_text,
                        raw_spice_text=raw_spice_text,
                    )
                )

    return circuits
