"""Zero-dep on-demand fetcher and runner for non-vendored external RF/PLL benchmarks."""
from __future__ import annotations

import hashlib
import json
import tempfile
import urllib.request
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from cktir.backend import emit_netlist
from cktir.import_spice import decompose_flat_spice_module, import_spice_file, import_spice_with_ledger

try:
    from cktir_eda.layout_constraints import export_align_constraints
except ImportError:
    export_align_constraints = None  # type: ignore[assignment]
from cktir.motifs import detect_motifs
from cktir.parser import load_design, parse_design_dict
from cktir.schematic import compile_schematic
from cktir.sim import PexInterfaceError, bind_pex_netlist
from cktir.svs import check_svs

_USER_AGENT = "cktir-external-bench/1.0"
_ALLOWED_REPO_HOSTS = frozenset({"github.com"})


def _safe_rel_path(rel_path: str) -> Path:
    cleaned = rel_path.strip()
    if not cleaned or "\\" in cleaned or cleaned.startswith("/"):
        raise ValueError(f"Unsafe external relative path: {rel_path!r}")
    parts = Path(cleaned).parts
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"Path traversal rejected in external manifest: {rel_path!r}")
    return Path(*parts)


def _raw_github_url(repo_url: str, commit: str, rel_path: Path) -> str:
    parsed = urlparse(repo_url.rstrip("/"))
    if parsed.scheme != "https" or parsed.netloc.lower() not in _ALLOWED_REPO_HOSTS:
        raise ValueError(f"Unsupported external repo URL: {repo_url!r}")
    segs = [s for s in parsed.path.split("/") if s]
    if len(segs) < 2:
        raise ValueError(f"Invalid GitHub repository URL: {repo_url!r}")
    owner, repo = segs[0], segs[1].removesuffix(".git")
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{commit}/{rel_path.as_posix()}"


def _verify_sha256(path: Path, expected: str) -> None:
    if not expected:
        return
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest.lower() != expected.strip().lower():
        raise ValueError(f"SHA-256 mismatch for {path.name}: got {digest}, expected {expected}")


def resolve_external_file(
    source: Mapping[str, Any], rel_path: str, *, external_dir: Path | None = None,
    cache_dir: Path | None = None, fetch: bool = False, expected_sha256: str = "", timeout_s: float = 15.0,
) -> Path | None:
    """Resolve an external benchmark file from a local directory or opt-in pinned GitHub cache."""
    rel = _safe_rel_path(rel_path)
    if external_dir is not None:
        base = external_dir.resolve()
        cand = (base / rel).resolve()
        if base not in cand.parents and cand != base:
            raise ValueError(f"Resolved external path escapes root: {rel_path!r}")
        if not cand.is_file():
            return None
        _verify_sha256(cand, expected_sha256)
        return cand

    commit = str(source.get("commit") or "").strip()
    src_id = str(source.get("id") or "external").strip()
    root_cache = (cache_dir or (Path.home() / ".cache" / "cktir" / "external_rf")).resolve()
    cached = root_cache / src_id / (commit[:12] or "head") / rel
    if cached.is_file():
        _verify_sha256(cached, expected_sha256)
        return cached
    if not fetch:
        return None

    url = _raw_github_url(str(source.get("repo") or ""), commit, rel)
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = resp.read()
    if expected_sha256:
        digest = hashlib.sha256(data).hexdigest()
        if digest.lower() != expected_sha256.strip().lower():
            raise ValueError(f"SHA-256 mismatch fetching {url}: got {digest}, expected {expected_sha256}")
    cached.parent.mkdir(parents=True, exist_ok=True)
    tmp = cached.with_suffix(cached.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(cached)
    return cached


def run_external_rf_tasks(
    root: Path, *, solver: str, compiler: str = "default", external_dir: Path | None = None,
    cache_dir: Path | None = None, fetch: bool = False, skip_render: bool = False,
    source_ids: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    """Run non-vendored external_rf tasks from benchmarks/external_rf/sources.json."""
    manifest_file = root / "external_rf" / "sources.json"
    if not manifest_file.is_file():
        return []
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    tasks: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        allowed_sources = set(source_ids) if source_ids else None
        for s_idx, src in enumerate(manifest.get("sources", [])):
            if allowed_sources is not None and str(src.get("id") or "") not in allowed_sources:
                continue
            pdk = str(src.get("pdk") or "auto")
            src_libs = list(src.get("lib_paths") or [])
            for t_idx, item in enumerate(src.get("tasks", [])):
                top_mod = str(item["top_module"])
                sp_path = resolve_external_file(
                    src, str(item["spice_path"]), external_dir=external_dir, cache_dir=cache_dir,
                    fetch=fetch, expected_sha256=str(item.get("sha256") or ""),
                )
                if sp_path is None:
                    tasks.append({
                        "task_id": item["id"], "module": top_mod, "suite": "external_rf", "pdk": pdk,
                        "skipped": True, "skipped_reason": "external_source_not_fetched",
                        "import_complete": False, "erc_ok": False, "render_status": "not_reached",
                        "hard_gates_passed": None, "svs_clean": False, "pex_bound": None,
                        "pex_status": "missing" if item.get("pex_path") else "not_requested", "pex_reason": None,
                        "layout_score": None, "distant_net_stubs": None, "iterations": 0, "passed": False,
                    })
                    continue

                lib_chunks: list[str] = []
                lib_missing = False
                for lp in [*src_libs, *list(item.get("lib_paths") or [])]:
                    lf = resolve_external_file(src, str(lp), external_dir=external_dir, cache_dir=cache_dir, fetch=fetch)
                    if lf is None:
                        lib_missing = True
                        break
                    lib_chunks.append(lf.read_text(encoding="utf-8"))
                raw_text = "\n".join([*lib_chunks, sp_path.read_text(encoding="utf-8")])
                _mods, ledger = import_spice_with_ledger(raw_text, top_name=top_mod.upper(), pdk_profile=pdk)
                import_ok = (not lib_missing) and bool(ledger.coverage_report()["complete"])
                erc_ok = svs_ok = motifs_ok = False
                hard_gate_ok: bool | None = None
                render_status = "not_reached"
                pex_bound: bool | None = None
                pex_status, pex_reason = ("invalid" if item.get("pex_path") else "not_requested"), None
                score: float | None = None
                stubs: int | None = None
                align_cnt = 0

                if import_ok:
                    work_dir = td_path / f"rf_{s_idx}_{t_idx}"
                    in_sp = sp_path
                    if lib_chunks:
                        work_dir.mkdir(parents=True, exist_ok=True)
                        in_sp = work_dir / "_combined.spice"
                        in_sp.write_text(raw_text, encoding="utf-8")
                    import_spice_file(in_sp, work_dir, pdk_profile=pdk)
                    target_json = work_dir / f"{top_mod.lower()}.ckt.json"
                    if target_json.is_file():
                        design = load_design(target_json)
                        erc_ok = bool(design.ok and design.root is not None)
                        if erc_ok and design.root is not None:
                            root_mod = design.root
                            found = {m.kind for m in detect_motifs(root_mod)}
                            motifs_ok = all(m in found for m in item.get("expected_motifs", []))
                            emitted = emit_netlist(design, backend="spice")
                            re_sp = work_dir / "_re.spice"
                            re_sp.write_text(emitted, encoding="utf-8")
                            re_dir = work_dir / "_re"
                            import_spice_file(re_sp, re_dir, pdk_profile=pdk)
                            re_design = load_design(re_dir / f"{top_mod.lower()}.ckt.json")
                            svs_ok = bool(re_design.ok and check_svs(design, re_design).equivalent)

                            if item.get("skip_schematic"):
                                render_status = "skipped_by_manifest"
                            elif skip_render:
                                render_status = "skipped_by_flag"
                            else:
                                thr = int(item.get("decompose_threshold", 40))
                                if len(root_mod.devices) > thr and not root_mod.instances:
                                    sub_mods, rep = decompose_flat_spice_module(
                                        json.loads(target_json.read_text(encoding="utf-8")),
                                        max_devices_per_block=thr, preserve_motifs=True,
                                    )
                                    scores, hg_ok, stubs_acc = [], rep.split_motif_count == 0, 0
                                    for sm in sub_mods.values():
                                        sd = parse_design_dict(sm, resolve_imports=False)
                                        if sd.root is not None:
                                            cs = compile_schematic(sd.root, solver=solver, compiler=compiler)
                                            hg_ok = hg_ok and bool(cs.metrics.hard_gates_passed)
                                            scores.append(float(cs.metrics.layout_score))
                                            stubs_acc += int(cs.metrics.distant_net_stubs)
                                    hard_gate_ok, score, stubs = hg_ok, round(sum(scores) / max(1, len(scores)), 1), stubs_acc
                                else:
                                    cs = compile_schematic(root_mod, solver=solver, compiler=compiler)
                                    hard_gate_ok = bool(cs.metrics.hard_gates_passed)
                                    score, stubs = round(float(cs.metrics.layout_score), 1), int(cs.metrics.distant_net_stubs)
                                render_status = "passed" if hard_gate_ok else "failed"
                            align_cnt = len(export_align_constraints(design)) if export_align_constraints is not None else 0
                            if item.get("pex_path"):
                                pex_file = resolve_external_file(
                                    src, str(item["pex_path"]), external_dir=external_dir,
                                    cache_dir=cache_dir, fetch=fetch, expected_sha256=str(item.get("pex_sha256") or ""),
                                )
                                if pex_file is None:
                                    pex_bound, pex_status = False, "missing"
                                else:
                                    try:
                                        bind_pex_netlist(
                                            emitted, pex_file, target_subckt=top_mod,
                                            pex_subckt=str(item.get("pex_subckt") or ""),
                                            port_map=item.get("pex_port_map"),
                                        )
                                        pex_bound, pex_status = True, "verified"
                                    except PexInterfaceError as exc:
                                        pex_bound, pex_reason = False, exc.reason
                                        pex_status = (
                                            "interface_mismatch"
                                            if exc.reason in ("arity_mismatch", "port_order_mismatch", "port_name_mismatch", "invalid_port_map")
                                            else "invalid"
                                        )
                                    except FileNotFoundError:
                                        pex_bound, pex_status = False, "missing"
                                    except ValueError:
                                        pex_bound, pex_status = False, "invalid"

                passed = bool(import_ok and erc_ok and motifs_ok and svs_ok and (hard_gate_ok is not False) and (pex_bound is not False))
                tasks.append({
                    "task_id": item["id"], "module": top_mod, "suite": "external_rf", "pdk": pdk,
                    "skipped": False, "import_complete": import_ok, "erc_ok": erc_ok, "motifs_ok": motifs_ok,
                    "render_status": render_status, "hard_gates_passed": hard_gate_ok, "svs_clean": svs_ok,
                    "pex_bound": pex_bound, "pex_status": pex_status, "pex_reason": pex_reason, "align_constraints": align_cnt,
                    "layout_score": score, "distant_net_stubs": stubs, "iterations": 1, "passed": passed,
                })
    return tasks
