# CktIR v0.1 Grammar Specification (Draft)

`cktir/v0.1` is a compact, coordinate-free, EDA-neutral Intermediate Representation for analog, RF, and mixed-signal circuits.

A machine-readable JSON Schema is available at [`schemas/cktir-v0.1.schema.json`](../schemas/cktir-v0.1.schema.json).

---

## 1. Design Principles

1. **Circuit Essence Only**: Source files describe connectivity, parameters, constraints, and optional topology hints. Visual `(x, y)` coordinates, simulator wave/DC outputs, and EDA-specific GUI states never pollute `.ckt.json`.
2. **One Unified Device Line Syntax**: Every device—passive, MOSFET, BJT, diode, controlled source, or stimulus—follows the exact same parentheses-delimited rule. No placeholder tokens (`-`) and no positional special cases.
3. **Zero-Copy Cross-File Imports**: Submodules are referenced via `imports` without duplicating port stubs.

---

## 2. File Envelope

### Module File (`kind: "module"`)

```json
{
  "$schema": "cktir/v0.1",
  "module": "DIFF_STAGE",
  "kind": "module",
  "desc": "Optional human-readable description",
  "params": {
    "W_IN": "20u",
    "L_IN": "180n"
  },
  "imports": {},
  "ports": {},
  "devices": {},
  "instances": {},
  "constraints": {},
  "hints": {}
}
```

### Testbench File (`kind: "testbench"`)

A testbench uses the exact same structure with `"kind": "testbench"`, `"imports"` pointing to the DUT module(s), and an optional `"sim"` block describing:

- `includes`: list of `.include` file paths
- `libs`: list of library paths or `{ "path": "...", "corner": "tt" }` objects
- `models`: list of `.model` definitions
- `options`: key-value map emitted as `.options k=v ...`
- `analyses`: list of analysis objects (`op`, `dc`, `ac`, `tran`)

---

## 3. Core Statements

### 3.1 Ports (`ports`)

```text
"<PORT_NAME>": "<direction> [category] [k=v ...]"
```

- `direction`: `in` | `out` | `inout`
- `category` (optional): `signal` | `bias` | `power` | `clock` | `digital`
- Examples:
  - `"INP": "in signal"`
  - `"VDD": "inout power v=1.8"`

### 3.2 Devices (`devices`)

```text
"<REF>": "<kind>[.<variant>] (<pins...>) [value] [k=v ...]"
```

1. **`<kind>[.<variant>]`**: Base device class and optional technology/model variant (e.g. `res`, `res.poly`, `cap.mim`, `ind`, `nmos.svt`, `pmos.svt`, `npn`, `pnp`, `diode`, `vsrc.dc`, `vsrc.ac`, `vsrc.pulse`, `vsrc.sin`, `vsrc.pwl`, `isrc.pulse`, `vccs`, `vcvs`).
2. **`(<pins...>)`**: Parentheses explicitly bound terminal connections:
   - Positional nets first, following the kind's canonical pin order:
     - `res` / `cap` / `ind`: `(N1 N2)`
     - `nmos` / `pmos`: `(D G S)`
     - `npn` / `pnp`: `(C B E)`
     - `diode`: `(A K)`
     - `vsrc` / `isrc`: `(P N)`
     - `vcvs` / `vccs` / `ccvs` / `cccs`: `(P N CP CN)`
   - Optional named body/substrate/guard pins inside the same parentheses: `B=<net>`, `SUB=<net>`, `DNW=<net>`, `ISO=<net>`.
3. **`[value]`** *(optional)*: First bare token after `)` (without `=`) is the scalar electrical value (`10k`, `500f`, `1.8`). May be omitted when sizing by geometry (`w=... l=...`) or specified by model (`md=...`).
4. **`[k=v ...]`** *(optional)*:
   - Core geometry/multiplicity: `w=<len>`, `l=<len>`, `nf=<int>`, `m=<int>` (defaults `nf=1`, `m=1` omitted)
   - Model/role: `md=<model>`, `role=<topology_role>`
   - Source/waveform keys: `dc=`, `ac=`, `v0=`, `v1=`, `td=`, `tr=`, `tf=`, `pw=`, `per=`, `vo=`, `va=`, `freq=`, `theta=`, `points="..."`
   - Backend/domain extension keys: `ext.<key>=<val>`

**Examples:**
```json
{
  "M1": "nmos.svt (OUTN INP TAIL B=VSS) w={2 * W_IN} l={L_IN} nf=2 role=input_p",
  "R1": "res.poly (IN N1 B=VSS) 10k w=2u l=61.84u",
  "Q1": "npn (NC NB NE) md=npn_std m=4",
  "V1": "vsrc.dc (VDD 0) 1.8",
  "V2": "vsrc.sin (IN 0) vo=0.9 va=0.1 freq=1meg"
}
```

### 3.3 Submodule Instances (`instances`)

```text
"<INST>": "<MODULE_NAME> (<PORT>=<NET> ...) [$PARAM=VAL ...]"
```

- Every connection uses explicit `<PORT>=<NET>` binding.
- Parameter overrides use `$<PARAM>=<EXPR>` and are evaluated in the parent's parameter scope.

### 3.4 Cross-File Imports (`imports`)

```json
"imports": {
  "DIFF_STAGE": "./diff_stage.ckt.json"
}
```

Paths are resolved relative to the importing file (or configured library roots). Cyclic imports are rejected during parsing.

---

## 4. Parameter Expressions (`{EXPR}`) & Static ERC

- Module defaults live in `"params": { "W_IN": "20u" }`.
- Device and instance arguments reference parameters via `{PARAM}` or whitespace-containing arithmetic expressions like `{2 * W_IN}`.
- Scope is strictly lexical: child modules only see defaults in their own `params` plus explicit `$PARAM=VAL` bindings passed by their parent instance.
- Static Electrical Rules Check (`cktir.erc`) validates:
  - **Errors**: `UNDEFINED_PARAM`, `UNKNOWN_INSTANCE_PARAM`, `MATCH_UNKNOWN_DEVICE`, `UNBALANCED_BRACES`
  - **Warnings**: `DANGLING_NET`, `UNUSED_PORT`, `MATCH_KIND_MISMATCH`, `IMPLICIT_BULK_RAIL`
