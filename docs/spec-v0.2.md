# CktIR v0.2 Grammar & Ecosystem Specification

`cktir/v0.2` is the canonical, coordinate-free, EDA-neutral Intermediate Representation for analog, RF, and mixed-signal circuits. It supersedes `docs/spec-v0.1.md` while remaining 100% backward-compatible with `cktir/v0.1` files.

Machine-readable Draft 2020-12 JSON Schemas:
- Module / Testbench IR: [`schemas/cktir-v0.2.schema.json`](../schemas/cktir-v0.2.schema.json)
- Dual-Track Verification Snapshot: [`schemas/frozen-run-snapshot-v0.2.schema.json`](../schemas/frozen-run-snapshot-v0.2.schema.json)

## 1. Design Principles

1. **Circuit Essence Only**: `.ckt.json` files store connectivity, parameters, matching constraints, declarative `@spec` verification gates, and optional topology hints. Visual `(x, y)` coordinates, simulator waveforms, and `.dc_op.json` operating points live in separate non-invasive sidecars.
2. **Unified Device Syntax**: Every primitive device follows `<kind>[.<variant>] (<pins...>) [value] [k=v ...]` without placeholder tokens (`-`).
3. **Zero-Copy Cross-File Hierarchy**: Submodules are referenced via `imports` and instantiated with explicit `<PORT>=<NET>` bindings.
4. **Zero-Dependency Core + Pluggable Plugins**: Core CktIR requires only Python 3.11+ stdlib; EDA backends (`cktir.backends`) and batch simulator runners (`cktir.simulators`) attach via standard Python `entry_points`.

## 2. File Envelope (`cktir/v0.2`)

Canonical top-level key order enforced by `cktir fmt` and `cktir migrate`:

```json
{
  "$schema": "cktir/v0.2",
  "module": "DIFF_STAGE",
  "kind": "module",
  "desc": "Differential input stage with active current-mirror load",
  "imports": {},
  "params": {
    "W_IN": "20u",
    "L_IN": "180n"
  },
  "ports": {
    "INP": "in signal",
    "INN": "in signal",
    "OUT": "out signal",
    "VDD": "inout power v=1.8",
    "VSS": "inout power v=0"
  },
  "devices": {
    "M1": "nmos.svt (N1 INP TAIL B=VSS) w={W_IN} l={L_IN} nf=2 role=input_p"
  },
  "instances": {},
  "constraints": {
    "match": [["M1", "M2"]]
  },
  "hints": {
    "flow": [["INP", "M1", "OUT"]]
  },
  "specs": [
    { "name": "dc_gain_db", "condition": ">= 40", "unit": "dB" }
  ],
  "sim": {},
  "semantics": {
    "blocks": {
      "input_pair": ["M1", "M2"]
    },
    "signal_paths": [["INP", "M1", "OUT"]],
    "feedback_nets": ["OUT"],
    "intent_notes": [
      { "refs": ["M1", "M2"], "text": "Keep input pair matched and symmetric." }
    ]
  },
  "extensions": {}
}
```

- `kind`: `"module"` (default), `"testbench"`, or `"blackbox"` (empty external interface stub for PDK standard cells, Verilog-A models, or `.lib` macros; declaring devices or instances inside a `blackbox` emits `NONEMPTY_BLACKBOX`).
- `constraints`: binding physical & sizing invariants (`constraints.match` is the sole canonical home for device matching — Merkle-hashed, `@match`-synced by `refactor.py`, exported to ALIGN/KLayout, and projected automatically into Semantic HIR).
- `hints`: optional legacy hints (`hints.flow` remains read-compatible and folds automatically into Semantic HIR `signal_paths`; `hints.pdk_stdcell` / `hints.blackbox` mark empty external blackbox stubs).
- `specs`: optional array of declarative `@spec` verification gates (new in `v0.2`).
- `sim`: optional simulation configuration (`includes`, `libs`, `models`, `options`, `analyses`) for testbenches.
- `semantics`: optional zero-hash circuit-analysis & topology intent overlay (`cktir-semantics/v0.2`; 100% read-compatible with `cktir-semantics/v0.1` and legacy `matching`/`motifs` arrays), supporting `<start:end>` / `[start:end]` bus slices without persisted `topo_hash` or deterministic motifs. Surface syntax lowers on load into a canonical `Mapping`-based Semantic HIR (`normalize_semantics` / `synthesize_semantics`), verified at compile time on universal signal graph `G_sig` (Tier-W `warning` diagnostics enforced by `cktir validate --strict`; Tier-I `info` advisories surfaced in `cktir semantics audit`), kept synchronized under `cktir edit rename-net`, ignored by `1-WL SVS` and electrical Merkle hashes, and projected progressively via `cktir index` (`--view summary` 1-line tags and `--view semantic` focal module cards) and `cktir semantics {seed,audit,summary,strip}`. Must not contain 2D schematic coordinates or layout directives (those live in `cktir-flow`'s sidecar `plan.json`).
- `extensions`: optional namespaced lossless round-trip metadata for external EDA tools.

## 3. Core Statements & Bus Expansion

### 3.1 Ports (`ports`)
```text
"<PORT_NAME>": "<direction> [category] [k=v ...]"
```
- `direction`: `in` | `out` | `inout`
- `category` (optional): `signal` | `bias` | `power` | `clock` | `digital`
- **Bus Slices (`<start:end>`)**: Port names may declare contiguous buses (ascending or descending), e.g. `"D<0:7>": "out digital"` expands to `D0`..`D7`.

### 3.2 Devices (`devices`)
```text
"<REF>": "<kind>[.<variant>] (<pins...>) [value] [k=v ...]"
```
Canonical positional pin orders:
- `res` / `cap` / `ind`: `(N1 N2)`
- `nmos` / `pmos`: `(D G S)` (+ optional `B=<net>`, `SUB=<net>`, `DNW=<net>`)
- `npn` / `pnp`: `(C B E)` (+ optional `SUB=<net>`)
- `diode`: `(A K)`
- `vsrc` / `isrc`: `(P N)`
- `vcvs` / `vccs` / `ccvs` / `cccs`: `(P N CP CN)`

**Device Arrays (`<start:end>`)**:
```json
"C<0:7>": "cap (TOP BOT<0:7>) 100f"
```
Expands deterministically to scalar devices `C0`..`C7`. Mismatched bus widths raise static ERC error `BUS_WIDTH_MISMATCH`.

### 3.3 Submodule Instances (`instances`)
```text
"<INST>": "<MODULE_NAME> (<PORT>=<NET> ...) [$PARAM=VAL ...]"
```
- **Port-Slice Bindings (Scalar Instance):** Both `<PORT>` and `<NET>` accept `<start:end>` / `[start:end]` bus slices (e.g. `B_P<0:7>=B_P<0:7>` for 1-to-1 zip, or `EN<0:1>=VDD` for scalar broadcast). Width mismatches emit `BUS_WIDTH_MISMATCH`; duplicate expanded ports emit `DUPLICATE_INSTANCE_PIN`.
- **Instance Arrays (`X<0:N>`):** An arrayed instance of width `W` expands deterministically into scalar `Instance` AST nodes (`X0`..`X<N>`). For each `<PORT>=<NET>` binding with port width `k` and net width `m`: `m == 1` broadcasts to all `W * k` pins; `m == k` (when `k > 1`, including `W == k > 1`) binds the shared `k`-bit bus identically to every instance; `m == W * k` slices contiguous `k`-bit chunks `N[i*k : (i+1)*k]` into instance `i`. Any other `m` emits `BUS_WIDTH_MISMATCH`. Parameter overrides `$PARAM=VAL` broadcast cleanly (or slice per element when `VAL` expands to width `W`).
- Parameter expressions `{EXPR}` are lexically scoped to the module's `params` plus parent `$PARAM=VAL` overrides.

## 4. Declarative `@spec` Gates & 4-State Verdict Algebra

Each entry in `"specs"` defines a quantitative acceptance criterion:
```json
{ "name": "enob", "condition": ">= 7.5", "unit": "bits" }
```
Supported operators: `>=`, `<=`, `>`, `<`, `==` (with engineering suffixes such as `10meg`, `100u`).

Every gate evaluates to one of four strict states:
1. `pass` — run completed, metric extracted, condition satisfied.
2. `fail` — run completed, metric extracted, condition violated.
3. `incomplete` — simulation failed, timed out, or required metric was missing/non-finite (never silently treated as passing).
4. `unconstrained` — metric recorded with no active threshold condition.

## 5. Dual-Track `FrozenRunSnapshot`

Verification signoff records distinguish between two tracks (`schemas/frozen-run-snapshot-v0.2.schema.json`):
- `process_exact`: ran with foundry PDK models and matching simulator; `signoff_eligible = true` when all `@spec` gates pass.
- `functional_equiv`: ran with portable BSIM4/generic models; automatically stamped with `watermark = "NON_SIGNOFF"` and `signoff_eligible = false`.

## 6. Pluggable Simulator Abstraction (`SimRunner` Protocol)

Batch simulators plug into CktIR via the `cktir.simulators` Python `entry_points` group. Built-in runners:
- `ngspice` (`NgspiceRunner`, `.sp`, `-b -r <raw> -o <log>`)
- `xyce` (`XyceRunner`, `.cir`, `-r <raw> -l <log>`, optional `--mpi-ranks <N>` + Xyce dialect translation)

Inspect available runners:
```bash
cktir simulators --json
cktir sim examples/rc_lowpass.ckt.jsonc --mode dry-run --sim xyce
```

### External Commercial Simulator Plugin Template (`SpectreRunner` / `ADS`)

Commercial simulator bindings live in external packages outside `cktir` core:

```python
# my_cktir_spectre/runner.py
import shutil
from pathlib import Path
from cktir.raw_parser import RawFile, parse_raw_file

class SpectreRunner:
    name = "spectre"
    binary_names = ("spectre",)
    netlist_ext = ".scs"

    def detect(self) -> str | None:
        return shutil.which("spectre")

    def convergence_flags(self, *, reltol=None, abstol=None, vntol=None, gmin=None, method=None):
        opts = []
        if reltol is not None:
            opts.append(f"reltol={reltol:g}")
        if gmin is not None:
            opts.append(f"gmin={gmin:g}")
        return (f"cktir_opts options {' '.join(opts)}",) if opts else ()

    def prepare_netlist(self, netlist, *, mode="full", save_nodes=None, uic=False,
                        initial_conditions=None, temp_c=None, extra_directives=(), convergence=None) -> str:
        header = ["simulator lang=spice"]
        if temp_c is not None:
            header.append(f".temp {temp_c:g}")
        return "\n".join(header) + "\n" + netlist

    def build_command(self, binary: str, netlist_path: Path, raw_path: Path, log_path: Path, *, mpi_ranks: int = 1) -> list[str]:
        return [binary, "-format", "nutascii", "-raw", str(raw_path), "=log", str(log_path), str(netlist_path)]

    def parse_raw(self, raw_path: Path) -> RawFile:
        return parse_raw_file(raw_path)
```

Register in your plugin's `pyproject.toml`:
```toml
[project.entry-points."cktir.simulators"]
spectre = "my_cktir_spectre.runner:SpectreRunner"
```

## 7. Migration (`v0.1 -> v0.2`) & VLSIR Interoperability

- **Deterministic Upgrade**:
  ```bash
  cktir migrate examples/ --check   # CI dry-run (exits non-zero if any v0.1 files remain)
  cktir migrate examples/           # In-place upgrade with automatic 1-WL SVS verification
  ```
- **VLSIR Ecosystem Bridge (`cktir[vlsir]` -> `cktir-eda[vlsir]>=0.5.0`)**:
  - Zero-dependency canonical dict bridge: `design_to_vlsir_dict(design)` / `vlsir_dict_to_design(pkg_dict)`.
  - Protobuf binary bridge (optional `pip install "cktir[vlsir]"`): `design_to_vlsir_package()`, `vlsir_package_to_design()`, `export_vlsir_proto()`, `import_vlsir_proto()`.

- **Comma-vector tokens (`<v0,v1,...>`) & Dual-View Vector Metadata:**
  - In addition to `<start:end>` / `[start:end]` range slices, device/instance names, pins, values, and parameters accept comma-list vector tokens `<v0,v1,...>` (2+ non-empty items outside `{...}` brace expressions) for binary-weighted arrays (e.g., `<16f,32f,64f,128f,256f,512f,1024f,2048f>`) and daisy-chained buses (e.g., `D_IN=<VDD,Q7,Q6,Q5,Q4,Q3,Q2,Q1>`).
  - `Module` preserves pre-expansion `port_buses: tuple[PortBus, ...]`, `device_arrays: tuple[DeviceArray, ...]` (with `weight_mode` in `{"uniform", "binary_weighted", "heterogeneous"}`), and `instance_arrays: tuple[InstanceArray, ...]` alongside flat scalar `ports`/`devices`/`instances`, keeping Merkle hashes, emitted SPICE, and `1-WL SVS` 100% invariant.
