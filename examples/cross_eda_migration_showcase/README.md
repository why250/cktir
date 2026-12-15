# Cross-EDA One-Click Migration & SKY130 SerDes Xschem Showcase

Zero-vendor-lock-in demonstration of the completed three-repo bidirectional CktIR stack (`cktir` + `cktir-eda` + `cktir-flow`).

- **Live Interactive Web Demo:** [Explore the Cross-EDA Migration & Schematic Gallery on GitHub Pages](https://why250.github.io/cktir-flow/)

## 1. Multi-Hop Migration (`Xschem -> KiCad -> LTspice -> SPICE`)

Run the end-to-end 3-EDA loop on `FIVE_T_OTA` with live `ngspice` DC OP + AC Bode (`1 Hz -> 1 GHz`) before/after verification:

```bash
pip install "cktir[eda]"
python examples/cross_eda_migration_showcase/run_showcase.py
```

### Before vs. After Waveform Parity (`ngspice`)

![Cross-EDA Migration AC Bode and DC Parity](assets/migration_bode_parity.svg)

| Hop | Target EDA | Artifact Emitted & Re-Imported | `1-WL SVS` (`L1`) | Electrical Parity (`L2`) |
|---|---|---|---|---|
| 1 | **Xschem** | `FIVE_T_OTA.sch` | PASS (`5 devices, 8 nets, 6 root ports`) | — |
| 2 | **KiCad** | `FIVE_T_OTA.kicad_sch` | PASS (`5 devices, 8 nets, 6 root ports`) | — |
| 3 | **LTspice** | `FIVE_T_OTA.asc` | PASS (`5 devices, 8 nets, 6 root ports`) | — |
| 4 | **SPICE** | `FIVE_T_OTA.sp` | PASS (`5 devices, 8 nets, 6 root ports`) | **PASS (`max \|ΔV_DC\| = 0.000 mV`, `max \|ΔGain\| = 0.000 dB`)** |

### Verified 4×4 Bidirectional Compatibility Matrix (`cktir-eda v0.3.0`)

| Source \ Target | SPICE | Xschem | KiCad | LTspice |
|---|---|---|---|---|
| **SPICE** | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) |
| **Xschem** | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) |
| **KiCad** | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) |
| **LTspice** | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) | PASS (`1-WL SVS`) |

## 2. One-Command SKY130 SerDes 5G Xschem Materialization

Materialize the bundled SKY130 SerDes T-Coil + CTLE slice (exercising `K` mutual inductor, `S` voltage-controlled switch, `sky130_fd_pr` MOS/passives, and hierarchical `CTLE_STAGE` instantiation) into a drillable Xschem project with `xschemrc`, `.sym`, `.sch`, primitive stubs, and `verify_xschem_extraction()` SVS proof:

```bash
python examples/cross_eda_migration_showcase/materialize_serdes_xschem.py -o /tmp/serdes_xschem

# Or materialize all 12 tasks from a local why250/serdes_sky130 checkout:
python examples/cross_eda_migration_showcase/materialize_serdes_xschem.py \
  --serdes-repo /path/to/serdes_sky130 -o /tmp/serdes_xschem_all
```

Sample `serdes_xschem_manifest.json` output:

```json
{
  "status": "passed",
  "mode": "offline_fixture",
  "task_count": 1,
  "tasks": [
    {
      "module": "SERDES_TCOIL_CTLE_TOP",
      "written_files": [
        "CTLE_STAGE.sch",
        "CTLE_STAGE.sym",
        "SERDES_TCOIL_CTLE_TOP.sch",
        "SERDES_TCOIL_CTLE_TOP.spice",
        "cktir_mutual.sym",
        "cktir_vswitch.sym",
        "xschemrc"
      ],
      "has_xschemrc": true,
      "subcircuit_syms": ["CTLE_STAGE.sym"],
      "primitive_stubs": ["cktir_mutual.sym", "cktir_vswitch.sym"],
      "svs_equivalent": true,
      "svs_summary": "EQUIVALENT (14 devices, 12 nets, 8 root ports)"
    }
  ]
}
```
