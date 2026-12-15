# Cross-EDA & Multi-PDK Conversion Pitfalls Guide

> **Purpose:** Engineering checklist of subtle failure modes encountered when translating circuits across heterogeneous EDA tools (`Xschem`, `KiCad`, `LTspice`, SPICE/Spectre dialects, and commercial OA/schematic plugins) and PDKs (`sky130`, `gf180mcu`, `ihp_sg13g2`, custom foundry PDKs).
> **Applies To:** `cktir` (`v5.3+`), [`cktir-flow`](https://github.com/why250/cktir-flow), and [`cktir-eda`](https://github.com/why250/cktir-eda).
> **Related Docs:** [`docs/architecture.md`](architecture.md) · [`docs/spec-v0.2.md`](spec-v0.2.md) · [`CONTRIBUTING.md`](../CONTRIBUTING.md).

---

## 1. Device Pin Arity, Substrate Ties & Many-to-One PDK Selection

| Pitfall | Failure Symptom | Guardrail / Design Pattern | Current Status in `cktir` (`main@8ca9211`) |
|---|---|---|---|
| **2-pin ideal vs. 3/4-pin PDK passives** | PDK resistors/capacitors/inductors (`X`-prefixed subckts or `SUB`/`CTRL` primitives) lose substrate/shield connections when exported to 2-pin schematic libraries (`res`/`cap`), breaking `process_exact` LVS/SVS. | Preserve all physical pins (`SUB`, `CTRL`, `B`) in the IR; allow omitting substrate ties only under an explicit, scope-locked `functional_equiv` projection (`VerificationContract`). | `src/cktir/import_spice_pdk.py` (`_parse_pdk_passive_element`, `_format_pdk_primitive_decl`) preserves `SUB`/`CTRL`/`B` on import; `src/cktir/sdk.py` (`VerificationContract`) tracks `process_exact` vs. `functional_equiv`. |
| **Many-to-one PDK ambiguity (`candidates[0]` trap)** | Selecting the first matching device when multiple variants exist (threshold `vt`, voltage `vc`, sheet resistance, or `W`-bin submodels such as `__model` suffixes) silently picks the wrong PDK cell or fails `ngspice` model lookup. | Enforce hard-constraint filtering (arity match, `vc`/`vt`/`envelope` bounds, `max_bin_w`) followed by strict uniqueness: `0` matches -> missing-alignment error, `>1` -> ambiguous error. Never pick `candidates[0]` silently. | `src/cktir/sdk.py` (`DeviceAlignment`, `ParamEnvelope`, `LoweringRule.max_bin_w`) & `src/cktir/profiles.py` (`TargetProfile`) decouple logical `(kind, variant)` from target models. |
| **Global power/ground & single-net aliases (`0` vs `GND` vs `VSS`, `net!`)** | Roundtripping native `.kicad_sch` / `.asc` / `.sch` turns `0` into `GND` or splits implicit power flags from wired nets, failing `1-WL SVS` (`L1`) on native frontend re-import. | Normalize ground/power rails canonically at plugin boundaries, emit explicit single-net power/port flags, and sanitize EDA-reserved characters (`!`, spaces) deterministically on both export and re-import. | Active hardening area in `cktir-eda` (`L1` matrix checks in `src/cktir/interop_matrix.py:evaluate_interop_pair`). |

---

## 2. Units, Dialect Quirks & Parameter Lowering Order

| Pitfall | Failure Symptom | Guardrail / Design Pattern | Current Status in `cktir` (`main@8ca9211`) |
|---|---|---|---|
| **`M` vs `Meg` scale trap (9-order bug)** | Standard SPICE and LTspice treat `1M` / `1m` as **milli** (`1e-3`), not mega (`1e6`). Passing `1M` verbatim shrinks `1 MOhm` resistors to `1 mOhm`. | Normalize engineering suffixes canonically (`m` -> `1e-3`, `meg` -> `1e6`) in one shared parser/formatter; emit `Meg` explicitly in SPICE/LTspice dialects and strip dialect-specific trailing units (`ohms`, `sec`, `A`, `V`) on import. | Implemented in `src/cktir/fmt.py` (`parse_eng_number`, `normalize_eng_number`: `-3 -> "m"`, `6 -> "meg"`); external `.cir`/`.asc` emitters must map `meg` carefully. |
| **LPE parasitic & default-value bloat on import** | Imported PDK/extracted SPICE netlists carry layout parasitics (`ad`, `as`, `pd`, `ps`, `nrd`, `nrs`, `sa`/`sb`/`sd`/`sca`/`scb`/`scc`, `dtemp`, `sigma`) and default `m=1` / `nf=1` that pollute source IR diffs. | Keep layout parasitics out of coordinate-free source IR (route PEX netlists through non-invasive binding + pre/post delta auditing); recognize empty `0`-device `.subckt` wrappers as blackbox external macros rather than dropping them. | Non-invasive PEX handled via `src/cktir/sim_pex.py`; open-PDK `.lib`/`.include` filtering in `src/cktir/import_spice_pdk.py` (`_is_known_pdk_lib_ref`). Keep stripping redundant defaults on project import. |
| **Hidden PDK callback order & derived formulas** | GUI tools recompute `tw = w * nf`, resistor series segments, MIM cap area/perimeter, or implicit bulk ties in a fixed property write order (`cdf_write_order`). Writing properties out of order or skipping headless lowering produces mismatched netlists. | Separate three explicit representations in PDK/backend adapters: (1) source IR parameters, (2) ordered GUI property writes, and (3) expected netlist evaluation assertions (`max_bin_w`, `w * nf`, `m` replication). Preserve tool-specific metadata losslessly in namespaced `extensions`. | `src/cktir/sdk.py:DomainManifest.lower_device` handles `max_bin_w`/`w`/`nf`/`m` lowering; `src/cktir/model.py` + `src/cktir/profiles.py` preserve `extensions` ignored by `1-WL SVS`. |

---

## 3. Symbol Geometry, Grid Calibration & Axial Pin Re-Anchoring

| Pitfall | Failure Symptom | Guardrail / Design Pattern | Current Status in `cktir` (`main@8ca9211`) |
|---|---|---|---|
| **Incompatible symbol sizes & grids across EDA tools** | Xschem (`20`-unit grid), LTspice (`16px`), KiCad (`1.27mm`/`2.54mm`), and custom OA libraries all have different symbol bounding boxes and pin offsets. Naive uniform coordinate scaling misaligns pins and adds jogs or pin-crossing shorts. | Never copy raw pixel/mm coordinates into core IR. Pass abstract topology layout via `ModuleGeometryPlan`, scale by each tool's pitch ratio, select the minimal-bend **D4 orientation** (`R0/R90/R180/R270/MX/MY`), and anchor device origins along pin-approach axes before orthogonal wire routing. | Contract codified in `src/cktir/schematic/api.py` (`PlacedSymbolPlan`, `ModuleGeometryPlan`, `validate_geometry_plan`); native symbol offset calibration and D4 re-anchoring live in [`cktir-eda`](https://github.com/why250/cktir-eda). |
| **Accidental wire-to-unrelated-pin shorts & T-junctions** | Orthogonal trunk/L-bend segments passing over a neighboring device pin or ending on a foreign wire create silent electrical shorts when native tools extract schematics. | Quantize wire and pin checks onto integer grid ticks, forbid segments intersecting unrelated pin coordinates, and reject cross-net T-junctions before writing schematic files. | Enforced by native schematic roundtrip tests and `cktir-eda` collision-aware routing. |

---

## 4. Silent Netlist Drift & Destructive Import Traps

| Pitfall | Failure Symptom | Guardrail / Design Pattern | Current Status in `cktir` (`main@8ca9211`) |
|---|---|---|---|
| **Mutating or locking original projects during import** | Running netlist extraction directly inside a user's source workspace can leave lock files (e.g., `.cdslck`) or dirty modified views. | Isolate third-party project extraction inside a temporary read-only sandbox directory and copy only extracted canonical artifacts into the IR workspace. | `src/cktir/import_spice.py` & `import_spice_lex.py` (`_is_sandbox_safe_include`) validate includes; external project importers should always extract in an isolated temp sandbox. |
| **Trusting export exit code `0` without native roundtrip proof** | A generator prints valid syntax (`rc=0`) while leaving subtle floating pins, swapped differential pairs, or missing subcircuit ports. | Never consider cross-EDA migration verified on syntax alone. Re-import the materialized **native artifact** (`.sch`, `.kicad_sch`, `.asc`) through a `FrontendPlugin` (or native tool extraction), require **`L1` (`1-WL SVS`) equivalence**, and verify **`L2` (`< 1%` finite DC/AC parity)** under live simulation. | Automated in `src/cktir/interop_matrix.py` (`evaluate_interop_pair`, `FidelityReport`, `_compare_dc`) and exposed via `cktir plugin-check --matrix`. |

---

## 5. Checklist for New Frontend / Backend / PDK Contributors

1. **Pins & Rails:** Does a roundtrip preserve 3/4-terminal PDK passives (`B`/`SUB`/`CTRL`) and map `0`/`GND`/`VSS`/ports without `1-WL SVS` mismatches?
2. **Units & Params:** Are `m` vs. `meg` suffixes, braces `{EXPR}`, and `nf`/`m`/`max_bin_w` folding handled without mutating the source IR?
3. **Geometry:** Does materialization consume `ModuleGeometryPlan` cleanly, resolve D4 pin offsets on the tool's legal grid, and produce `0` wire-to-pin shorts?
4. **Honest Evidence:** Does `cktir plugin-check <name> --matrix` report passing **`L1`** (via native `FrontendPlugin` re-import) and explicit **`L2`** finite parity?
