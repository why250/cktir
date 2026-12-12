# External Open-PDK Circuit Corpus — Attribution & Licensing

This directory contains lightweight SPICE netlist snapshots (~121 KB total) curated from permissively licensed open-source silicon / open-PDK repositories for offline regression testing of `cktir`'s SPICE importer, 1-WL SVS isomorphism prover, schematic compiler, ALIGN constraint exporter, and RC PEX binding pipeline.

| Corpus ID | PDK | Upstream Repository | Commit | License | Upstream File |
|---|---|---|---|---|---|
| `sky130_opamp_cascode` | SKY130 | https://github.com/embelon/SKY130_OpAmp | `c26869301dd6` | Apache-2.0 | `03_Layout/opamp_cascode.spice` |
| `sky130_por_comparator` | SKY130 | https://github.com/efabless/sky130_sw_ip__por | `a6e726a4ccbd` | Apache-2.0 | `netlist/schematic/sky130_sw_ip__por.spice` |
| `sky130_isolated_switch` | SKY130 | https://github.com/RTimothyEdwards/chipalooza_projects_1 | `a1866c4139e4` | Apache-2.0 | `netlist/schematic/isolated_switch.spice` |
| `sky130_bias_nstack` | SKY130 | https://github.com/RTimothyEdwards/chipalooza_projects_1 | `a1866c4139e4` | Apache-2.0 | `netlist/schematic/bias_generator.spice` |
| `sky130_sar9b_adc` | SKY130 | https://github.com/wulffern/sun_sar9b_sky130nm | `be9c490a88c8` | Apache-2.0 | `design/SUN_SAR9B_SKY130NM.spice` |
| `ihp_tinywhisper_mfb_lpf` | IHP SG13G2 | https://github.com/iic-jku/TinyWhisper | `fef492849a00` | SHL-2.1 (Solderpad Hardware License v2.1) | `ihp130/macros/iqmod/netlist/schematic/iqmod_mfb_lpf_magic.spice` |
| `ihp_tinywhisper_iq_mixer` | IHP SG13G2 | https://github.com/iic-jku/TinyWhisper | `fef492849a00` | SHL-2.1 (Solderpad Hardware License v2.1) | `ihp130/macros/iqmod/netlist/schematic/iqmod_mixer_magic.spice` |
| `ihp_sg13g2_inv_pex` | IHP SG13G2 | https://github.com/iic-jku/ihp-sg13g2-ams-chip-template | `789d094e184f` | SHL-2.1 (Solderpad Hardware License v2.1) | `macros/inverter/netlist/pex/inverter_klayout_pex_1.spice` |
| `gf180_inv_pre_pex` | GF180MCU | https://github.com/sscs-ose/sscs-chipathon-2026 | `daf9b570a457` | Apache-2.0 | `resources/Analog/eda/magic-files/inv1-xschem.spice`, `inv1-pex.spice` |
| `sky130_sar12_*` (6 modules) | SKY130 | https://github.com/why250/SAR_ADC_12bit | `e830a7501b71` | Apache-2.0 | `layout/SAR_ADC_12bit_sch.spice`, `layout/subcells/*/{*_sch,*_flat}.spice` |

All upstream netlists remain under their respective original licenses and copyrights.
