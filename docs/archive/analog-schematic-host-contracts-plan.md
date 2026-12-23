# CMOS Analog Schematic Host Contracts (Vector Dual-View, Three-Tier Net Stratification & Level-0 SPICE Triage) Improvement Plan

- **Status:** `Completed` (Archived — S1–S4 implemented and verified on `feat/analog-schematic-host-contracts`)
- **Baseline:**
  - Canonical upstream `main`: `origin/main@c1d79da` (`v6.0.0` + `#138` + `#139`, verified `2026-12-22`: `48` modules in `src/cktir/`, `Ring-1 = 8,229 / 9,240` non-blank LOC [`1,011` LOC headroom], frozen `Ring-2 = 2,230 / 2,260` non-blank LOC, `total = 10,459 / 11,500` non-blank LOC, `API_VERSION == 2`, `dependencies = []`, `30` CLI subcommands, `21` full / `11` core MCP tools). *(Delta vs. local branch `5847e2d` is `+4` non-blank LOC in `src/cktir/semantics.py`: `313 -> 317`.)*
  - Local working branch at authoring time: `chore/v6-per-ring-budget-and-pretag-polish@5847e2d` (`Ring-1 = 8,225 / 9,240`, `total = 10,455 / 11,500`, `320` pytest tests collected locally). Implementation MUST branch from `origin/main@c1d79da` (or latest `origin/main` after re-checking §5.3 validity per [`docs/development-workflow.md`](../development-workflow.md)).
- **Workflow revision:** `why250/cktir@5847e2d` (`docs/development-workflow.md`)
- **Target repositories and compatibility constraints:** `why250/cktir` only (`cktir/v0.1` and `cktir/v0.2` 100% backward-compatible, `API_VERSION == 2` unchanged, `dependencies = []`, `Ring-1 <= 9,240` LOC, `Ring-2 == 2,230` untouched, `<= 600` LOC/module, `<= 250` LOC/CLI module; zero breaking changes to released `why250/cktir-flow` or `why250/cktir-eda`, while unblocking their companion folded-array, 3-tier routing, and `.sch` de-gauging milestones).
- **Related Docs:** [`docs/architecture.md`](../architecture.md) · [`docs/papers/gauge-invariant-analog-schematic-textualization.md`](../papers/gauge-invariant-analog-schematic-textualization.md) · [`docs/spec-v0.2.md`](../spec-v0.2.md) · [`docs/development-workflow.md`](../development-workflow.md) · [`docs/improvement-plan-template.md`](../improvement-plan-template.md).

---

## 1. Problem and evidence

This milestone establishes the host-side foundation required by the open-source CMOS analog IC charter (`docs/architecture.md` §1.1 & §1.5). Each gap below separates **measured observations** from **architectural inferences**.

| ID | Gap Area | Measured Code Evidence (`file:symbol`, baseline `5847e2d` / `origin/main@c1d79da`) | Architectural Inference |
|---|---|---|---|
| **G1** | Eager scalar expansion & missing comma-vector tokens erase array visual abstraction | `src/cktir/model.py:Module` (`L83–101`, `86` non-blank LOC) stores only flat scalar `ports`, `devices`, and `instances`. `src/cktir/parser.py:_parse_module_object` (`L308–325`, `478` non-blank LOC) expands `<start:end>` ports, `_expand_device_array` (`L40–92`), and `_expand_instance_array` (`L242–290`) eagerly into scalar dicts and lacks comma-list vector tokens (`<v0,v1,...>`) for weighted arrays or daisy-chained buses. Consequently, `benchmarks/sar_adc/cdac_array_8b.ckt.json` (`L13–28`) writes `16` separate weighted capacitors (`16f..2048f`) and `benchmarks/sar_adc/sar_logic_8b.ckt.json` (`L26–57`) writes `32` scalar instances. | Downstream `cktir-flow` and `XschemBackend` cannot render an 8-bit/12-bit CDAC or switch bank as a single compact bused array symbol unless `Module` preserves pre-expansion folded descriptors alongside its scalar electrical truth. |
| **G2** | Geometry validator & zero-trust SVG auditor reject folded array anchors and lack 3-tier CMOS net stratification | `src/cktir/schematic/api.py:validate_geometry_plan` (`L65–68`, `91` non-blank LOC) requires `set(module.devices) \| set(module.instances)` in `plan.placements`, rejecting a folded `placements["C_P<0:7>"]`. `src/cktir/schematic/_audit.py:audit_svg_connectivity` (`L253–262`, `261` non-blank LOC) checks only scalar `(ref, pname)` / `(f"inst:{iname}", pname)` keys in `compiled.pin_coords`. `src/cktir/schematic/_metrics.py:LayoutMetrics` (`L10–45`, `61` non-blank LOC) exposes `distant_net_stubs: int = 0` without separating Tier-1 `G_sig` signal nets from Tier-2 (`B==S`, `D==G`, `SUB==P/N`) micro-ties or Tier-3 bulk/rail/clock stubs, and `cktir.schematic` has no deterministic 3-tier net classifier. | Without host-side array-anchor equivalence and canonical Tier-1/2/3 net classification, any `cktir-flow` upgrade that folds bused arrays or converts 4-terminal CMOS bulk/clock wires into local badges would either fail host geometry/SVG audits or incur false `distant_net_stubs` penalties. |
| **G3** | Bare open-PDK SPICE imports leave relative `.include` files unexpanded and default 100% of unannotated ports to `"inout signal"` | `src/cktir/import_spice.py:import_spice_with_ledger` (`L280–283`, `L305–319`, `456` non-blank LOC) and `import_spice_file` (`L464–480`) record sandbox-safe relative `.include` directives as `"preserved"` without reading the included file's `.subckt`/`.model` definitions (causing `benchmarks/external_fetch.py:L138–163` and `examples/cross_eda_migration_showcase/materialize_serdes_xschem.py:L204–212` to concatenate `_combined.spice` externally), and assign `"inout signal"` to every `.subckt` port lacking Xschem `*.ipin/*.opin` comments or an exact match against `8` hardcoded supply names. | Missing `.subckt` signatures fall back to synthetic `P1..Pk` pin names (`L194`), and all-`inout` ports deprive `cktir-flow` of left-to-right causal anchors during Pipeline B Level-0 triage. |
| **G4** | Flat SPICE import lacks lossless isomorphic array folding | `src/cktir/import_spice.py` imports contiguous indexed device/instance banks (`C_P0..C_P7`, `XDRV0..XDRV7`) strictly as `N` scalar declarations with no opt-in folding pass. | Real flat/semi-flat open-PDK netlists remain verbose and hard to read until an opt-in, SVS-guarded folding pass recovers compact `<start:end>` / `<v0,v1,...>` declarations. |

### Reproducible baseline probe

```bash
python - <<'PY'
from pathlib import Path
from cktir.parser import load_design
from cktir.import_spice import import_spice_with_ledger
from cktir.schematic.api import ModuleGeometryPlan, PlacedSymbolPlan, validate_geometry_plan

# G1: CDAC_ARRAY_8B has no folded descriptor on Module
cdac = load_design(Path("benchmarks/sar_adc/cdac_array_8b.ckt.json")).root
print("G1 device_count:", len(cdac.devices), "has_device_arrays:", hasattr(cdac, "device_arrays"))

# G2: validate_geometry_plan rejects a folded array anchor
plan = ModuleGeometryPlan(
    module_name=cdac.name, grid_step=10.0,
    placements={"C_P<0:7>": PlacedSymbolPlan("C_P<0:7>", 0.0, 0.0), "C_N<0:7>": PlacedSymbolPlan("C_N<0:7>", 40.0, 0.0),
                "C_DUMMY_P": PlacedSymbolPlan("C_DUMMY_P", 0.0, 40.0), "C_DUMMY_N": PlacedSymbolPlan("C_DUMMY_N", 40.0, 40.0)},
    wires={},
)
print("G2 errors:", validate_geometry_plan(plan, cdac)[:1])

# G3: bare SPICE import leaves .include unread and marks all non-supply ports inout
mods, ledger = import_spice_with_ledger(
    '.include "sub/leaf.spice"\n.subckt OTA INP INN VBN OUT VDD VSS\nM1 OUT INP TAIL VSS nmos w=10u l=180n\nM2 D1 INN TAIL VSS nmos w=10u l=180n\nM0 TAIL VBN VSS VSS nmos w=10u l=180n\n.ends\n'
)
print("G3 ports:", mods["OTA"]["ports"], "include_fates:", [(e.fate, e.text) for e in ledger.entries if e.text.startswith(".include")])
PY
```

---

## 2. Goals and non-goals

### Goals
1. **Dual-View Vector Preservation (`G1`):** Add comma-vector token expansion (`<v0,v1,...>`) and additive folded vector descriptors (`PortBus`, `DeviceArray`, `InstanceArray`) on `Module`, keeping `Module.ports`/`devices`/`instances` flat scalar dicts, Merkle hashes, `1-WL SVS`, and emitted SPICE 100% unchanged.
2. **Array-Aware Audit & Three-Tier Visual Net Classification (`G2`):** Add deterministic `VisualNetTiers` / `classify_visual_nets(module)`, additive `LayoutMetrics.tier1_distant_stubs: int | None = None`, and array-anchor equivalence in `validate_geometry_plan` and `audit_svg_connectivity`.
3. **Level-0 Multi-File SPICE Triage (`G3`):** Implement sandboxed recursive `.include` inlining (with canonical path containment, symlink-escape rejection, and cycle detection) plus conservative topological `.subckt` port direction/category inference.
4. **Opt-In SVS-Guarded Array Folding (`G4`):** Add `fold_arrays: bool = False` (`cktir import-spice --fold-arrays`) verified by internal `1-WL SVS` parity check with safe unfolded fallback.

### Non-goals
- Do **not** modify `why250/cktir-flow` placement/routing/scorer or `why250/cktir-eda` `.sch` de-gauging in this PR (those follow as companion downstream PRs consuming these host contracts).
- Do **not** touch any frozen Ring-2 module (`gmid.py`, `gmid_sizing.py`, `workbench_opt.py`, `sim_mc.py`, `sim_pex.py`, `measure_extended.py`, `measure_fft.py`, `measure_serdes.py`).
- Do **not** add any 49th module to `src/cktir/` (keeping `pure_ring1_relpaths` in `tests/test_v32_architecture_guardrails.py` clean) or introduce any third-party runtime dependency.
- Do **not** add or remove CLI subcommands (stays strictly `30`: `28` top + `2` `edit`) or MCP tools (`21` full / `11` core).
- Do **not** bump `API_VERSION` (remains `2`; all additions use backward-compatible defaults).

---

## 3. Invariants

- **Zero Core Runtime Dependencies:** `pyproject.toml` `dependencies = []`, Python `>= 3.11`, Apache-2.0 clean repository (no vendored unlicensed netlists).
- **Per-Ring & Per-Module LOC Budgets** (`tests/test_v32_architecture_guardrails.py`):
  - `Ring-1 <= 9,240` non-blank LOC (projected `~8,569`, retaining `~671` LOC headroom).
  - `Ring-2 == 2,230 <= 2,260` non-blank LOC (zero edits).
  - Total `src/cktir/` `<= 11,500` non-blank LOC (projected `~10,799`).
  - Per-module cap `<= 600` non-blank LOC (`parser.py <= 535`, `import_spice.py <= 505`, `schematic/_audit.py <= 325`).
  - CLI per-module cap `<= 250` non-blank LOC (`cli/_ir.py <= 240`; baseline `225`).
- **Ring Isolation:** Zero Ring-1 $\rightarrow$ Ring-2 or `benchmarks` imports (`test_three_ring_boundary_and_zero_reverse_imports`).
- **Electrical, SPICE & Merkle Invariance:** For any module written in scalar vs. folded `<start:end>` / `<v0,v1,...>` form, scalar `Module.devices`/`instances`, `_module_canonical_payload` Merkle hash, `emit_netlist`, and `check_svs` remain identical.
- **Full CI Green:** All required GitHub Actions jobs (`docs-and-changes`, `test-and-lint (3.12)`, `plugin-matrix-cktir-flow`, plus `full-ci` label `test-compat` 3.11/3.13 and `wheel-install-check`) pass green on the pushed head before review/merge.

---

## 4. Approach and slice commits

Each slice is capped below `~120` net production LOC (well under the `300–500` LOC slice soft ceiling). Per [`docs/development-workflow.md`](../development-workflow.md#62-slice-commits-and-rollback), request an interim checkpoint verification after `S1 + S2` before finishing `S3 + S4`.

| Slice commit | Scope | Depends on | Estimated change size | Risk |
|---|---|---|---|---|
| **S1** | Comma-vector token expansion (`<v0,v1,...>`) & dual-view `PortBus` / `DeviceArray` / `InstanceArray` metadata on `Module` (`model.py`, `parser.py`, `docs/spec-v0.2.md`, `tests/test_vector_dual_view.py`) | `origin/main@c1d79da` | `+~75` src / `+~140` test | Medium |
| **S2** | Deterministic 3-tier CMOS visual net classifier (`VisualNetTiers`, `classify_visual_nets`), `LayoutMetrics.tier1_distant_stubs`, & array-anchor equivalence in `validate_geometry_plan` + `audit_svg_connectivity` (`schematic/api.py`, `_metrics.py`, `_audit.py`, `__init__.py`, `tests/test_visual_net_tiers_and_array_audit.py`) | S1 | `+~115` src / `+~160` test | Medium |
| **S3** | Level-0 SPICE triage: sandboxed recursive `.include` inlining & conservative topological `.subckt` port causality inference (`import_spice_lex.py`, `import_spice.py`, `cli/_ir.py`, `tests/test_spice_level0_triage.py`) | None *(sequenced after S2)* | `+~95` src / `+~150` test | Medium |
| **S4** | Opt-in isomorphic array folding (`fold_arrays=True` / `cktir import-spice --fold-arrays`) with internal `1-WL SVS` parity assertion (`import_spice_lex.py`, `import_spice.py`, `cli/_ir.py`, `tests/test_spice_array_folding.py`) | S1, S3 | `+~55` src / `+~120` test | Low |

### S1 · Exact interface contracts (`model.py`, `parser.py`)

```python
@dataclass(frozen=True)
class PortBus:
    raw_name: str               # e.g. "B_P<0:7>"
    members: tuple[str, ...]    # e.g. ("B_P0", ..., "B_P7")
    direction: str              # "in" | "out" | "inout"
    category: str = "signal"

@dataclass(frozen=True)
class DeviceArray:
    raw_ref: str
    kind: str
    variant: str
    members: tuple[str, ...]
    pin_bindings: dict[str, str]              # pin_name -> unexpanded bus/broadcast token
    value: str | None = None
    params: dict[str, str] = field(default_factory=dict)
    weight_mode: str = "uniform"              # "uniform" | "binary_weighted" | "heterogeneous"
    weights: tuple[str, ...] = ()             # expanded per-member values/multipliers when non-uniform

@dataclass(frozen=True)
class InstanceArray:
    raw_name: str
    module_name: str
    members: tuple[str, ...]
    pin_bindings: dict[str, str]              # port_tok -> net_tok (pre-expansion)
    param_bindings: dict[str, str] = field(default_factory=dict)
```

- Add default-empty fields on `Module`: `port_buses: tuple[PortBus, ...] = ()`, `device_arrays: tuple[DeviceArray, ...] = ()`, `instance_arrays: tuple[InstanceArray, ...] = ()`.
- Add `_expand_vector_token(token: str) -> list[str] | None` in `src/cktir/parser.py` handling `<a,b,c,...>` comma lists (2+ non-empty items outside `{...}` braces) alongside `_expand_bus_token` (`<start:end>` / `[start:end]`), emitting `BUS_WIDTH_MISMATCH` on width mismatch.
- Classify `DeviceArray.weight_mode` deterministically using `fmt.parse_eng_number` on expanded `value` or `m` tokens: all equal -> `"uniform"`; positive monotonic ratio-2 sequence across all members -> `"binary_weighted"`; otherwise `"heterogeneous"`.

### S2 · Exact interface contracts (`schematic/api.py`, `_metrics.py`, `_audit.py`, `__init__.py`)

```python
@dataclass(frozen=True)
class VisualNetTiers:
    tier1_signal_nets: frozenset[str]
    tier2_micro_ties: tuple[tuple[str, str, str], ...]   # (ref, pin_a, pin_b), e.g. ("M1", "B", "S")
    tier3_stub_nets: frozenset[str]

def classify_visual_nets(module: Module, *, high_fanout_threshold: int = 8) -> VisualNetTiers: ...
```

- **Classification rules** (reusing `semantics.build_signal_graph` / `motifs.classify_rails` so `ports` and `semantics.rails` stay single-source-of-truth):
  - **Tier 3 (`tier3_stub_nets`):** all `power` / `ground` / `mid` rails, any net tied solely to `B`/`SUB`/`DNW`/`ISO` substrate pins plus rails, any `port` with `category in ("clock", "digital")`, and non-differential nets whose **folded visual incident pin count** (counting each folded `DeviceArray`/`InstanceArray` symbol once rather than `N` expanded scalar pins) is `>= high_fanout_threshold`, **excluding** any net explicitly declared in `semantics.signal_paths` or `semantics.feedback_nets` (preventing false downgrade of critical analog summing nodes such as SAR CDAC `VTOP` or current-steering DAC outputs).
  - **Tier 2 (`tier2_micro_ties`):** per-device same-ref self-ties where `B == S`, `D == G`, or `SUB in (P, N)`.
  - **Tier 1 (`tier1_signal_nets`):** all remaining non-rail signal nets in `G_sig` (disjoint from `tier3_stub_nets`).
- Add `tier1_distant_stubs: int | None = None` to `LayoutMetrics` (default `None` so existing `cktir-flow` releases remain unbroken and `hard_gates_passed` logic is unchanged).
- `validate_geometry_plan(plan, module)`: for each `arr` in `module.device_arrays` / `module.instance_arrays`, accept **either** the single folded anchor (`arr.raw_ref` / `arr.raw_name`) **or** complete coverage of all `arr.members`; reject mixed partial coverage or missing anchors.
- `audit_svg_connectivity(compiled, module)`: when `compiled.pin_coords` supplies folded keys `(arr.raw_ref, pname)` or `(f"inst:{arr.raw_name}", pname)`, bind them against `arr.pin_bindings[pname]` bus/broadcast net names (recognizing bus port badges `port:<name>` and stub pills `stub:<name>`); scalar-keyed SVGs behave identically to `v6.0.0`.

### S3 · Exact interface contracts (`import_spice_lex.py`, `import_spice.py`, `cli/_ir.py`)

```python
def import_spice_file(
    path: str | Path,
    out_dir: str | Path,
    *,
    pdk_profile: str = "auto",
    emit_pdk_stdcell_stubs: bool = True,
    resolve_includes: bool = True,
    sandbox_root: str | Path | None = None,
    fold_arrays: bool = False,
) -> list[Path]: ...
```

- CLI (`cktir import-spice`): add `--sandbox-root` (defaulting to the nearest ancestor directory containing `.git`, falling back to the input file's parent directory so multi-directory repo layouts like `netlists/top/` including `../blocks/` work out of the box) and `--fold-arrays` (default `False`). Keep helper logic inside `import_spice_lex.py` so `import_spice.py <= 505` LOC and `cli/_ir.py <= 240 / 250` LOC.
- **Sandboxed recursive `.include`:** Resolve every non-PDK `.include` target via `Path.resolve()` and enforce containment inside `(Path(sandbox_root) if sandbox_root else src.parent).resolve()`. Reject `..` traversal, absolute external paths, and symlink escapes with ledger fate `"refused"`, code `SPICE_INCLUDE_SANDBOX_VIOLATION`, and an actionable hint instructing the caller to pass `--sandbox-root <repo_root>` when intentionally importing cross-directory netlists. Track active inclusion stack to terminate cycles cleanly with `SPICE_INCLUDE_CYCLE`. Preserve open-PDK `.lib`/`.include` references matched by `_is_known_pdk_lib_ref` as `"pdk_lib_ref"`.
- **Conservative topological port causality (`_infer_subckt_port_roles`):**
  1. Explicit Xschem `*.ipin` / `*.opin` / `*.iopin` directives always win.
  2. Supply/ground names or substrate-only (`B`/`SUB`/`DNW`/`ISO`) ports $\rightarrow$ `"inout power"`.
  3. Ports touching strictly control-only terminals (non-diode MOS `G`, `vswitch`/`vcvs`/`vccs` `CP`/`CN`, non-diode BJT `B`, or `in`-only child instance ports) $\rightarrow$ `"in clock"` / `"in digital"` (name pattern), `"in bias"` (feeds only tail/mirror bias gates), or `"in signal"`.
  4. Ports driven strictly by active `D`/`C` or controlled-source `P`/`N` outputs with zero bilateral pass-gate (`D`+`S` transmission gate / `vswitch` `P`/`N`) or passive-only ambiguity $\rightarrow$ `"out signal"`.
  5. Everything else falls back conservatively to `"inout signal"`.

### S4 · Exact interface contracts (`import_spice_lex.py`, `import_spice.py`, `cli/_ir.py`)

- When `fold_arrays=True`, scan each imported `.subckt` for contiguous indexed groups (`0..N-1` or `N-1..0`, `width >= 2`) sharing `(kind, variant)` (devices) or `module_name` (instances) with identical scalar/broadcast pins and strictly linear indexed pins or comma-vector parameters.
- Before replacing scalar declarations with a folded `<start:end>` / `<v0,v1,...>` entry, run an internal `check_svs(unfolded_design, folded_design)` equivalence proof; if any candidate group fails validation or breaks SVS, leave that group unfolded without aborting import.

---

## 5. Acceptance criteria (definition of done)

| Criterion | Baseline (`origin/main@c1d79da`) | Target After `S1–S4` | Catching Test / Command |
|---|---|---|---|
| `src/cktir/` module count & LOC budgets | `48` mods, `Ring-1 = 8,229 / 9,240`, `Ring-2 = 2,230 / 2,260`, `cli/_ir.py = 225 / 250` | `48` mods, `Ring-1 <= 8,600 / 9,240`, `Ring-2 == 2,230`, `cli/_ir.py <= 240 / 250`, `dependencies = []` | `pytest -q tests/test_v32_architecture_guardrails.py` |
| Dual-view vector parity (`CDAC_ARRAY_8B`, `SAR_LOGIC_8B`) | No folded descriptors; `18` device lines / `32` instance lines | Folded forms (`4` device / `4` instance lines) produce identical Merkle hash, byte-identical SPICE, and `check_svs.equivalent == True` | `pytest -q tests/test_vector_dual_view.py` |
| Array-anchor geometry & SVG audit + negative controls | Rejects `C_P<0:7>` anchor; scalar-only audit | Folded array SVGs pass `0/0/0`; disconnected bus -> open, shorted `B_P<0:7>`/`B_N<0:7>` -> short, partial scalar+array placement -> validation error | `pytest -q tests/test_visual_net_tiers_and_array_audit.py` |
| Three-tier CMOS net classification (`12` Pillar-1 `analog_ip` cells) | Not implemented | `100%` disjoint partition: `VDD`/`VSS` & rail-tied `B` in Tier-3, `B==S`/`D==G` in Tier-2, diff/gain & `signal_paths`/`feedback_nets` summing nodes (e.g. folded `VTOP`) stay in Tier-1 | `pytest -q tests/test_visual_net_tiers_and_array_audit.py` |
| Multi-file `.include` sandbox & cycle safety | Relative `.include` unread; no cycle check | `sub/leaf.spice` resolves exact `.subckt` names (`0` synthetic `P1..Pk`); `../escape` & symlink escape -> `SPICE_INCLUDE_SANDBOX_VIOLATION`; `A->B->A` -> `SPICE_INCLUDE_CYCLE` | `pytest -q tests/test_spice_level0_triage.py` |
| Port causality precision & conservative negative controls | All non-supply ports default to `inout signal` | Bare `5T OTA` infers `INP/INN -> in signal`, `VBN -> in bias`, `OUT -> out signal`, `VDD/VSS -> inout power`; transmission gate data & T-coil ports stay `inout signal` | `pytest -q tests/test_spice_level0_triage.py` |
| Opt-in `--fold-arrays` roundtrip SVS | Not implemented | Contiguous uniform & binary-weighted SPICE banks fold cleanly with `check_svs.equivalent == True`; non-isomorphic banks stay unfolded | `pytest -q tests/test_spice_array_folding.py` |
| Existing benchmark & plugin-bridge regressions | `37/37` internal + external_pdk; `SAR12` top `0/0/0` | Zero regressions across all `37/37` tasks, `audit_sar12_top.py --compiler flow --strict`, and `test_flow_bridge_integration.py` | `L2` / `L3` commands below |

---

## 6. Verification plan

| Layer | Status Target | Commands |
|---|---|---|
| **L1 (Unit, lint, guardrails & hygiene)** | `PASS` | `ruff check src tests && PYTHONPATH=src pytest -n auto -q && PYTHONPATH=src pytest -q tests/test_packaging_and_docs_hygiene.py tests/test_v32_architecture_guardrails.py` |
| **L2 (Cross-repo plugin bridges)** | `PASS` | `CKTIR_REQUIRE_FLOW_BRIDGES=1 pytest -q -rs tests/test_flow_bridge_integration.py` (with `cktir-flow@main` & `cktir-eda@fc62a1d`) |
| **L3 (Benchmarks & strict SAR12 audit)** | `PASS` | `python benchmarks/run_bench.py --suite all --skip-render --benchmarks-root benchmarks` (core) and `python benchmarks/run_bench.py --suite all --compiler flow --benchmarks-root benchmarks && python benchmarks/external_pdk/audit_sar12_top.py --compiler flow --strict --out /tmp/sar12_top_flow` (paired CI) |
| **L4 (Blind layout evaluation)** | `N/A` | Host-only contract milestone: no layout algorithm, heuristic weight, or scorer weight changes in `why250/cktir`. Blind evaluation applies to the downstream `why250/cktir-flow` milestone consuming these contracts. |
| **L5 (Clean wheel smoke)** | `PASS` | `uv build --wheel . --out-dir /tmp/cktir_wheels`, install into isolated venv without `PYTHONPATH=src`, verify `API_VERSION == 2` and `pytest -q -rs tests/test_flow_bridge_integration.py` (`full-ci` label on PR). |

### §6.1 Handoff packet template (for fresh implementation conversation)

```text
Repository, PR, branch and expected head SHA: why250/cktir, <PR #>, feat/analog-schematic-host-contracts, base origin/main@c1d79da
Plan path, approved plan commit SHA and maintainer decision reference: docs/plans/analog-schematic-host-contracts-plan.md, <approved_sha>, <PR/comment link>
Baseline commit and dependency revisions: origin/main@c1d79da (v6.0.0 + #138 + #139), cktir-flow@main, cktir-eda@fc62a1d
Slice commits to implement, in order: S1 -> S2 (interim checkpoint) -> S3 -> S4
Out-of-scope areas that must not change: Ring-2 modules, API_VERSION (stay 2), CLI command count (30), MCP tool count (21/11), dependencies = [], cktir-flow/cktir-eda repos
Acceptance criteria and verification commands: Section 5 & Section 6 (L1-L3 + full-ci L5)
Known risks and stop conditions: Section 7 (stop if Ring-1 > 9,240, any module > 600, cli/_ir.py > 250, or SVS/Merkle parity fails)
```

---

## 7. Risks, rollback, and stop conditions

| Risk | Likelihood | Concrete Mitigation & Catching Test |
|---|---|---|
| **`cli/_ir.py` hits the `250`-LOC cap** (baseline `225 / 250`) | Medium | Only register `--sandbox-root` and `--fold-arrays` flags in `cli/_ir.py` (`<= +12` LOC); keep all traversal/folding logic inside `import_spice_lex.py`. Caught by `test_cli_package_subcommands_and_module_entrypoint`. |
| **False `out` direction lock on bidirectional CMOS nodes** (e.g., transmission gates, diode-tied mirrors, passive T-coils) | Medium | Require zero bilateral pass-gate/switch/passive ambiguity before labeling `"out signal"`; default uncertain ports to `"inout signal"`. Caught by negative-control tests in `tests/test_spice_level0_triage.py`. |
| **Symlink escape or infinite recursion in `.include`** | Low | Canonicalize every resolved path with `Path.resolve()` and check `sandbox_root in cand.parents` plus an active-file stack. Caught by symlink-escape and `A -> B -> A` cycle tests in `tests/test_spice_level0_triage.py`. |
| **Dict insertion-order / Merkle hash drift from array folding** | Low | Preserve exact scalar declaration order on expansion and verify `check_svs` + `_module_canonical_payload` equality on `CDAC_ARRAY_8B` and `SAR_LOGIC_8B`. Caught by `tests/test_vector_dual_view.py`. |
| **Broken backward compatibility with released `cktir-flow`** | Low | Keep `API_VERSION = 2`, default `tier1_distant_stubs=None`, and keep scalar-keyed `validate_geometry_plan` / `audit_svg_connectivity` paths 100% intact. Caught by `plugin-matrix-cktir-flow` CI job. |

- **Rollback order:** Revert cleanly in reverse slice order (`S4 -> S3 -> S2 -> S1`) or revert the single milestone merge commit; zero migration cost for existing `cktir/v0.1` and `cktir/v0.2` files.
- **Stop conditions:** Halt and return to the Plan Gate if (a) projected `Ring-1` exceeds `9,240` LOC, any module exceeds `600` LOC, or `cli/_ir.py` exceeds `250` LOC, (b) `CDAC_ARRAY_8B` or `SAR_LOGIC_8B` folded equivalence alters Merkle hash, SPICE output, or `1-WL SVS`, or (c) any existing benchmark or `cktir-flow` bridge test regresses.
