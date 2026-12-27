# Touchstone 3 — SerDes Level-0 vs. Level-1 Semantic Enrichment Report

- **Corpus:** hermetic fixtures (`4` SKY130 SerDes blocks)
- **Hard-Gate Pass (`0` opens / `0` shorts / `0` floating / `0` overlaps):** Level-0 `4/4` -> Level-1 `4/4`
- **Electrical Invariance (`1-WL SVS` + Merkle hash):** `4/4` (`100%` zero-hash semantic transparency)
- **`G_sig` Semantic Audit:** `26` fresh assertions verified (`0` stale, `0` dangling)

| Block | Module | SVS & Merkle | `G_sig` (Fresh/Stale) | L0 Score / Gates | L1 Score / Gates | L0→L1 WireLen / Bends / Stubs |
|---|---|---|---|---|---|---|
| `ctle_5g` | `serdes_rx_ctle_shunt_5g_w3_pdk` | **PASS** | `6/0` | `100.0` (PASS) | `100.0` (PASS) | `140->140` / `0->0` / `7->7` |
| `lc_vco_5g` | `vco5g_lc_div2_oct_pdk` | **PASS** | `7/0` | `100.0` (PASS) | `100.0` (PASS) | `2120->2120` / `2->2` / `7->7` |
| `cp_v5` | `cp_5g_prog_pdk` | **PASS** | `6/0` | `100.0` (PASS) | `100.0` (PASS) | `1150->1150` / `4->4` / `6->6` |
| `slicer_5g` | `serdes_rx_dt_slicer_5g` | **PASS** | `7/0` | `100.0` (PASS) | `100.0` (PASS) | `2060->2060` / `2->2` / `5->5` |

## Key Observation
- All 4 blocks pass Level-0 and Level-1 hard gates (`100.0` score, `0/0/0` connectivity & overlap defects) with proven `1-WL SVS` and Merkle invariance across semantic enrichment.
- On these 4 hermetic top-level blocks, Level-0 and Level-1 geometry metrics are identical (`svg_changed=False`) because `ctle_5g`/`lc_vco_5g`/`slicer_5g` are 1–2 instance hierarchical tops and `cktir-semantics/v0.2` overlays declare `blocks` as a mapping (`dict`), whereas `cktir-flow`'s `auto_sketch._extract_semantics_bias()` currently consumes `list`-shaped `blocks`.
- Re-run with `--serdes-root /path/to/serdes_sky130 --compare` against the full external transistor-level netlists once `cktir-flow` normalizes mapping-shaped `blocks`.
