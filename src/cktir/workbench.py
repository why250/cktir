"""Workbench Micro-Kernel providing Web == CLI == MCP parity and three-zone storage isolation."""
from __future__ import annotations

import json
import shutil
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .backend import emit_netlist
from .fmt import parse_eng_number
from .gmid import audit_dc_op_soa, characterize_pdk_gmid_lut, load_gmid_lut, size_mosfet_gmid
from .import_spice import import_spice_file
from .index import build_design_index, build_directory_index, format_index_text
from .measure import measure_raw_file
from .parser import load_design
from .refactor import rename_net, set_device_params, transact_edits
from .render_svg import compile_schematic
from .sim import CornerSpec, run_pvt_batch, run_simulation
from .svs import check_svs


class WorkbenchKernel:
    """Shared stateless/isolated Python kernel for CLI, MCP, and Local Web UI."""

    def __init__(self, *, state_dir: str | Path | None = None) -> None:
        self.state_dir = Path(state_dir) if state_dir else Path.home() / ".cktir"
        self.cache_dir = self.state_dir / "cache"
        self.trash_dir = self.state_dir / "trash"
        self.luts_dir = self.state_dir / "luts"
        self.ledger_path = self.state_dir / "ledger.jsonl"

    def _ensure_state_dirs(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.trash_dir.mkdir(parents=True, exist_ok=True)

    def _record_ledger(self, action: str, details: dict[str, Any]) -> None:
        self._ensure_state_dirs()
        entry = {
            "ts": datetime.now(UTC).isoformat(),
            "action": action,
            "details": details,
        }
        with self.ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    # --- Reversible domain-aware trash (Zone 2 isolation) ---

    def soft_delete(self, file_path: str | Path) -> Path:
        """Move a project file into ~/.cktir/trash/ with a manifest for one-step restore."""
        src = Path(file_path).resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Cannot soft-delete missing file: {src}")
        self._ensure_state_dirs()
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        dest = self.trash_dir / f"{stamp}__{src.name}"
        shutil.move(str(src), str(dest))
        meta = dest.with_suffix(dest.suffix + ".trash.json")
        meta.write_text(json.dumps({"original_path": str(src), "trashed_at": stamp}, indent=2) + "\n", encoding="utf-8")
        self._record_ledger("soft_delete", {"original": str(src), "trashed": str(dest)})
        return dest

    def restore_from_trash(self, trashed_path: str | Path) -> Path:
        """Restore a previously soft-deleted file back to its original path."""
        src = Path(trashed_path)
        meta = src.with_suffix(src.suffix + ".trash.json")
        if not src.is_file() or not meta.is_file():
            raise FileNotFoundError(f"Trash item or metadata missing for: {src}")
        info = json.loads(meta.read_text(encoding="utf-8"))
        original = Path(info["original_path"])
        original.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(original))
        meta.unlink(missing_ok=True)
        self._record_ledger("restore_from_trash", {"restored": str(original)})
        return original

    # --- Unified Kernel Operations (CLI == MCP == Web) ---

    def validate(self, file_path: str | Path, *, strict: bool = False) -> dict[str, Any]:
        design = load_design(file_path)
        has_warnings = any(d.severity == "warning" for d in design.diagnostics)
        passed = design.ok and (not strict or not has_warnings)
        return {
            "ok": passed,
            "root": design.root.name,
            "modules": sorted(design.modules),
            "diagnostics": [d.to_dict() for d in design.diagnostics],
        }

    def netlist(
        self,
        file_path: str | Path,
        *,
        backend: str = "spice",
        output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        design = load_design(file_path)
        text = emit_netlist(design, backend=backend)
        if output_path:
            out = Path(output_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            return {
                "root": design.root.name,
                "backend": backend,
                "output_path": str(out),
                "bytes": len(text.encode("utf-8")),
            }
        return {"root": design.root.name, "backend": backend, "netlist": text}

    def render_svg(
        self,
        file_path: str | Path,
        *,
        module: str = "",
        dc_op: Mapping[str, float] | None = None,
        output_path: str | Path | None = None,
    ) -> dict[str, Any]:
        design = load_design(file_path)
        target = design.modules[module] if module else design.root
        compiled = compile_schematic(target, dc_op=dc_op)
        result: dict[str, Any] = {
            "module": target.name,
            "motifs": [m.kind for m in compiled.motifs],
            "metrics": {
                "device_count": compiled.metrics.device_count,
                "instance_count": compiled.metrics.instance_count,
                "device_overlaps": compiled.metrics.device_overlaps,
                "layout_score": compiled.metrics.layout_score,
            },
        }
        if output_path:
            out = Path(output_path)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(compiled.svg, encoding="utf-8")
            result["output_path"] = str(out)
            result["bytes"] = len(compiled.svg.encode("utf-8"))
        else:
            result["svg"] = compiled.svg
        return result

    def index(self, path: str | Path) -> dict[str, Any]:
        p = Path(path)
        entries = build_directory_index(p) if p.is_dir() else build_design_index(load_design(p))
        return {
            "count": len(entries),
            "text": format_index_text(entries),
            "entries": [e.to_dict() for e in entries],
        }

    def svs(self, file_a: str | Path, file_b: str | Path, *, allow_port_rename: bool = False) -> dict[str, Any]:
        return check_svs(load_design(file_a), load_design(file_b), allow_port_rename=allow_port_rename).to_dict()

    def set_device(
        self,
        file_path: str | Path,
        ref: str,
        updates: dict[str, str],
        *,
        sync_match: bool = True,
    ) -> dict[str, Any]:
        res = set_device_params(file_path, ref, updates, sync_match=sync_match)
        self._record_ledger("set_device", res.to_dict())
        return res.to_dict()

    def rename_net(self, file_path: str | Path, old_net: str, new_net: str) -> dict[str, Any]:
        res = rename_net(file_path, old_net, new_net)
        self._record_ledger("rename_net", res.to_dict())
        return res.to_dict()

    def transact(
        self,
        file_path: str | Path,
        ops: Sequence[dict[str, Any]],
        *,
        expected_merkle: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        res = transact_edits(file_path, ops, expected_merkle=expected_merkle, dry_run=dry_run)
        payload = res.to_dict()
        if res.applied:
            self._record_ledger(
                "transact",
                {
                    "file": str(res.file),
                    "previous_merkle": res.previous_merkle,
                    "new_merkle": res.new_merkle,
                    "updated_targets": res.updated_targets,
                },
            )
        return payload

    def audit_soa(
        self,
        file_path: str | Path,
        dc_op_nodes: Mapping[str, float],
        *,
        pdk: str = "sky130",
        min_sat_margin: float = 0.05,
        instance_prefix: str = "",
    ) -> dict[str, Any]:
        design = load_design(file_path)
        return audit_dc_op_soa(
            design.root, dc_op_nodes, pdk=pdk, min_sat_margin=min_sat_margin, instance_prefix=instance_prefix
        ).to_dict()

    def size_gmid(
        self,
        *,
        kind: str,
        gm_over_id: float,
        id_str: str,
        l_str: str,
        pdk: str = "sky130",
    ) -> dict[str, Any]:
        id_a = parse_eng_number(id_str)
        l_m = parse_eng_number(l_str)
        if id_a is None or l_m is None:
            raise ValueError(f"Invalid numeric values: id='{id_str}', l='{l_str}'.")
        lut = load_gmid_lut(pdk, cache_dir=self.luts_dir)
        return size_mosfet_gmid(kind=kind, gm_over_id=gm_over_id, id_a=id_a, l_m=l_m, pdk=pdk, lut=lut).to_dict()

    def measure(
        self,
        raw_path: str | Path,
        *,
        out_node: str = "",
        in_node: str = "",
        kind: str = "ac",
        supply_source: str = "v_dd",
        supply_node: str = "vdd",
        settle_tol: float = 0.01,
        step_time: float = 0.0,
        f_min: float | None = None,
        f_max: float | None = None,
        spot_freq_hz: float | None = None,
        gain_db: float = 0.0,
        f_band_hz: float = 1e6,
        specs: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        from .measure import evaluate_specs, measure_noise, measure_psrr_cmrr, measure_transient_step

        k = kind.strip().lower()
        if k == "ac":
            report = measure_raw_file(
                raw_path,
                out_node=out_node,
                in_node=in_node,
                supply_source=supply_source,
                supply_node=supply_node,
            )
            if specs:
                ac = report.get("ac") or {}
                meas = {
                    "dc_gain_db": ac.get("dc_gain_db"),
                    "bw_3db_hz": ac.get("bw_3db_hz"),
                    "ugbw_hz": ac.get("ugbw_hz"),
                    "phase_margin_deg": ac.get("phase_margin_deg"),
                    "dc_power_w": report.get("dc_power_w"),
                }
                report["spec_report"] = evaluate_specs(specs, meas, run_complete=True)
            return report
        if k == "tran":
            m = measure_transient_step(raw_path, out_node=out_node, settle_tol=settle_tol, step_time=step_time)
            out: dict[str, Any] = {"kind": "tran", "metrics": m.to_dict()}
            if specs:
                out["spec_report"] = evaluate_specs(specs, m.to_spec_measurements(), run_complete=m.n_samples > 0)
            return out
        if k == "noise":
            m = measure_noise(raw_path, f_min=f_min, f_max=f_max, spot_freq_hz=spot_freq_hz)
            out = {"kind": "noise", "metrics": m.to_dict()}
            if specs:
                out["spec_report"] = evaluate_specs(specs, m.to_spec_measurements(), run_complete=m.n_points > 0)
            return out
        if k in ("psrr", "cmrr"):
            m = measure_psrr_cmrr(
                raw_path,
                out_node=out_node,
                in_node=in_node,
                gain_db=gain_db,
                f_band_hz=f_band_hz,
                kind=k,
            )
            out = {"kind": k, "metrics": m.to_dict()}
            if specs:
                out["spec_report"] = evaluate_specs(specs, m.to_spec_measurements(), run_complete=m.n_points > 0)
            return out
        raise ValueError(f"Unsupported measure kind '{kind}'. Expected one of: ac, tran, noise, psrr, cmrr.")

    def import_spice(self, spice_path: str | Path, out_dir: str | Path) -> dict[str, Any]:
        written = import_spice_file(spice_path, out_dir)
        self._record_ledger("import_spice", {"source": str(spice_path), "written": [str(p) for p in written]})
        return {"written": [str(p) for p in written]}

    def sim(
        self,
        file_path: str | Path,
        *,
        mode: str = "full",
        simulator: str = "ngspice",
        backend: str = "spice",
        work_dir: str | Path | None = None,
        timeout_sec: float = 120.0,
        save_nodes: Sequence[str] | None = None,
        uic: bool = False,
        temp_c: float | None = None,
    ) -> dict[str, Any]:
        design = load_design(file_path)
        res = run_simulation(
            design,
            mode=mode,
            simulator=simulator,
            backend=backend,
            work_dir=work_dir,
            timeout_sec=timeout_sec,
            save_nodes=save_nodes,
            uic=uic,
            temp_c=temp_c,
        )
        self._record_ledger("sim", {"module": res.module, "mode": res.mode, "ok": res.ok})
        return res.to_dict()

    def sim_batch(
        self,
        file_path: str | Path,
        corners: Sequence[dict[str, Any]],
        *,
        mode: str = "full",
        simulator: str = "ngspice",
        backend: str = "spice",
        work_dir: str | Path | None = None,
        max_workers: int = 4,
        timeout_sec: float = 60.0,
        save_nodes: Sequence[str] | None = None,
        uic: bool = False,
    ) -> dict[str, Any]:
        design = load_design(file_path)
        specs = [
            CornerSpec(
                name=str(c["name"]),
                temp_c=float(c.get("temp_c", 27.0)),
                vdd_scale=float(c.get("vdd_scale", 1.0)),
                corner=str(c.get("corner", "tt")),
                extra_directives=tuple(str(d) for d in (c.get("extra_directives") or ())),
            )
            for c in corners
        ]
        res = run_pvt_batch(
            design,
            specs,
            mode=mode,
            simulator=simulator,
            backend=backend,
            work_dir=work_dir,
            max_workers=max_workers,
            timeout_sec=timeout_sec,
            save_nodes=save_nodes,
            uic=uic,
        )
        self._record_ledger(
            "sim_batch",
            {"module": res.module, "total": res.total_corners, "passed": res.passed_corners, "ok": res.ok},
        )
        return res.to_dict()

    def char_pdk(
        self,
        *,
        pdk: str = "sky130",
        corner: str = "tt",
        temp_c: float = 27.0,
        vds_v: float = 0.9,
        vbs_v: float = 0.0,
        l_grid: Sequence[str] = ("180n", "360n", "500n"),
        pdk_root: str | Path | None = None,
        simulator: str = "ngspice",
    ) -> dict[str, Any]:
        parsed_l: list[float] = []
        for item in l_grid:
            val = parse_eng_number(str(item))
            if val is None or val <= 0:
                raise ValueError(f"Invalid channel length '{item}' in l_grid.")
            parsed_l.append(val)
        lut, saved = characterize_pdk_gmid_lut(
            pdk=pdk,
            corner=corner,
            temp_c=temp_c,
            vds_v=vds_v,
            vbs_v=vbs_v,
            l_grid=parsed_l,
            pdk_root=pdk_root,
            simulator=simulator,
            cache_dir=self.luts_dir,
        )
        self._record_ledger("char_pdk", {"pdk": lut.pdk, "corner": lut.corner, "path": str(saved)})
        return {
            "pdk": lut.pdk,
            "corner": lut.corner,
            "temp_c": lut.temp_c,
            "vbs_v": lut.vbs_v,
            "schema_version": lut.schema_version,
            "pdk_source": lut.pdk_source,
            "l_grid": list(lut.l_grid),
            "nmos_points": {k: len(v) for k, v in lut.nmos_tables.items()},
            "pmos_points": {k: len(v) for k, v in lut.pmos_tables.items()},
            "lut_path": str(saved) if saved else None,
        }

    def measure_adc(
        self,
        raw_path: str | Path,
        *,
        signal_node: str,
        clk_node: str = "",
        fs_hz: float = 1.0,
        threshold: float = 0.9,
        window: str = "hann",
        specs: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        from .measure import evaluate_specs, measure_transient_adc

        metrics = measure_transient_adc(
            raw_path,
            signal_node=signal_node,
            clk_node=clk_node,
            fs_hz=fs_hz,
            threshold=threshold,
            window=window,
        )
        res: dict[str, Any] = {"ok": metrics.n_fft > 0, "metrics": metrics.to_dict()}
        if specs:
            spec_res = evaluate_specs(specs, metrics.to_spec_measurements(), run_complete=metrics.n_fft > 0)
            res["spec_report"] = spec_res
            res["ok"] = bool(spec_res.get("all_passed", False))
        self._record_ledger("measure_adc", {"raw_path": str(raw_path), "enob": metrics.enob, "ok": res["ok"]})
        return res

    def size_loop(
        self,
        file_path: str | Path,
        ref: str,
        *,
        kind: str = "nmos",
        gm_over_id: float = 12.0,
        id_str: str = "50u",
        l_str: str = "180n",
        pdk: str = "sky130",
        sync_match: bool = True,
        run_sim: bool = False,
        work_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        sizing = self.size_gmid(kind=kind, gm_over_id=gm_over_id, id_str=id_str, l_str=l_str, pdk=pdk)
        patch = self.set_device(
            file_path,
            ref,
            {"w": str(sizing["w_formatted"]), "l": l_str},
            sync_match=sync_match,
        )
        val = self.validate(file_path)
        sim_res = None
        if run_sim and val.get("ok"):
            sim_res = self.sim(file_path, mode="op", work_dir=work_dir)
        ok = bool(patch.get("ok", True)) and bool(val.get("ok")) and (True if sim_res is None else bool(sim_res.get("ok")))
        self._record_ledger("size_loop", {"file": str(file_path), "ref": ref, "w": sizing["w_formatted"], "ok": ok})
        return {
            "ok": ok,
            "ref": ref,
            "sizing": sizing,
            "patch": patch,
            "validation_ok": bool(val.get("ok")),
            "sim": sim_res,
        }

    def monte_carlo(
        self,
        file_path: str | Path,
        spreads: Sequence[dict[str, Any]],
        *,
        n_runs: int = 10,
        seed: int = 42,
        out_node: str = "",
        in_node: str = "",
        dc_node: str = "",
        offset_nodes: tuple[str, str] | None = None,
        specs: Sequence[dict[str, Any]] | None = None,
        work_dir: str | Path | None = None,
        max_workers: int = 4,
    ) -> dict[str, Any]:
        from .sim import ParamSpread, run_monte_carlo

        design = load_design(file_path)
        if not design.ok:
            return {"ok": False, "error": "Design failed validation."}
        ps = [
            ParamSpread(
                name=str(s["name"]),
                nominal=float(s["nominal"]),
                rel_sigma=float(s.get("rel_sigma", 0.0)),
                abs_sigma=float(s.get("abs_sigma", 0.0)),
            )
            for s in spreads
        ]
        res = run_monte_carlo(
            design,
            ps,
            n_runs=n_runs,
            seed=seed,
            out_node=out_node,
            in_node=in_node,
            dc_node=dc_node,
            offset_nodes=offset_nodes,
            specs=specs,
            work_dir=work_dir,
            max_workers=max_workers,
        )
        self._record_ledger(
            "monte_carlo",
            {"module": res.module, "n_runs": res.n_runs, "yield_pct": res.yield_pct, "ok": res.ok},
        )
        return res.to_dict()

    def optimize_specs(
        self,
        file_path: str | Path,
        *,
        param_name: str,
        lo: float,
        hi: float,
        out_node: str,
        specs: Sequence[dict[str, Any]],
        in_node: str = "",
        max_iters: int = 6,
        log_space: bool = True,
        work_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        """Closed-loop multi-iteration parameter search: patch -> ngspice -> measure -> @spec until converged."""
        import math

        from .fmt import format_ckt_dict, normalize_eng_number
        from .measure import evaluate_specs, measure_raw_file

        target = Path(file_path)
        if lo <= 0 and log_space:
            log_space = False
        steps = max(2, min(max_iters, 20))
        if log_space:
            log_lo, log_hi = math.log10(lo), math.log10(hi)
            grid = [10.0 ** (log_lo + (log_hi - log_lo) * i / (steps - 1)) for i in range(steps)]
        else:
            grid = [lo + (hi - lo) * i / (steps - 1) for i in range(steps)]

        base_work = Path(work_dir) if work_dir else self.cache_dir / f"opt_{target.stem}"
        history: list[dict[str, Any]] = []
        best_val: float | None = None
        best_passed_count = -1
        converged = False

        for idx, val in enumerate(grid):
            doc = json.loads(target.read_text(encoding="utf-8"))
            params = dict(doc.get("params") or {})
            val_str = normalize_eng_number(f"{val:.6g}")
            params[param_name] = val_str
            doc["params"] = params
            target.write_text(json.dumps(format_ckt_dict(doc, normalize_numbers=True), indent=2) + "\n", encoding="utf-8")

            sim_res = self.sim(target, mode="full", work_dir=base_work / f"iter_{idx:02d}")
            meas: dict[str, float | None] = {}
            if sim_res.get("ok") and sim_res.get("raw_path"):
                rep = measure_raw_file(sim_res["raw_path"], out_node=out_node, in_node=in_node)
                ac = rep.get("ac") or {}
                meas["dc_gain_db"] = ac.get("dc_gain_db")
                meas["bw_3db_hz"] = ac.get("bw_3db_hz")
                meas["ugbw_hz"] = ac.get("ugbw_hz")
                meas["phase_margin_deg"] = ac.get("phase_margin_deg")
                meas["dc_power_w"] = rep.get("dc_power_w")

            verdict = evaluate_specs(specs, meas, run_complete=bool(sim_res.get("ok")))
            passed_cnt = sum(1 for v in verdict.get("verdicts", []) if v.get("judgment") == "pass")
            all_ok = bool(verdict.get("all_passed", False))
            history.append(
                {
                    "iter": idx,
                    "param": param_name,
                    "value": val_str,
                    "metrics": meas,
                    "passed_count": passed_cnt,
                    "all_passed": all_ok,
                }
            )
            if passed_cnt > best_passed_count:
                best_passed_count = passed_cnt
                best_val = val
            if all_ok:
                converged = True
                best_val = val
                break

        self._record_ledger(
            "optimize_specs",
            {"file": str(target), "param": param_name, "converged": converged, "iters": len(history)},
        )
        return {
            "ok": converged,
            "converged": converged,
            "param_name": param_name,
            "best_value": normalize_eng_number(f"{best_val:.6g}") if best_val is not None else None,
            "iterations": len(history),
            "history": history,
        }
