"""Pre- vs. Post-Layout loaded AC verification harness for sky130_serdes_lf_5g (R4)."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import sys
from pathlib import Path as _Path
_ROOT = str(_Path(__file__).resolve().parents[2])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from benchmarks.external_fetch import resolve_external_file
from cktir.import_spice import import_spice_file
from cktir.parser import load_design
from cktir.raw_parser import RawFile, parse_raw_file
from cktir.sim import run_simulation
from cktir.sim_pex import PexInterfaceError

ROOT = Path(__file__).resolve().parent
MANIFEST_PATH = ROOT / "sources.json"
TASK_ID = "sky130_serdes_lf_5g"
EXPECTED_MIM_MODEL = "sky130_fd_pr__cap_mim_m3_1"
EXPECTED_MIM_COUNT = 6

PROBE_FREQS_HZ = (10e3, 250e6, 500e6)
LIMIT_GAIN_10K_ABS_DB = 0.5
LIMIT_HF_DELTA_ABS_DB = 3.0
LIMIT_F3DB_DELTA_PCT = 20.0

_MIM_X_RE = re.compile(r"^\s*X\S+.*\bsky130_fd_pr__cap_mim_m3_1\b", re.IGNORECASE | re.MULTILINE)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def count_mim_subckt_calls(deck: str) -> int:
    """Count X-prefixed sky130_fd_pr__cap_mim_m3_1 subcircuit calls in a SPICE deck."""
    return len(_MIM_X_RE.findall(deck))


def _interp_log_freq(freqs: Sequence[float], vals: Sequence[float], target_hz: float) -> float:
    """Linearly interpolate vals(f) in log10(f) without extrapolation."""
    if len(freqs) < 2 or len(freqs) != len(vals):
        raise ValueError("AC trace must have at least 2 matching frequency/value points.")
    if any(not math.isfinite(f) or f <= 0.0 for f in freqs) or any(not math.isfinite(v) for v in vals):
        raise ValueError("AC trace contains non-finite or non-positive frequency/value samples.")
    for i in range(1, len(freqs)):
        if freqs[i] <= freqs[i - 1]:
            raise ValueError("AC frequency axis must be strictly increasing.")
    if target_hz < freqs[0] * (1.0 - 1e-12) or target_hz > freqs[-1] * (1.0 + 1e-12):
        raise ValueError(f"Target frequency {target_hz:g} Hz lies outside swept range [{freqs[0]:g}, {freqs[-1]:g}] Hz.")
    if target_hz <= freqs[0]:
        return float(vals[0])
    if target_hz >= freqs[-1]:
        return float(vals[-1])
    lt = math.log10(target_hz)
    for i in range(len(freqs) - 1):
        f0, f1 = freqs[i], freqs[i + 1]
        if f0 <= target_hz <= f1:
            l0, l1 = math.log10(f0), math.log10(f1)
            frac = (lt - l0) / (l1 - l0)
            return float(vals[i] + frac * (vals[i + 1] - vals[i]))
    raise ValueError(f"Failed to bracket target frequency {target_hz:g} Hz.")


def extract_ac_filter_metrics(raw: RawFile, *, out_node: str = "vctrl", in_node: str = "vctrl_cp") -> dict[str, float]:
    """Compute 20*log10|V(out)/V(in)| at 10 kHz, 250 MHz, 500 MHz and first downward -3 dB crossing."""
    ac = raw.find_plot("ac")
    if ac is None:
        raise ValueError("No AC Analysis plot found in raw file.")
    f_key = next((k for k in ac.data if k.lower() in ("frequency", "freq")), None)
    if f_key is None:
        raise ValueError("No frequency vector found in AC plot.")

    def _find(node: str) -> list[complex]:
        nl = node.strip().lower()
        for k, v in ac.data.items():
            if k.lower() in (nl, f"v({nl})"):
                return [complex(x) for x in v]
        raise ValueError(f"Node '{node}' not found in AC plot.")

    freqs = [float(abs(x)) for x in ac.data[f_key]]
    vout, vin = _find(out_node), _find(in_node)
    if len(freqs) != len(vout) or len(freqs) != len(vin) or len(freqs) < 2:
        raise ValueError("Mismatched or insufficient AC vector lengths.")

    gains_db: list[float] = []
    for vo, vi in zip(vout, vin, strict=True):
        mag_in = abs(vi)
        mag_out = abs(vo)
        if not (math.isfinite(mag_in) and math.isfinite(mag_out)) or mag_in <= 0.0 or mag_out <= 0.0:
            raise ValueError("Non-finite or zero AC transfer magnitude.")
        gains_db.append(20.0 * math.log10(mag_out / mag_in))

    g10k = _interp_log_freq(freqs, gains_db, 10e3)
    g250m = _interp_log_freq(freqs, gains_db, 250e6)
    g500m = _interp_log_freq(freqs, gains_db, 500e6)
    target_db = g10k - 3.0

    f3db: float | None = None
    for i in range(len(freqs) - 1):
        if freqs[i + 1] < 10e3:
            continue
        y0, y1 = gains_db[i], gains_db[i + 1]
        if y0 >= target_db > y1:
            frac = (target_db - y0) / (y1 - y0)
            lf = math.log10(freqs[i]) + frac * (math.log10(freqs[i + 1]) - math.log10(freqs[i]))
            f3db = 10.0**lf
            break
    if f3db is None or not math.isfinite(f3db):
        raise ValueError("No downward -3 dB crossing found below 10 kHz reference gain.")

    return {
        "gain_10k_db": round(g10k, 6),
        "gain_250m_db": round(g250m, 6),
        "gain_500m_db": round(g500m, 6),
        "f3db_hz": round(f3db, 3),
    }


def _find_sky130_lib(pdk_root: Path | None) -> Path | None:
    if pdk_root is None:
        return None
    for rel in (
        Path("sky130A/libs.tech/ngspice/sky130.lib.spice"),
        Path("libs.tech/ngspice/sky130.lib.spice"),
        Path("sky130.lib.spice"),
    ):
        cand = pdk_root / rel
        if cand.is_file():
            return cand.resolve()
    return None


def _build_ac_wrapper(dut_deck: str, lib_spice: Path | None) -> str:
    body = [ln for ln in dut_deck.splitlines() if ln.strip().lower() != ".end"]
    lib_line = f'.lib "{lib_spice}" tt' if lib_spice is not None else "* [dry-run] sky130.lib.spice tt"
    wrapper = [
        "* SKY130 5G programmable loop filter loaded AC testbench (R4)",
        lib_line,
        ".temp 27",
        *body,
        "V_VDD vdd 0 DC 1.8",
        "V_VSS vss 0 DC 0",
        "V_SEL0 rz_sel0 0 DC 0",
        "V_SEL1 rz_sel1 0 DC 1.8",
        "V_IN vctrl_cp vss DC 0.9 AC 1",
        "C_LOAD vctrl vss 210f",
        "X_DUT vctrl_cp vctrl rz_sel0 rz_sel1 vdd vss lf_5g_prog_pdk",
        ".ac dec 100 10k 2g",
        ".end",
    ]
    return "\n".join(wrapper) + "\n"


def _detect_ngspice_version(binary: str) -> str:
    try:
        cp = subprocess.run([binary, "-v"], capture_output=True, text=True, timeout=10, check=False)
        first = (cp.stdout or cp.stderr or "").strip().splitlines()
        return first[0] if first else "unknown"
    except Exception:
        return "unknown"


def _evaluate_limits(pre: dict[str, float], post: dict[str, float]) -> tuple[dict[str, float], list[str]]:
    deltas = {
        "delta_gain_10k_db": round(post["gain_10k_db"] - pre["gain_10k_db"], 6),
        "delta_gain_250m_db": round(post["gain_250m_db"] - pre["gain_250m_db"], 6),
        "delta_gain_500m_db": round(post["gain_500m_db"] - pre["gain_500m_db"], 6),
        "delta_f3db_hz": round(post["f3db_hz"] - pre["f3db_hz"], 3),
        "delta_f3db_pct": round(100.0 * (post["f3db_hz"] - pre["f3db_hz"]) / pre["f3db_hz"], 4),
    }
    violations: list[str] = []
    if abs(pre["gain_10k_db"]) > LIMIT_GAIN_10K_ABS_DB:
        violations.append(f"pre gain_10k_db={pre['gain_10k_db']} exceeds ±{LIMIT_GAIN_10K_ABS_DB} dB")
    if abs(post["gain_10k_db"]) > LIMIT_GAIN_10K_ABS_DB:
        violations.append(f"post gain_10k_db={post['gain_10k_db']} exceeds ±{LIMIT_GAIN_10K_ABS_DB} dB")
    if abs(deltas["delta_gain_250m_db"]) > LIMIT_HF_DELTA_ABS_DB:
        violations.append(f"delta_gain_250m_db={deltas['delta_gain_250m_db']} exceeds ±{LIMIT_HF_DELTA_ABS_DB} dB")
    if abs(deltas["delta_gain_500m_db"]) > LIMIT_HF_DELTA_ABS_DB:
        violations.append(f"delta_gain_500m_db={deltas['delta_gain_500m_db']} exceeds ±{LIMIT_HF_DELTA_ABS_DB} dB")
    if abs(deltas["delta_f3db_pct"]) > LIMIT_F3DB_DELTA_PCT:
        violations.append(f"delta_f3db_pct={deltas['delta_f3db_pct']}% exceeds ±{LIMIT_F3DB_DELTA_PCT}%")
    return deltas, violations


def run_case(
    cache: Path | None,
    pdk_root: Path | None,
    out: Path,
    *,
    strict_live: bool = False,
    external_dir: Path | None = None,
    manifest_path: Path = MANIFEST_PATH,
    ngspice_bin: str | None = None,
) -> dict[str, Any]:
    """Prepare and optionally run loaded AC pre- vs. post-layout simulation for sky130_serdes_lf_5g."""
    out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    src = next((s for s in manifest.get("sources", []) if s.get("id") == "sky130_serdes_5g"), None)
    item = next((t for t in (src or {}).get("tasks", []) if t.get("id") == TASK_ID), None)

    base_report: dict[str, Any] = {
        "$schema": "cktir/sky130_lf/v1",
        "task_id": TASK_ID,
        "status": "invalid",
        "reason": None,
        "source_commit": str((src or {}).get("commit") or ""),
        "input_sha256": {},
        "deck_sha256": {},
        "mim_call_counts": {"pre": 0, "post": 0},
        "model_revision": None,
        "simulator_version": None,
        "bias": {"corner": "tt", "temp_c": 27.0, "vdd_v": 1.8, "vss_v": 0.0, "rz_sel": "10", "vctrl_cp_dc_v": 0.9, "ac_v": 1.0},
        "load": {"node": "vctrl", "c_load_f": 210e-15},
        "sweep": {"type": "dec", "points_per_dec": 100, "start_hz": 10e3, "stop_hz": 2e9},
        "pre": None,
        "post": None,
        "deltas": None,
    }

    def _finish(rep: dict[str, Any]) -> dict[str, Any]:
        (out / "report.json").write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
        return rep

    if src is None or item is None:
        base_report["reason"] = f"Task '{TASK_ID}' not found in manifest '{manifest_path}'."
        return _finish(base_report)

    sp_file = resolve_external_file(
        src, str(item["spice_path"]), external_dir=external_dir, cache_dir=cache,
        fetch=False, expected_sha256=str(item.get("sha256") or ""),
    )
    pex_file = resolve_external_file(
        src, str(item["pex_path"]), external_dir=external_dir, cache_dir=cache,
        fetch=False, expected_sha256=str(item.get("pex_sha256") or ""),
    )
    if sp_file is None or pex_file is None:
        base_report["reason"] = "Missing cached schematic or PEX SPICE input for sky130_serdes_lf_5g."
        return _finish(base_report)

    lib_chunks: list[str] = []
    for lp in [*list(src.get("lib_paths") or []), *list(item.get("lib_paths") or [])]:
        lf = resolve_external_file(src, str(lp), external_dir=external_dir, cache_dir=cache, fetch=False)
        if lf is None:
            base_report["reason"] = f"Missing cached library file '{lp}'."
            return _finish(base_report)
        lib_chunks.append(lf.read_text(encoding="utf-8"))

    sp_text = sp_file.read_text(encoding="utf-8")
    pex_text = pex_file.read_text(encoding="utf-8")
    base_report["input_sha256"] = {"schematic": _sha256_text(sp_text), "pex": _sha256_text(pex_text)}

    top_mod = str(item["top_module"])
    pex_src = str(item.get("pex_subckt") or "")
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        combined = td_path / "_combined.spice"
        combined.write_text("\n".join([*lib_chunks, sp_text]), encoding="utf-8")
        import_spice_file(combined, td_path, pdk_profile=str(src.get("pdk") or "sky130"))
        design = load_design(td_path / f"{top_mod.lower()}.ckt.json")
        if not design.ok:
            base_report["reason"] = "Imported schematic failed CktIR validation."
            return _finish(base_report)
        try:
            pre_dry = run_simulation(design, mode="dry-run", work_dir=td_path / "pre_dry")
            post_dry = run_simulation(
                design, mode="dry-run", work_dir=td_path / "post_dry",
                pex_path=pex_file, pex_subckt=top_mod, pex_source_subckt=pex_src,
            )
        except (PexInterfaceError, FileNotFoundError, ValueError) as exc:
            base_report["reason"] = f"PEX dry-run binding failed: {exc}"
            return _finish(base_report)

        pre_dut = pre_dry.netlist_path.read_text(encoding="utf-8")
        post_dut = post_dry.netlist_path.read_text(encoding="utf-8")

    pre_mim, post_mim = count_mim_subckt_calls(pre_dut), count_mim_subckt_calls(post_dut)
    base_report["mim_call_counts"] = {"pre": pre_mim, "post": post_mim}
    if pre_mim != EXPECTED_MIM_COUNT or post_mim != EXPECTED_MIM_COUNT:
        base_report["reason"] = f"Expected {EXPECTED_MIM_COUNT} X-prefixed {EXPECTED_MIM_MODEL} calls per side, got pre={pre_mim}, post={post_mim}."
        return _finish(base_report)

    lib_spice = _find_sky130_lib(pdk_root)
    pre_tb = _build_ac_wrapper(pre_dut, lib_spice)
    post_tb = _build_ac_wrapper(post_dut, lib_spice)
    (out / "pre_tb.sp").write_text(pre_tb, encoding="utf-8")
    (out / "post_tb.sp").write_text(post_tb, encoding="utf-8")
    base_report["deck_sha256"] = {"pre": _sha256_text(pre_tb), "post": _sha256_text(post_tb)}

    if not strict_live:
        base_report["status"] = "prepared"
        return _finish(base_report)

    sim_bin = ngspice_bin or shutil.which("ngspice")
    if not sim_bin:
        base_report["reason"] = "ngspice binary not found on PATH for --strict-live."
        return _finish(base_report)
    if lib_spice is None:
        base_report["reason"] = f"SKY130 model library sky130.lib.spice not found under pdk_root={pdk_root!r}."
        return _finish(base_report)

    base_report["model_revision"] = _sha256_text(lib_spice.read_text(encoding="utf-8"))[:16]
    base_report["simulator_version"] = _detect_ngspice_version(sim_bin)
    spinit_src = lib_spice.parent / "spinit"
    spinit_text = (
        spinit_src.read_text(encoding="utf-8")
        if spinit_src.is_file()
        else "set ngbehavior=hsa\nset ng_nomodcheck\nset skywaterpdk\noption noinit\noption klu\n"
    )
    (out / ".spiceinit").write_text(spinit_text, encoding="utf-8")

    meas: dict[str, dict[str, float]] = {}
    for side in ("pre", "post"):
        deck_path = out / f"{side}_tb.sp"
        raw_path = out / f"{side}.raw"
        log_path = out / f"{side}.log"
        cp = subprocess.run(
            [sim_bin, "-b", "-r", str(raw_path), "-o", str(log_path), str(deck_path)],
            cwd=str(out), capture_output=True, text=True, timeout=300, check=False,
        )
        if cp.returncode != 0 or not raw_path.is_file():
            base_report["reason"] = f"ngspice {side} simulation failed (rc={cp.returncode})."
            return _finish(base_report)
        try:
            meas[side] = extract_ac_filter_metrics(parse_raw_file(raw_path))
        except (ValueError, KeyError, OSError) as exc:
            base_report["reason"] = f"{side} AC metric extraction invalid: {exc}"
            return _finish(base_report)

    deltas, violations = _evaluate_limits(meas["pre"], meas["post"])
    base_report["pre"] = meas["pre"]
    base_report["post"] = meas["post"]
    base_report["deltas"] = deltas
    if violations:
        base_report["status"] = "failed"
        base_report["reason"] = "; ".join(violations)
    else:
        base_report["status"] = "passed"
    return _finish(base_report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run SKY130 5G loop-filter pre/post loaded AC verification (R4).")
    parser.add_argument("--external-cache", type=Path, default=None)
    parser.add_argument("--external-dir", type=Path, default=None)
    parser.add_argument("--pdk-root", type=Path, default=None)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--strict-live", action="store_true")
    args = parser.parse_args(argv)

    rep = run_case(
        args.external_cache, args.pdk_root, args.out,
        strict_live=bool(args.strict_live and not args.dry_run),
        external_dir=args.external_dir,
    )
    print(json.dumps(rep, indent=2))
    if rep["status"] in ("passed", "prepared"):
        return 0
    if rep["status"] == "failed":
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
