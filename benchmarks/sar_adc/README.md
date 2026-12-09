# Pillar 2: Hierarchical 8-Bit Differential Monotonic SAR ADC Benchmark Suite

System-level mixed-signal benchmark library verifying CktIR's hierarchical module composition, bus expansion (`<0:7>`), 45-degree cross-coupled dynamic comparator layout, multi-column sub-circuit schematic compilation, EDA roundtrip SVS, and pure-stdlib Radix-2 FFT `@spec` gates.

## Hierarchy (`SAR_ADC_8B_TB` -> `SAR_ADC_8B_TOP`)

| Module | File | Role | Key Stress Point |
|---|---|---|---|
| `SAR_ADC_8B_TB` | `sar_adc_tb.ckt.json` | Top-level testbench | Declarative dynamic `@spec` gates (`enob >= 7.0`, `sndr_db >= 44.0`, `sfdr_db >= 52.0`) |
| `SAR_ADC_8B_TOP` | `sar_adc_top.ckt.json` | 8-bit SAR ADC top | 7 hierarchical sub-module instances, multi-pin bus bindings |
| `BOOTSTRAP_SW` | `bootstrap_sw.ckt.json` | Differential sampling switch | Constant-$V_{gs}$ clock boosting topology |
| `CDAC_ARRAY_8B` | `cdac_array_8b.ckt.json` | 8-bit differential CDAC | Bus expansion (`B_P<0:7>`, `B_N<0:7>`, `C_P<0:7>`, `C_N<0:7>`) |
| `STRONGARM_COMP` | `strongarm_comp.ckt.json` | Dynamic latch comparator | 45-degree cross-coupled regenerative pair Box IR primitive |
| `SAR_LOGIC_8B` | `sar_logic_8b.ckt.json` | Asynchronous control chain | 24 sub-instances (8 `SAR_BIT_SLICE` + 16 `SAR_DAC_DRIVER`) |
| `SAR_BIT_SLICE` | `sar_bit_slice.ckt.json` | Reusable bit-slice latch | Cross-coupled regenerative latch cell |
| `SAR_DAC_DRIVER` | `sar_dac_driver.ckt.json` | Monotonic CDAC driver | Complementary reference switch driver |
| `SAR_CLK_GEN` | `sar_clk_gen.ckt.json` | Async clock generator | Comparator completion detector + internal clock |
| `SAR_BIAS_GEN` | `sar_bias_gen.ckt.json` | Reference / VCM generator | Resistive divider + decoupling capacitors |
