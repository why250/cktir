# Interoperability evidence plan (5.1.0 → proposed 5.2.0)

Draft for review. A designer checking an exported amplifier should be able to tell whether its bias point survived the round trip, even when every project file exists. This plan covers DC operating points only. It makes no AC, noise, transient or signoff claim.

## 1. Code-audited gaps

Baseline [main at a52cf53](https://github.com/why250/cktir/commit/a52cf53970551f797879a5eb07d3289304476acb), [comparison and reporting code](../../src/cktir/interop_matrix.py).

* `src/cktir/interop_matrix.py:_eval_l2_spice_parity` compares the intersection of node keys. A missing bias node disappears from the comparison. The rejection predicate also evaluates false for NaN.
* `src/cktir/interop_matrix.py:evaluate_interop_pair` permits L3 with L2 unset. The project checks inspect artifacts. A consumer reading only the tier cannot infer that a simulator ran. Preserve this legacy classification and expose the electrical result independently.

The table below uses successful stub simulation results with reference `{"out": 1.0, "bias": 0.5}` in volts. The comparison body was exercised in isolation with the simulator availability guard and import bypassed. No EDA run was performed.

## 2. Execution matrix

| PR | Depends on | Risk | Proposed core growth |
|---|---|---|---|
| E1 · DC comparison | 5.1.0 | Node naming differences | ≤60 nonblank lines |
| E2 · Public report and CLI | E1 | Strict dictionary consumers | ≤80 nonblank lines |

## 3. Sequenced PR specifications

### E1 · Require complete, finite reference coverage

Add internal `_compare_dc(reference: Mapping[str, float], candidate: Mapping[str, float]) -> tuple[bool, str]` in the matrix module. Reject empty maps, missing reference keys, nonfinite compared values and excessive error, in that order. Return reason codes `empty_dc`, `missing_node`, `nonfinite`, `mismatch` or `match`. Allow extra candidate nodes. Preserve the strict threshold `abs(a-b) / max(abs(a), 1e-6) < 0.01` with reference a. Check finiteness before arithmetic.

Use exact keys initially. If an exporter renames a node, fail with missing_node and require a tested explicit mapping before relaxing this rule. Never silently fall back to intersection. Keep simulator invocation and existing bool/None semantics. No changes to SVS, netlist generation or solver settings.

```bash
ruff check src tests
PYTHONPATH=src python -m pytest -q tests/test_interop_dc.py
PYTHONPATH=src python -m cktir plugin-check --help
```

Require zero lint errors, all dashboard cases passing, plus empty maps, extra candidate node, ±infinity, NaN on either side, zero reference and exactly 1% error (use 100 → 101). Require CLI exit 0.

### E2 · Expose why L2 passed, failed or was skipped

Append `l2_reason: str = "unknown"` to `FidelityReport`. Keep `to_dict()` keys unchanged by default. Add keyword-only `to_dict(*, include_evidence: bool = False) -> dict[str, Any]` to opt into the extra string field. Explicitly filter the new field from default serialization because the current implementation uses asdict. Document that direct dataclasses.asdict callers see the additional field.

In `evaluate_interop_pair`, assign the first applicable skip reason in order
`not_requested`, `topology_failed`, `no_reimport`, `not_testbench`, `ngspice_unavailable` (L2 None). Use `simulation_failed` for unsuccessful runs (False), otherwise propagate E1's code. Only match yields True. Reserve unknown for legacy construction. Keep tier selection unchanged. In `format_matrix_markdown`, label the L2 column DC and show the reason alongside the verdict. Explain that L3 checks project artifacts and can coexist with skipped DC. Keep CLI flags unchanged. No flow release dependency.

```bash
ruff check src tests
PYTHONPATH=src python -m pytest -q tests/test_interop_dc.py tests/test_interop_evidence.py
PYTHONPATH=src python -m pytest -q
PYTHONPATH=src python -m cktir plugin-check --help
```

Require zero failures, zero default key changes, all five skip paths tested without launching ngspice, one failed simulation stub and one Markdown snapshot with L3 and skipped DC. CLI help must include --matrix. For integration, run one open SPICE testbench round trip with ngspice installed and record both node sets and the verdict in the implementation PR. A skipped run cannot satisfy this check.

## 4. Quantitative acceptance dashboard

| Candidate change | Observed L2 | Required L2 | Reason |
|---|---|---|---|
| Remove bias | True | False | missing_node |
| Set out to NaN | True | False | nonfinite |
| Set out to 1.02 V | False | False | mismatch |

Add an unchanged positive control (True, match). Require 0 false passes across the three negative fixtures.

## 5. Roadmap handoff and budget

E1 supplies the comparator for E2. E2 documents the opt-in field for downstream automation before release. Keep v0.1 syntax, zero third-party core dependencies, zero schematic hard-gate violations and the existing CI time cap. Measure core size before and after each PR against the repository budget (11,500 total, 600 nonblank lines per module per plan template). Resolve any overrun before merge. Archive after updating the public matrix documentation and changelog.
