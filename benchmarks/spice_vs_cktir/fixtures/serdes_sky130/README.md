# serdes_sky130 Benchmark Fixtures (MIT License)

Verbatim SPICE netlists vendored from [`why250/serdes_sky130`](https://github.com/why250/serdes_sky130)
for Experiment D (multi-turn hierarchical ECO & 3-arm information-parity evaluation):

- `bias_v2.spice`: 17 `.subckt` modules, 226 elements (`serdes_bias_top_v2` — folded-cascode bandgap + V->I + 4-to-16 CMOS decoder precharge buffer + bias distribution).
- `tx_sst_driver_5g_v6.spice`: 9 `.subckt` modules, 165 elements (`serdes_tx_sst_driver_5g_v6` — 5G SST TX driver + bank hierarchy + Vdrv LDO).
- `monitor.spice`: 7 `.subckt` modules, 109 elements (`serdes_window_cmp` — window comparator + dual reference ladders + 16-tap mux).
- `pll_top_r6_v4p2_saff_full.spice`: 120 `.subckt` modules, 904 elements, 1,831 lines (`pll_top_r6_v4p2_saff` — full chip-level integrated 2 GHz PLL macro combining r6 VCO, BIAS v2 PTAT, HV18 LDO, steering CP v4, loop filter k4, 4x r5 CML->CMOS, and SAFF-TSPC /8 prescaler).
