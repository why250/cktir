# Cross-EDA One-Click Migration & SKY130 SerDes 5G Showcase

Zero-vendor-lock-in demonstration of the completed three-repo bidirectional CktIR stack (`cktir v5.4.1` + `cktir-eda v0.4.0` + `cktir-flow v0.10.2`), featuring **SKY130 SerDes 5G (`SERDES_TCOIL_CTLE_TOP`)** with `K` mutual inductor, `S` voltage-controlled switch, SKY130 PDK models, and hierarchical `CTLE_STAGE` instantiation.

- **Live Interactive Web Demo:** [Explore the SKY130 SerDes Cross-EDA Migration & Schematic Gallery on GitHub Pages](https://why250.github.io/cktir-flow/)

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

## 2. One-Command SKY130 SerDes 5G Xschem Materialization

Materialize the bundled SKY130 SerDes T-Coil + CTLE slice into a drillable Xschem project with `xschemrc`, `.sym`, `.sch`, primitive stubs, and `verify_xschem_extraction()` SVS proof:

```bash
python examples/cross_eda_migration_showcase/materialize_serdes_xschem.py -o /tmp/serdes_xschem

# Or materialize all 12 tasks from a local why250/serdes_sky130 checkout:
python examples/cross_eda_migration_showcase/materialize_serdes_xschem.py \
  --serdes-repo /path/to/serdes_sky130 -o /tmp/serdes_xschem_all
```

## 3. Classic 5T OTA Reference Parity (`--design ota`)

![5T OTA Cross-EDA Migration AC Bode and DC Parity](assets/migration_bode_parity.svg)
