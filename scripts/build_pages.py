"""Build the static GitHub Pages ecosystem portal for why250/cktir into _site/."""
from __future__ import annotations

import argparse
import html
import json
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from cktir import (  # noqa: E402
    __version__,
    build_design_index,
    emit_netlist,
    load_design,
    render_semantics_summary,
)

COMPARISONS: tuple[tuple[str, str, str], ...] = (
    ("DIFF_STAGE", "examples/diff_stage.ckt.json", "docs/assets/diff_stage_preview.svg"),
    ("FOLDED_CASCODE_OTA", "benchmarks/analog_ip/04_folded_cascode_ota.ckt.json", ""),
    ("STRONGARM_COMP", "benchmarks/analog_ip/10_strongarm_comparator.ckt.json", "docs/assets/strongarm_comp_preview.svg"),
    ("SAR_ADC_8B_TOP", "benchmarks/sar_adc/sar_adc_top.ckt.json", "docs/assets/sar_adc_top_preview.svg"),
)

ASSETS_TO_COPY: tuple[tuple[str, str], ...] = (
    ("docs/assets/diff_stage_preview.svg", "assets/diff_stage_preview.svg"),
    ("docs/assets/strongarm_comp_preview.svg", "assets/strongarm_comp_preview.svg"),
    ("docs/assets/sar_adc_top_preview.svg", "assets/sar_adc_top_preview.svg"),
    ("examples/cross_eda_migration_showcase/assets/serdes_migration_bode_parity.svg", "assets/serdes_migration_bode_parity.svg"),
    ("docs/assets/cktir_vs_spice_summary.svg", "assets/cktir_vs_spice_summary.svg"),
)


def _code_loc(path: Path) -> int:
    return sum(1 for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#"))


def _collect_stats() -> dict[str, object]:
    py_files = sorted((REPO_ROOT / "src/cktir").rglob("*.py"))
    total_loc = sum(_code_loc(p) for p in py_files)
    analog_ip = len(list((REPO_ROOT / "benchmarks/analog_ip").glob("*.ckt.json")))
    sar_adc = len(list((REPO_ROOT / "benchmarks/sar_adc").glob("*.ckt.json")))
    ext_manifest = json.loads((REPO_ROOT / "benchmarks/external_pdk/manifest.json").read_text(encoding="utf-8"))
    ext_count = len(ext_manifest.get("cases", ext_manifest)) if isinstance(ext_manifest, dict) else len(ext_manifest)
    return {
        "version": __version__,
        "modules": len(py_files),
        "loc": total_loc,
        "loc_cap": 12160,
        "analog_ip": analog_ip,
        "sar_adc": sar_adc,
        "external_pdk": ext_count,
    }


def _collect_comparisons() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for label, rel_path, svg_rel in COMPARISONS:
        src = REPO_ROOT / rel_path
        raw_ir = src.read_text(encoding="utf-8").strip()
        design = load_design(src)
        spice = emit_netlist(design, backend="spice").strip()
        idx_entries = build_design_index(design)
        idx_line = next((e for e in idx_entries if e.name == design.root.name), idx_entries[-1]).format_line()
        sem_card = render_semantics_summary(design.root).strip()
        spice_len = max(len(spice), 1)
        rows.append(
            {
                "id": label.lower(),
                "label": label,
                "path": rel_path,
                "svg": f"assets/{Path(svg_rel).name}" if svg_rel else "",
                "devices": len(design.root.devices),
                "instances": len(design.root.instances),
                "spice": spice,
                "ir": raw_ir,
                "tier1a": idx_line,
                "tier1b": sem_card,
                "spice_len": len(spice),
                "ir_len": len(raw_ir),
                "tier1a_len": len(idx_line),
                "tier1b_len": len(sem_card),
                "ir_ratio": round(len(raw_ir) / spice_len, 2),
                "t1b_ratio": round(len(sem_card) / spice_len, 2),
            }
        )
    return rows



def _collect_benchmarks() -> dict[str, object]:
    reports = REPO_ROOT / "docs/reports"
    abd = json.loads((reports / "spice_vs_cktir_offline_abd.json").read_text(encoding="utf-8"))
    exp_e = json.loads((reports / "exp_e_git_collab.json").read_text(encoding="utf-8"))["exp_e"]
    exp_f = json.loads((reports / "exp_f_lint_autofix.json").read_text(encoding="utf-8"))["exp_f"]

    a = abd["exp_a"]
    b = abd["exp_b"]
    d_sum = abd["exp_d"]["summary_by_arm"]
    d_raw_tok = d_sum["raw_spice"]["total_prompt_tokens"]
    d_ann_tok = d_sum["annotated_spice"]["total_prompt_tokens"]
    d_ck_tok = d_sum["cktir"]["total_prompt_tokens"]
    d_raw_scan = d_sum["raw_spice"]["total_elements_scanned"]
    d_ck_scan = d_sum["cktir"]["total_elements_scanned"]

    e1 = exp_e["merge_summary_by_tier_arm"]
    e2 = exp_e["pr_bug_summary"]
    e3 = exp_e["merkle_summary"]
    f1 = exp_f["summary_by_suite_arm"]["f1_safe:cktir_check_safe"]
    f2_ck = exp_f["summary_by_suite_arm"]["f2_unsafe:cktir_check_unsafe"]
    f2_re = exp_f["summary_by_suite_arm"]["f2_unsafe:raw_spice_regex"]
    f3_100 = exp_f["batch_scaling"][-1]

    return {
        "a_recall": a["cktir_recall"] * 100.0,
        "a_fpr": a["cktir_fpr"] * 100.0,
        "a_ms": a["median_cktir_ms"],
        "a_count": a["injected_count"],
        "b_ratio": b["median_compression_ratio"],
        "b_diff_lines": b["median_raw_diff_lines"],
        "d_ratio_raw": d_raw_tok / max(d_ck_tok, 1),
        "d_ratio_ann": d_ann_tok / max(d_ck_tok, 1),
        "d_scan_drop": (1.0 - d_ck_scan / max(d_raw_scan, 1)) * 100.0,
        "d_erc_catches": d_sum["cktir"]["total_erc_pre_sim_catches"],
        "e1_disjoint_xschem": e1["same_module_disjoint:xschem_sch"]["conflict_rate"] * 100.0,
        "e1_adj_plain": e1["same_module_adjacent:cktir"]["conflict_rate"] * 100.0,
        "e1_adj_drv": e1["same_module_adjacent:cktir_merge_driver"]["conflict_rate"] * 100.0,
        "e2_xschem_lines": e2["xschem_median_diff_lines_bug"],
        "e2_xschem_snr": e2["xschem_median_snr"] * 100.0,
        "e2_cktir_recall": e2["cktir_bug_recall"] * 100.0,
        "e2_cktir_ms": e2["median_cktir_diff_ms"],
        "e3_overall_ck": e3["overall_cktir_merkle_reuse_rate"] * 100.0,
        "e3_cos_xschem": e3["cosmetic_xschem_file_reuse_rate"] * 100.0,
        "e3_cos_ck": e3["cosmetic_cktir_merkle_reuse_rate"] * 100.0,
        "f1_svs": f1["svs_invariance_rate"] * 100.0,
        "f2_ck_fix": f2_ck["fixed_rate"] * 100.0,
        "f2_ck_reg": f2_ck["silent_regression_rate"] * 100.0,
        "f2_re_fix": f2_re["fixed_rate"] * 100.0,
        "f2_re_reg": f2_re["silent_regression_rate"] * 100.0,
        "f3_ms_per_file": f3_100["ms_per_file"],
    }


def _render_html(stats: dict[str, object], comps: list[dict[str, object]], bench: dict[str, object]) -> str:
    tabs_html = "\n".join(
        f'<button class="tab{" active" if i == 0 else ""}" data-tab="{html.escape(str(c["id"]))}">{html.escape(str(c["label"]))}</button>'
        for i, c in enumerate(comps)
    )
    panels_html_parts: list[str] = []
    for i, c in enumerate(comps):
        svg_block = (
            f'<div class="svg-wrap"><img src="{html.escape(str(c["svg"]))}" alt="{html.escape(str(c["label"]))} auto-compiled schematic" loading="lazy"/></div>'
            if c["svg"]
            else ""
        )
        panels_html_parts.append(
            f"""
            <div class="panel{' active' if i == 0 else ''}" id="panel-{html.escape(str(c['id']))}">
              <div class="metric-strip">
                <div class="metric"><span>Generated SPICE (.sp)</span><strong>{c['spice_len']:,} chars</strong></div>
                <div class="metric"><span>Tier-2 · .ckt.json Source</span><strong>{c['ir_len']:,} chars ({c['ir_ratio']}x)</strong></div>
                <div class="metric"><span>Tier-1A · Repo Index Line</span><strong>{c['tier1a_len']:,} chars</strong></div>
                <div class="metric accent"><span>Tier-1B · Semantic Card</span><strong>{c['tier1b_len']:,} chars ({c['t1b_ratio']}x)</strong></div>
              </div>
              <div class="compare-grid">
                <div class="code-card"><div class="code-head">Generated SPICE Netlist (.sp) <span>compiled from {html.escape(str(c['path']))}</span></div><pre>{html.escape(str(c['spice'])[:2400])}</pre></div>
                <div class="code-card"><div class="code-head">Tier-1B · Focal Semantic Card <span>cktir index --view semantic</span></div><pre>{html.escape(str(c['tier1b']))}</pre></div>
              </div>
              <div class="code-card single"><div class="code-head">Tier-1A · One-Line Repo Index <span>cktir index --view summary</span></div><pre>{html.escape(str(c['tier1a']))}</pre></div>
              <details class="source-fold">
                <summary>Inspect Tier-2 · Full <code>{html.escape(str(c['path']))}</code> source ({c['ir_len']:,} chars)</summary>
                <pre>{html.escape(str(c['ir'])[:3600])}</pre>
              </details>
              {svg_block}
            </div>
            """
        )
    panels_html = "\n".join(panels_html_parts)

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1"/>
  <title>CktIR — Analog Circuit IR, Zero-Hash Semantics & AI-Native EDA Kernel</title>
  <style>
    :root {{
      --bg: #0b1020; --surface: #121a30; --surface2: #18233f; --border: #263458;
      --text: #e9eefb; --muted: #9eb0d6; --accent: #5eead4; --accent2: #60a5fa;
      --mono: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      --sans: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: var(--bg); color: var(--text); font-family: var(--sans); line-height: 1.6; }}
    a {{ color: var(--accent2); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    code {{ font-family: var(--mono); font-size: 0.92em; }}
    .wrap {{ max-width: 1120px; margin: 0 auto; padding: 0 24px; }}
    .eco-bar {{ background: #070b16; border-bottom: 1px solid var(--border); font-size: 12px; }}
    .eco-bar .wrap {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 38px; flex-wrap: wrap; padding-top: 4px; padding-bottom: 4px; }}
    .eco-brand {{ font-weight: 700; color: var(--text); letter-spacing: 0.01em; }}
    .eco-links {{ display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }}
    .eco-links a {{ padding: 4px 10px; border-radius: 6px; color: var(--muted); font-weight: 500; text-decoration: none; }}
    .eco-links a:hover {{ color: var(--text); background: var(--surface); text-decoration: none; }}
    .eco-links a.active {{ color: #06101f; background: var(--accent); font-weight: 700; }}
    .eco-ext {{ display: flex; align-items: center; gap: 12px; }}
    .eco-ext a {{ color: var(--muted); font-size: 12px; }}
    .eco-ext a:hover {{ color: var(--accent2); }}
    .cross-links {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; margin-top: 16px; }}
    .cross-card {{ display: block; background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; text-decoration: none; transition: border-color .15s; }}
    .cross-card:hover {{ border-color: var(--accent2); text-decoration: none; }}
    .cross-card strong {{ display: block; color: var(--accent2); font-size: 14px; margin-bottom: 4px; }}
    .cross-card span {{ color: var(--muted); font-size: 13px; }}
    header {{ padding: 64px 0 40px; border-bottom: 1px solid var(--border); background: radial-gradient(circle at 20% 0%, #1b2c59 0%, var(--bg) 60%); }}
    .badges {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }}
    .badge {{ font-family: var(--mono); font-size: 12px; padding: 4px 10px; border-radius: 999px; border: 1px solid var(--border); background: rgba(18,26,48,0.85); color: var(--accent); }}
    h1 {{ font-size: clamp(32px, 5vw, 52px); line-height: 1.1; margin: 0 0 14px; letter-spacing: -0.02em; }}
    .lead {{ max-width: 760px; color: var(--muted); font-size: 18px; margin: 0 0 26px; }}
    .cta-row {{ display: flex; flex-wrap: wrap; gap: 12px; }}
    .btn {{ display: inline-block; padding: 10px 18px; border-radius: 10px; font-weight: 600; font-size: 14px; border: 1px solid var(--border); background: var(--surface); color: var(--text); }}
    .btn.primary {{ background: linear-gradient(135deg, var(--accent), var(--accent2)); color: #06101f; border: none; }}
    section {{ padding: 52px 0; border-bottom: 1px solid var(--border); }}
    h2 {{ font-size: 26px; margin: 0 0 10px; letter-spacing: -0.01em; }}
    .sub {{ color: var(--muted); margin: 0 0 24px; max-width: 780px; }}
    .grid-3 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 16px; }}
    .card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 20px; }}
    .card h3 {{ margin: 0 0 8px; font-size: 17px; color: var(--accent); }}
    .card p {{ margin: 0; color: var(--muted); font-size: 14px; }}
    .tier-legend {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; margin-bottom: 22px; }}
    .tier-box {{ background: rgba(24,35,63,0.65); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }}
    .tier-box .tier-tag {{ display: inline-block; font-family: var(--mono); font-size: 11px; font-weight: 700; color: #06101f; background: var(--accent); padding: 2px 8px; border-radius: 999px; margin-bottom: 6px; }}
    .tier-box .tier-tag.secondary {{ background: var(--accent2); }}
    .tier-box .tier-tag.muted {{ background: #9eb0d6; }}
    .tier-box strong {{ display: block; font-size: 14px; margin-bottom: 4px; color: var(--text); }}
    .tier-box p {{ margin: 0; font-size: 13px; color: var(--muted); }}
    .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 14px; }}
    .kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 18px; }}
    .kpi .num {{ font-size: 28px; font-weight: 700; color: var(--text); font-family: var(--mono); }}
    .kpi .lbl {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
    .bench-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(290px, 1fr)); gap: 14px; margin-bottom: 18px; }}
    .bench-card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; }}
    .bench-card .tag {{ font-family: var(--mono); font-size: 11px; color: var(--accent); display: block; margin-bottom: 6px; }}
    .bench-card .big {{ font-family: var(--mono); font-size: 22px; font-weight: 700; color: var(--text); margin-bottom: 4px; }}
    .bench-card p {{ margin: 0; font-size: 13px; color: var(--muted); }}
    .report-links {{ display: flex; flex-wrap: wrap; gap: 10px; margin-top: 14px; font-size: 13px; }}
    .report-links a {{ background: var(--surface); border: 1px solid var(--border); border-radius: 8px; padding: 6px 12px; color: var(--accent2); }}
    .tabs {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }}
    .tab {{ cursor: pointer; background: var(--surface); border: 1px solid var(--border); color: var(--muted); padding: 8px 14px; border-radius: 8px; font-family: var(--mono); font-size: 13px; }}
    .tab.active {{ color: #06101f; background: var(--accent); border-color: var(--accent); font-weight: 700; }}
    .panel {{ display: none; }}
    .panel.active {{ display: block; }}
    .metric-strip {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; margin-bottom: 14px; }}
    .metric {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; }}
    .metric.accent {{ border-color: var(--accent); }}
    .metric span {{ display: block; font-size: 12px; color: var(--muted); }}
    .metric strong {{ font-family: var(--mono); font-size: 15px; }}
    .compare-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; margin-bottom: 14px; }}
    .code-card {{ background: #080d1a; border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }}
    .code-card.single {{ margin-bottom: 14px; }}
    .code-head {{ display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 8px; padding: 8px 12px; background: var(--surface2); font-size: 12px; font-weight: 600; color: var(--accent2); border-bottom: 1px solid var(--border); }}
    .code-head span {{ color: var(--muted); font-family: var(--mono); font-weight: 400; font-size: 11px; }}
    pre {{ margin: 0; padding: 14px; overflow-x: auto; font-family: var(--mono); font-size: 12px; line-height: 1.5; color: #dbe7ff; max-height: 300px; }}
    .source-fold {{ background: #080d1a; border: 1px solid var(--border); border-radius: 12px; margin-bottom: 14px; overflow: hidden; }}
    .source-fold summary {{ cursor: pointer; padding: 10px 14px; background: var(--surface); color: var(--muted); font-size: 13px; font-weight: 500; user-select: none; }}
    .source-fold summary:hover {{ color: var(--text); }}
    .source-fold pre {{ border-top: 1px solid var(--border); }}
    .svg-wrap {{ background: #ffffff; border-radius: 12px; padding: 12px; overflow: auto; border: 1px solid var(--border); }}
    .svg-wrap img {{ max-width: 100%; height: auto; display: block; margin: 0 auto; }}
    .steps {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }}
    .step {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px; }}
    .step .tag {{ font-family: var(--mono); font-size: 11px; color: var(--accent2); margin-bottom: 6px; display: block; }}
    .step h4 {{ margin: 0 0 6px; font-size: 15px; }}
    .step p {{ margin: 0; font-size: 13px; color: var(--muted); }}
    footer {{ padding: 30px 0 48px; color: var(--muted); font-size: 13px; }}
  </style>
</head>
<body>
  <nav class="eco-bar" aria-label="CktIR Ecosystem">
    <div class="wrap">
      <span class="eco-brand">CktIR Ecosystem</span>
      <div class="eco-links">
        <a class="active" href="https://why250.github.io/cktir/">Portal &amp; IR</a>
        <a href="https://why250.github.io/cktir-flow/">Schematic Compiler (flow)</a>
        <a href="https://why250.github.io/cktir-eda/">EDA Bridges (eda)</a>
      </div>
      <div class="eco-ext">
        <a href="https://github.com/why250/cktir/blob/main/docs/papers/gauge-invariant-analog-schematic-textualization.md">Charter Paper &#8599;</a>
        <a href="https://github.com/why250/cktir">GitHub &#8599;</a>
      </div>
    </div>
  </nav>
  <header>
    <div class="wrap">
      <div class="badges">
        <span class="badge">v{html.escape(str(stats['version']))}</span>
        <span class="badge">0 Runtime Deps (Pure Stdlib)</span>
        <span class="badge">{stats['loc']:,} / {stats['loc_cap']:,} Code LOC</span>
        <span class="badge">Apache-2.0</span>
      </div>
      <h1>CktIR</h1>
      <p class="lead">An open-source, AI-native analog/RF/mixed-signal Circuit IR, simulation &amp; signoff kernel, and pluggable multi-backend EDA toolchain. Decompose schematics into four orthogonal subspaces (<code>E &oplus; M &oplus; T &oplus; G_gauge</code>) so analog circuits behave like modern software.</p>
      <div class="cta-row">
        <a class="btn primary" href="https://github.com/why250/cktir/blob/main/docs/papers/gauge-invariant-analog-schematic-textualization.md">Read Foundational Charter</a>
        <a class="btn" href="#benchmarks">Exp A&ndash;F Benchmarks</a>
        <a class="btn" href="https://why250.github.io/cktir-flow/">Schematic Compiler (cktir-flow)</a>
        <a class="btn" href="https://why250.github.io/cktir-eda/#migration">4&times;4 EDA Matrix &amp; SerDes (cktir-eda)</a>
      </div>
    </div>
  </header>

  <main class="wrap">
    <section>
      <h2>Four-Subspace Gauge-Invariant Schematic &harr; Text Architecture</h2>
      <p class="sub">Raw SPICE drops engineering intent; legacy coordinate-bound schematic files break on edits. Following the <a href="https://github.com/why250/cktir/blob/main/docs/papers/gauge-invariant-analog-schematic-textualization.md">Foundational Charter</a> (<code>I(S) = E &oplus; M &oplus; T &oplus; G_gauge</code>), CktIR cleanly decouples electrical truth, zero-hash semantics, topological intent, and compiled tool geometry.</p>
      <div class="grid-3">
        <div class="card">
          <h3>1. Electrical Baseline (.ckt.json)</h3>
          <p>Coordinate-free devices, connectivity, parameters, and hierarchy. Governs exact <code>1-WL SVS</code> equivalence and lossless SPICE emission.</p>
        </div>
        <div class="card">
          <h3>2. Zero-Hash Analog Semantics</h3>
          <p><code>constraints.match</code> + compact <code>semantics</code> (blocks, signal paths, feedback nets, intent notes). Verified at compile time on <code>G_sig</code>; deterministic motifs stay live.</p>
        </div>
        <div class="card">
          <h3>3. Layout Topology Intent (plan.json)</h3>
          <p>Relative stage ordering, symmetry wings, and routing corridors derived in <code>.cktir/build/</code> and compiled by <code>cktir-flow</code> into SVG, Xschem, KiCad, or LTspice.</p>
        </div>
      </div>
    </section>

    <section id="benchmarks">
      <h2>Measured Differentiation: CktIR vs. Raw SPICE &amp; Xschem (Exp A&ndash;F)</h2>
      <p class="sub">Every number below is read directly from committed JSON evidence in <code>docs/reports/</code> during GitHub Pages CI (governed by <a href="https://github.com/why250/cktir/blob/main/docs/reports/BENCHMARK_STANDARD.md">BENCHMARK_STANDARD.md</a>).</p>
      <div class="bench-grid">
        <div class="bench-card">
          <span class="tag">EXP A · PRE-SIM STATIC INTERCEPTION</span>
          <div class="big">{bench['a_recall']:.1f}% recall &middot; {bench['a_fpr']:.1f}% FPR</div>
          <p>Catches all {bench['a_count']} SPICE-legal faults in {bench['a_ms']:.3f} ms median vs. <code>0.0%</code> Raw SPICE static catch.</p>
        </div>
        <div class="bench-card">
          <span class="tag">EXP E1 · REAL 3-WAY GIT MERGE</span>
          <div class="big">{bench['e1_adj_plain']:.0f}% &rarr; {bench['e1_adj_drv']:.1f}% conflicts</div>
          <p><code>cktir merge-driver</code> eliminates same-module adjacent-line conflicts (34/34 clean, <code>1-WL SVS</code> verified) vs. {bench['e1_disjoint_xschem']:.1f}% Xschem / 100% SPICE.</p>
        </div>
        <div class="bench-card">
          <span class="tag">EXP E2 · PR HIDDEN-BUG DIFF SNR</span>
          <div class="big">{bench['e2_xschem_snr']:.2f}% &rarr; {bench['e2_cktir_recall']:.1f}% SNR</div>
          <p><code>cktir diff</code> pinpoints 1.0 &Delta;E in {bench['e2_cktir_ms']:.2f} ms vs. {bench['e2_xschem_lines']:.1f} median noisy Xschem lines (48 real Git PRs).</p>
        </div>
        <div class="bench-card">
          <span class="tag">EXP E3 · MERKLE INCREMENTAL CACHE</span>
          <div class="big">{bench['e3_cos_ck']:.1f}% cosmetic reuse</div>
          <p>{bench['e3_overall_ck']:.1f}% overall reuse across 918 SerDes module evals vs. {bench['e3_cos_xschem']:.1f}% per-module Xschem cosmetic / 0% monolithic SPICE.</p>
        </div>
        <div class="bench-card">
          <span class="tag">EXP F · RUFF-STYLE AST AUTO-FIX</span>
          <div class="big">{bench['f2_ck_fix']:.1f}% fix &middot; {bench['f2_ck_reg']:.1f}% regression</div>
          <p><code>cktir check --fix</code> guarantees {bench['f1_svs']:.1f}% SVS invariance &amp; {bench['f3_ms_per_file']:.3f} ms/file scan vs. SPICE regex ({bench['f2_re_fix']:.1f}% fix, {bench['f2_re_reg']:.1f}% silent regression).</p>
        </div>
        <div class="bench-card">
          <span class="tag">EXP B &amp; D · HIERARCHICAL LLM CONTEXT</span>
          <div class="big">{bench['d_ratio_raw']:.2f}&times;&ndash;{bench['d_ratio_ann']:.2f}&times; compression</div>
          <p>Cuts scanned SerDes elements by {bench['d_scan_drop']:.1f}% with {bench['d_erc_catches']} pre-sim ERC catches (single-model blind pilots archived; 3-tier API sweep ready).</p>
        </div>
      </div>
      <div class="svg-wrap">
        <img src="assets/cktir_vs_spice_summary.svg" alt="CktIR vs. Raw SPICE and Xschem Comparative Benchmark Summary (Exp A, E, F)" loading="lazy"/>
      </div>
      <div class="report-links">
        <a href="https://github.com/why250/cktir/blob/main/docs/reports/spice_vs_cktir_benchmark.md">Exp A&ndash;D Report &#8599;</a>
        <a href="https://github.com/why250/cktir/blob/main/docs/reports/exp_e_git_collab_benchmark.md">Exp E (Git Collab) &#8599;</a>
        <a href="https://github.com/why250/cktir/blob/main/docs/reports/exp_f_lint_autofix_benchmark.md">Exp F (AST Auto-Fix) &#8599;</a>
        <a href="https://github.com/why250/cktir/blob/main/docs/reports/exp_d_bias_v2_subagent_pilot.md">Exp D 5-Turn Blind Pilot &#8599;</a>
        <a href="https://github.com/why250/cktir/blob/main/docs/reports/BENCHMARK_STANDARD.md">Benchmark Standard &#8599;</a>
      </div>
    </section>

    <section>
      <h2>SPICE vs. CktIR vs. 3-Tier Progressive LLM Context</h2>
      <p class="sub">Instead of stuffing full netlists into an AI agent&rsquo;s prompt, CktIR exposes LSP-style progressive disclosure. Every metric below is computed live during CI directly from this repository&rsquo;s <code>.ckt.json</code> benchmarks.</p>
      <div class="tier-legend">
        <div class="tier-box">
          <span class="tier-tag secondary">TIER-1A · REPO INDEX</span>
          <strong>One-line module fingerprint</strong>
          <p><code>cktir index --view summary</code> — ports, dependencies, Merkle hash, and live motifs in a single line so agents scan an entire repo cheaply.</p>
        </div>
        <div class="tier-box">
          <span class="tier-tag">TIER-1B · SEMANTIC CARD</span>
          <strong>Focal module summary</strong>
          <p><code>cktir index --view semantic</code> — rails, live motifs, verified signal flows, and <code>@match</code> pairs for the target block (often smaller than SPICE).</p>
        </div>
        <div class="tier-box">
          <span class="tier-tag muted">TIER-2 · FULL SOURCE</span>
          <strong>Complete .ckt.json IR</strong>
          <p>Loaded on demand only when editing topology, sizing devices, or compiling to <code>.sp</code> SPICE / EDA schematics.</p>
        </div>
      </div>
      <div class="tabs">{tabs_html}</div>
      {panels_html}
    </section>

    <section>
      <h2>AI Agent Closed-Loop Verification (MCP)</h2>
      <p class="sub">Connect <code>cktir mcp</code> (zero-dependency 21-tool full / 11-tool core stdio JSON-RPC server) to Cursor, Claude Desktop, or Gemini CLI for verified analog design loops.</p>
      <div class="steps">
        <div class="step"><span class="tag">STEP 01 · INDEX</span><h4>Tier-1A / Tier-1B Context</h4><p><code>cktir_index(view="summary")</code> scans the repo at 1 line per module; <code>view="semantic"</code> loads the focal module card (&le;600 chars).</p></div>
        <div class="step"><span class="tag">STEP 02 · VALIDATE</span><h4>Static ERC + G_sig Audit</h4><p><code>cktir_validate(strict=True)</code> catches broken paths, dangling refs, rail conflicts, and kind mismatches without false-failing heuristics.</p></div>
        <div class="step"><span class="tag">STEP 03 · SIZE &amp; SIM</span><h4>gm/Id + PVT / Monte Carlo</h4><p><code>cktir_size_loop</code> and <code>ngspice</code> corner/MC sweeps keep <code>@match</code> peers synchronized while checking <code>@spec</code> targets.</p></div>
        <div class="step"><span class="tag">STEP 04 · VERIFY &amp; EMIT</span><h4>1-WL SVS + Cross-EDA</h4><p>Prove zero netlist drift across <code>Xschem &harr; KiCad &harr; LTspice &harr; SPICE</code> and compile audited SVGs via <code>cktir-flow</code>.</p></div>
      </div>
      <div class="cross-links">
        <a class="cross-card" href="https://why250.github.io/cktir-flow/">
          <strong>Explore Deterministic Schematic Compilation (cktir-flow) &#8599;</strong>
          <span>Inspect side-by-side Human Golden vs. compiled SVGs and the 20-module real-world semantics dashboard.</span>
        </a>
        <a class="cross-card" href="https://why250.github.io/cktir-eda/#migration">
          <strong>Inspect 4&times;4 Cross-EDA Matrix &amp; Bode Parity (cktir-eda) &#8599;</strong>
          <span>Download 12/12 SKY130 SerDes Xschem projects and verify live ngspice CTLE + T-Coil cross-EDA parity.</span>
        </a>
      </div>
    </section>

    <section>
      <h2>Live Repository Health &amp; Ecosystem Scoreboard</h2>
      <div class="kpi-grid">
        <div class="kpi"><div class="num">{stats['modules']}</div><div class="lbl">Core Python modules (<code>src/cktir/</code>)</div></div>
        <div class="kpi"><div class="num">{stats['loc']:,}</div><div class="lbl">Code LOC (cap: {stats['loc_cap']:,})</div></div>
        <div class="kpi"><div class="num">{stats['analog_ip']}</div><div class="lbl">Analog IP benchmark cells</div></div>
        <div class="kpi"><div class="num">{stats['sar_adc']}</div><div class="lbl">Hierarchical 8-bit SAR ADC files</div></div>
        <div class="kpi"><div class="num">{stats['external_pdk']}</div><div class="lbl">External open-PDK cases</div></div>
      </div>
      <div class="grid-3" style="margin-top:18px">
        <div class="card"><h3>why250/cktir</h3><p>Zero-dependency IR, zero-hash semantics <code>v0.2</code>, <code>G_sig</code> verification, <code>ngspice</code> signoff, <code>gm/Id</code>, <code>1-WL SVS</code>, and MCP server.</p></div>
        <div class="card"><h3><a href="https://why250.github.io/cktir-flow/">why250/cktir-flow</a></h3><p>Deterministic automatic schematic compiler with <code>synthesize_semantics()</code> bridge, MILP placement, and audited SVG rendering.</p></div>
        <div class="card"><h3><a href="https://why250.github.io/cktir-eda/">why250/cktir-eda</a></h3><p>Bidirectional Xschem / KiCad / LTspice bridges, <code>VLSIR</code> &amp; <code>layout_constraints</code>, and <code>flow-rnl</code> / <code>flow-canvas</code> exporters (12/12 SKY130 SerDes 5G showcase).</p></div>
      </div>
    </section>
  </main>

  <footer>
    <div class="wrap">
      Built directly from <code>why250/cktir</code> source by <code>scripts/build_pages.py</code> · Zero third-party core dependencies · Apache-2.0 License
    </div>
  </footer>

  <script>
    document.querySelectorAll('.tab').forEach(btn => {{
      btn.addEventListener('click', () => {{
        const id = btn.dataset.tab;
        document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b === btn));
        document.querySelectorAll('.panel').forEach(p => p.classList.toggle('active', p.id === 'panel-' + id));
      }});
    }});
  </script>
</body>
</html>
"""


def build_pages(output_dir: Path) -> Path:
    if output_dir.exists():
        shutil.rmtree(output_dir)
    (output_dir / "assets").mkdir(parents=True, exist_ok=True)
    for src_rel, dst_rel in ASSETS_TO_COPY:
        src = REPO_ROOT / src_rel
        if src.exists():
            shutil.copy2(src, output_dir / dst_rel)
    stats = _collect_stats()
    comps = _collect_comparisons()
    bench = _collect_benchmarks()
    index_path = output_dir / "index.html"
    index_path.write_text(_render_html(stats, comps, bench), encoding="utf-8")
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")
    return index_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build static GitHub Pages ecosystem portal for cktir")
    parser.add_argument("-o", "--output", default="_site", help="Output directory (default: _site)")
    args = parser.parse_args()
    out = build_pages(Path(args.output))
    print(f"Built GitHub Pages portal: {out} ({out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
