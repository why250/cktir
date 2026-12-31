# CktIR Open-Source Benchmark Verification Suite

This directory houses the Dual-Pillar benchmark suite defined in [`docs/implementation-blueprint.md`](../docs/implementation-blueprint.md).

## Pillar 1: Analog Standard IP Library (`benchmarks/analog_ip/`)

12 dependency-ordered canonical analog IP cells validating IR expressiveness, strict ERC, SPICE emission, Box IR motif folding, and zero-tolerance schematic Hard Gates (`device_overlaps == 0`, `wire_device_crossings == 0`, `label_collisions == 0`):

| # | File | Module | Key Topologies / Features Tested |
|---|---|---|---|
| 00 | `00_mos_gmid_char.ckt.json` | `MOS_GMID_CHAR` | Unit 0 NMOS/PMOS `gm/Id` LUT characterization harness |
| 01 | `01_five_t_ota.ckt.json` | `FIVE_T_OTA` | Classic 5T NMOS-input OTA + PMOS mirror load |
| 02 | `02_two_stage_miller_ota.ckt.json` | `TWO_STAGE_MILLER_OTA` | 2-stage Miller OTA with nulling resistor (`RZ`, `CC`) |
| 03 | `03_three_stage_nested_miller_ota.ckt.json` | `THREE_STAGE_NMC_OTA` | 3-stage nested Miller OTA |
| 04 | `04_folded_cascode_ota.ckt.json` | `FOLDED_CASCODE_OTA` | Folded-cascode OTA with wide-swing cascode stacks |
| 05 | `05_rrio_opamp.ckt.json` | `RRIO_OPAMP` | Complementary NMOS/PMOS rail-to-rail input stage |
| 06 | `06_fully_diff_ota_cmfb.ckt.json` | `FULLY_DIFF_OTA_CMFB` | Fully differential OTA + resistive CMFB amplifier |
| 07 | `07_beta_multiplier_ref.ckt.json` | `BETA_MULTIPLIER_REF` | Self-biased beta-multiplier current reference |
| 08 | `08_bandgap_ref.ckt.json` | `BANDGAP_REF` | CMOS bandgap reference with vertical PNP BJT core |
| 09 | `09_high_psrr_ldo.ckt.json` | `HIGH_PSRR_LDO` | Error amp + PMOS pass FET + feedback resistor ladder |
| 10 | `10_strongarm_comparator.ckt.json` | `STRONGARM_COMPARATOR` | Clocked dynamic comparator with 45° cross-coupled latches |
| 11 | `11_bootstrap_switch.ckt.json` | `BOOTSTRAP_SWITCH` | Bootstrapped SAR ADC front-end sampling switch |

## Pillar 2: Hierarchical 8/10-bit Differential Monotonic SAR ADC (`benchmarks/sar_adc/`)

Scheduled for `v2.0`: 30–45 module system-level benchmark stressing `C<0:9>` bus expansion, bootstrap switch transient linearity, 45° cross-coupled comparator layout, asynchronous digital control convergence, stdlib FFT/ENOB/SNDR/SFDR `@spec` gating, and KiCad/Xschem bidirectional SVS.

## External RF/PLL & SKY130 5G SerDes On-Demand Corpus (`benchmarks/external_rf/sources.json`)

Metadata-only manifest fetched on-demand via `--external-dir` or `--fetch-external` (`python benchmarks/run_bench.py --suite external_rf --skip-render`):
- **`sg13g2_2p4ghz_lc_vco_fpll`** (`10` tasks, `5` Magic RC PEX pairs): IHP SG13G2 2.4 GHz Fractional-N LC-VCO PLL.
- **`sky130_serdes_5g`** (`12` tasks, `10` Magic PEX pairs): SKY130A 5 Gb/s NRZ SerDes (`why250/serdes_sky130`, MIT) covering 5G LC-VCO+÷2, SSPD, dual-rate divider, PFD/CP/LF, shunt-peaked CTLE, `4→8` PI v4, Double-Tail slicer, HV18 Kelvin LDO, bridged T-Coil (`K`), and 2 kV HBM ESD (`S`).

## Benchmark Report Schema (`cktir/bench_report/v2`)

Starting in `v4.2.0`, `python benchmarks/run_bench.py` emits `$schema: "cktir/bench_report/v2"` to separate executed schematic rendering gates from skipped or unreached work:
- Per-task `render_status`: `"passed"`, `"failed"`, `"skipped_by_flag"`, `"skipped_by_manifest"`, or `"not_reached"` (manifest exclusions retain `"skipped_by_manifest"` even when `--skip-render` is also set).
- Optional per-task `hard_gates_passed`, `layout_score`, and `distant_net_stubs`: `null` whenever rendering was not executed (preserving real `0.0` layout scores as `0.0`).
- Aggregate metrics: `render_measured`, `render_passed`, `render_skipped`, and `hard_gate_pass_rate = render_passed / render_measured` (`null` when `render_measured == 0`; formatted as `N/A (0/0)` in Markdown).
- External RF tasks also report per-task `pex_status` (`"not_requested"`, `"verified"`, `"interface_mismatch"`, `"missing"`, or `"invalid"`).

## CktIR vs. Raw SPICE & Xschem Comparative Benchmark (`Exp A–F`)

Governed by [`docs/reports/BENCHMARK_STANDARD.md`](../docs/reports/BENCHMARK_STANDARD.md) (Rules 1–6):

- **Deterministic offline suites (`Exp A, B, E, F`)** — zero API keys required:
  ```bash
  PYTHONPATH=src:. python3 -m benchmarks.spice_vs_cktir.run_all --exp a,b,e,f
  python3 benchmarks/spice_vs_cktir/render_summary_svg.py
  ```
- **Controlled-variable LLM A/B & multi-turn hierarchical ECO (`Exp C, D`)** — supports `--models`, `--seeds`, `--transcript-out`, `--resume`, and `--max-est-usd`:
  ```bash
  PYTHONPATH=src:. python3 -m benchmarks.spice_vs_cktir.run_all \
    --exp c,d --suite core --models openai:gpt-4o-mini,openai:gpt-4o --seeds 0,1,2 \
    --transcript-out /tmp/exp_cd_transcript.jsonl --resume --max-est-usd 20.0
  ```
- **Committed Reports & Evidence Artifacts:**
  - Exp A–D summary & offline JSON: [`docs/reports/spice_vs_cktir_benchmark.md`](../docs/reports/spice_vs_cktir_benchmark.md)
  - Exp D 5-turn × 3-arm stateless blind pilot & JSONL transcript: [`docs/reports/exp_d_bias_v2_subagent_pilot.md`](../docs/reports/exp_d_bias_v2_subagent_pilot.md)
  - Exp E real-Git merge, PR hidden-bug diff & Merkle cache reuse: [`docs/reports/exp_e_git_collab_benchmark.md`](../docs/reports/exp_e_git_collab_benchmark.md)
  - Exp F `cktir check --fix` AST linter & auto-fix safety: [`docs/reports/exp_f_lint_autofix_benchmark.md`](../docs/reports/exp_f_lint_autofix_benchmark.md)
