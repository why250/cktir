# Cross-EDA One-Click Migration & SKY130 SerDes 5G Showcase

Zero-vendor-lock-in demonstration of the completed three-repo bidirectional CktIR stack (`cktir v5.4.1` + `cktir-eda v0.4.0` + `cktir-flow v0.10.2`), featuring **SKY130 SerDes 5G (`SERDES_TCOIL_CTLE_TOP`)** with `K` mutual inductor, `S` voltage-controlled switch, SKY130 PDK models, and hierarchical `CTLE_STAGE` instantiation.

- **Live Interactive Web Demo:** [Explore the SKY130 SerDes Cross-EDA Migration & 12/12 Xschem Gallery on GitHub Pages](https://why250.github.io/cktir-flow/serdes_xschem_12x12.html)

## 1. Flagship SKY130 SerDes 5G Multi-Hop Migration (`Xschem -> KiCad -> LTspice -> SPICE`)

Run the end-to-end 3-EDA loop on `SERDES_TCOIL_CTLE_TOP` with live `ngspice` DC OP + differential AC Bode (`10 MHz -> 20 GHz`, CTLE + T-Coil peaking) before/after verification:

```bash
pip install "cktir[eda]"
python examples/cross_eda_migration_showcase/run_showcase.py --design serdes

# Classic 5T OTA showcase:
python examples/cross_eda_migration_showcase/run_showcase.py --design ota

# Batch 4-EDA SVS across a local why250/serdes_sky130 checkout:
python examples/cross_eda_migration_showcase/run_showcase.py --serdes-repo /path/to/serdes_sky130
```

### Before vs. After CTLE + T-Coil Waveform Parity (`ngspice`)

![SKY130 SerDes Cross-EDA Migration AC Bode and DC Parity](assets/serdes_migration_bode_parity.svg)

| Hop | Target EDA | Artifact Emitted & Re-Imported | `1-WL SVS` (`L1`) | Electrical Parity (`L2`) |
|---|---|---|---|---|
| 1 | **Xschem** | `SERDES_TCOIL_CTLE_TOP.sch` (+ `CTLE_STAGE.sym`, `cktir_mutual.sym`, `cktir_vswitch.sym`) | PASS (`14 devices, 12 nets, 8 root ports`) | — |
| 2 | **KiCad** | `SERDES_TCOIL_CTLE_TOP.kicad_sch` (+ `CTLE_STAGE.kicad_sch`, `K`/`VSWITCH`) | PASS (`14 devices, 12 nets, 8 root ports`) | — |
| 3 | **LTspice** | `SERDES_TCOIL_CTLE_TOP.asc` (+ `CTLE_STAGE.asc`, `TEXT !K_TCOIL`, `sw`) | PASS (`14 devices, 12 nets, 8 root ports`) | — |
| 4 | **SPICE** | `SERDES_TCOIL_CTLE_TOP.sp` | PASS (`14 devices, 12 nets, 8 root ports`) | **PASS (`Peaking=+3.74 dB @ 1.97 GHz`, `max \|ΔV_DC\| = 0.000 mV`, `max \|ΔGain\| = 0.000 dB`)** |

### Verified 4×4 Bidirectional Compatibility Matrix on `SERDES_TCOIL_CTLE_TOP` (`cktir-eda v0.4.0`)

| Source \ Target | SPICE | Xschem | KiCad | LTspice |
|---|---|---|---|---|
| **SPICE** | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) |
| **Xschem** | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) |
| **KiCad** | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) |
| **LTspice** | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) | PASS (`14 dev · 1-WL SVS`) |

## 2. One-Command SKY130 SerDes 5G Xschem Materialization (`12/12` Real Blocks)

Materialize the bundled SKY130 SerDes T-Coil + CTLE slice — or all **12 real 5 Gb/s SKY130 SerDes blocks** from [`why250/serdes_sky130`](https://github.com/why250/serdes_sky130) — into drillable Xschem projects with `xschemrc`, `.sym`, `.sch`, primitive stubs, deterministic `--zip` bundle packaging, `--markdown-table` scoreboard export, and `verify_xschem_extraction()` `1-WL SVS` proof:

```bash
# Offline bundled T-Coil + CTLE slice + deterministic .zip bundle:
python examples/cross_eda_migration_showcase/materialize_serdes_xschem.py \
  -o /tmp/serdes_xschem --zip /tmp/serdes_slice_xschem.zip

# Materialize all 12 real blocks from why250/serdes_sky130 + deterministic .zip + scoreboard:
python examples/cross_eda_migration_showcase/materialize_serdes_xschem.py \
  --serdes-repo /path/to/serdes_sky130 \
  -o /tmp/serdes_xschem_all \
  --zip /tmp/serdes_sky130_xschem.zip \
  --markdown-table /tmp/serdes_scoreboard.md
```

### Verified `12/12` Real `why250/serdes_sky130` `SPICE -> CktIR -> Xschem` Scoreboard

Live verification across all 12 blocks of [`why250/serdes_sky130`](https://github.com/why250/serdes_sky130) (`2,043` flattened devices, `122` `.sch`, `114` `.sym`, `12` `xschemrc`, `0` SVS mismatches), including the `28`-module / `962`-device phase interpolator (`pi_v4_5g`), `32`-module quiet HV18 LDO (`ldo_hv18`), `11`-module / `192`-device octagonal LC-VCO (`lc_vco_5g`), and bridged T-Coil with `K` mutual inductor stub (`tcoil_5g`):

| # | Task | Top Module | Modules | Flattened Devices | `.sch` | `.sym` | Stubs | `1-WL SVS` |
|---:|---|---|---:|---:|---:|---:|---|---|
| 1 | `sky130_serdes_lc_vco_5g` | `vco5g_lc_div2_oct_pdk` | 11 | 192 | 11 | 11 | `cktir_mutual.sym` | **PASS** |
| 2 | `sky130_serdes_sspd_5g` | `sspd_5g_pdk` | 13 | 66 | 13 | 12 | — | **PASS** |
| 3 | `sky130_serdes_div_ab_5g` | `pll_div_ab_5g_v2` | 16 | 264 | 16 | 15 | — | **PASS** |
| 4 | `sky130_serdes_pfd_5g` | `pfd_5g_prog_pdk` | 1 | 112 | 1 | 0 | — | **PASS** |
| 5 | `sky130_serdes_cp_v5` | `cp_5g_prog_pdk` | 1 | 73 | 1 | 0 | — | **PASS** |
| 6 | `sky130_serdes_lf_5g` | `lf_5g_prog_pdk` | 1 | 43 | 1 | 0 | — | **PASS** |
| 7 | `sky130_serdes_ctle_5g` | `serdes_rx_ctle_shunt_5g_w3_pdk` | 8 | 35 | 8 | 8 | `cktir_mutual.sym` | **PASS** |
| 8 | `sky130_serdes_pi_v4_5g` | `serdes_rx_pi_4ph_iq_8ph` | 28 | 962 | 28 | 27 | — | **PASS** |
| 9 | `sky130_serdes_slicer_5g` | `serdes_rx_dt_slicer_5g` | 9 | 67 | 9 | 8 | — | **PASS** |
| 10 | `sky130_serdes_ldo_hv18` | `serdes_pll_supply_hv18_v2_cur_probe` | 32 | 210 | 32 | 31 | — | **PASS** |
| 11 | `sky130_serdes_tcoil_5g` | `hs_tcoil_m5m4_em` | 1 | 13 | 1 | 1 | `cktir_mutual.sym` | **PASS** |
| 12 | `sky130_serdes_hs_esd_5g` | `hbm_source_2kv` | 1 | 6 | 1 | 1 | `cktir_vswitch.sym` | **PASS** |
| — | **Total (12/12 PASS)** | — | **122** | **2,043** | **122** | **114** | — | **PASS** |

## 3. Classic 5T OTA Reference Parity (`--design ota`)

![5T OTA Cross-EDA Migration AC Bode and DC Parity](assets/migration_bode_parity.svg)
