# `serdes_sky130` Hierarchical Benchmark Fixtures

These three pre-layout SKY130 hierarchical SPICE netlists are snapshotted verbatim from [`why250/serdes_sky130`](https://github.com/why250/serdes_sky130) (MIT License) for offline, reproducible Experiment D (Multi-Turn Hierarchical ECO & Three-Arm Information-Parity) benchmarking:

- `bias_v2.spice` (`analog/bias/spice/bias_v2.spice`): 17 `.subckt` modules, 76 primitives + 150 subcircuit instances (226 total elements).
- `tx_sst_driver_5g_v6.spice` (`analog/tx/sst/spice/tx_sst_driver_5g_v6.spice`): 9 `.subckt` modules, 26 primitives + 139 subcircuit instances (165 total elements).
- `monitor.spice` (`analog/common/monitor/spice/monitor.spice`): 7 `.subckt` modules, 51 primitives + 58 subcircuit instances (109 total elements).
