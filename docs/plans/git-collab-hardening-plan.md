# CktIR Git Collaborative Hardening & Merkle Execution Plan

- **Status:** Proposed Plan PR (Wave 0)
- **Baseline Commit:** `7dceb78` (`2026-12-29 UTC`, post-`#178` Exp E merge)
- **Triggering Evidence:** [`docs/reports/exp_e_git_collab_benchmark.md`](../reports/exp_e_git_collab_benchmark.md) & [`docs/reports/exp_e_git_collab.json`](../reports/exp_e_git_collab.json)
- **Standard:** Follows [`docs/improvement-plan-template.md`](../improvement-plan-template.md) and [`docs/reports/BENCHMARK_STANDARD.md`](../reports/BENCHMARK_STANDARD.md)

---

## 1. Code-Grounded Baseline (`main@7dceb78`)

| Metric | Measured Baseline (`7dceb78`) | Source |
|---|---|---|
| Core package footprint (`src/cktir/**/*.py`) | `48` files / `13,185` LOC | `find src/cktir -name "*.py"` |
| Core third-party dependencies (`pyproject.toml`) | `0` (pure Python stdlib) | `tests/test_packaging_and_docs_hygiene.py` |
| Test suite footprint (`tests/**/*.py`) | `67` test files | `find tests -name "*.py"` |
| Exp E1 `same_module_adjacent` CktIR conflict rate | **`100.0%`** (`12/12` conflicts) | `docs/reports/exp_e_git_collab.json` |
| Exp E1 `same_module_disjoint` CktIR conflict rate | `0.0%` (`12/12` clean, `1-WL SVS`) | `docs/reports/exp_e_git_collab.json` |
| Exp E2 `cktir diff` hidden-bug recall / control FPR | `100.0%` / `0.0%` (`9.901 ms` median) | `docs/reports/exp_e_git_collab.json` |
| Exp E3 Merkle cache reuse (`918` mod-evals, 4 SerDes hierarchies) | `91.2%` overall / `100.0%` cosmetic / `82.3%` electrical | `docs/reports/exp_e_git_collab.json` |
| Large symmetric subtree SVS (`pll_clock_frontend_r6_saff`, `1,556` flat devs) | Times out (`> 10 s`) in flat `_ir_search` | Measured during Exp E1 debugging |
| Reusable GitHub PR review workflow | Already exists (`.github/workflows/cktir-pr-review.yml`) | Do not duplicate |
| `.pre-commit-hooks.yaml` / `.gitattributes` merge driver | Missing (`0` files) | Repo root check |

---

## 2. Code-Grounded Gap Table (`file:symbol`)

| # | Gap Exposed by Exp E | Exact Code Evidence (`file:symbol`) | Impact |
|---|---|---|---|
| **G1** | Plain line-based `git merge` hits `100.0%` conflict (`12/12`) when two engineers edit adjacent single-line device keys (`d_0` vs `d_1`) in canonical `.ckt.json`. | `src/cktir/fmt.py:format_ckt_dict` emits compact sorted single-line entries; no semantic Git merge driver exists in `src/cktir/`. | Forces manual conflict resolution on semantically disjoint parallel sizing edits inside the same cell. |
| **G2** | Full flattening in `check_svs` expands high-symmetry chip subtrees (`pll_clock_frontend_r6_saff` -> `1,556` flat devices), causing `_ir_search` to stall (`> 10 s`) even when child subtrees are bit-identical. | `src/cktir/svs.py:flatten_design`, `src/cktir/svs.py:_ir_search`, `src/cktir/svs.py:check_svs`, `src/cktir/index.py:diff_designs` | Blocks fast `cktir diff` / `cktir svs` on 100+ module chip hierarchies (`serdes_pll_top_r6`). |
| **G3** | Exp E3 proves `91.2%` module-level Merkle reuse (`100.0%` on cosmetic commits), but `merkle_hash` is not wired into a content-addressed cache for `cktir sim` or `cktir materialize`. | `src/cktir/index.py:build_modules_index`, `src/cktir/cli/_sim.py:_cmd_sim`, `src/cktir/cli/_eda.py:_cmd_materialize` | Leaves `~90%` theoretical incremental reuse unrealized in local & CI wall-clock time. |
| **G4** | While `.github/workflows/cktir-pr-review.yml` already provides reusable PR subspace diff CI, there is no `.pre-commit-hooks.yaml` or one-command `.gitattributes` / `merge-driver` setup for local developer workflows. | Missing `.pre-commit-hooks.yaml`, missing `.gitattributes` installer in `src/cktir/cli/_ir.py:register` | High onboarding friction for teams adopting Git-native CktIR workflows. |

---

## 3. Parallel-First Wave DAG & Execution Matrix

```text
Wave 0 (This Plan PR: docs/git-collab-hardening-plan)
   ├──▶ Wave 1 / PR-A: feat/git-merge-driver           (src/cktir/merge_driver.py)
   ├──▶ Wave 1 / PR-B: perf/hierarchical-merkle-svs    (src/cktir/svs.py)
   └──▶ Wave 1 / PR-C: feat/merkle-build-cache         (src/cktir/cache.py)
             │
             ▼
Wave 2 / PR-D: feat/git-collab-cli-and-hooks (Join PR: CLI wiring, .pre-commit-hooks.yaml, Exp E re-benchmark)
```

| Wave | PR / Branch | Addresses | Depends On | Parallelizable? | Core `+LOC` Quota | Risk | CI Runtime Impact |
|---|---|---|---|---|---|---|---|
| **0** | `docs/git-collab-hardening-plan` | Plan & contracts | `main@7dceb78` | N/A (entry) | `0` (`docs/` only) | Low | `0s` (`docs-and-changes`) |
| **1** | **PR-A** `feat/git-merge-driver` | **G1** | Wave 0 | **Yes (with B, C)** | `<= 220` | Low | `< 2s` |
| **1** | **PR-B** `perf/hierarchical-merkle-svs` | **G2** | Wave 0 | **Yes (with A, C)** | `<= 160` | Medium | `< 3s` |
| **1** | **PR-C** `feat/merkle-build-cache` | **G3** | Wave 0 | **Yes (with A, B)** | `<= 180` | Low | `< 2s` |
| **2** | **PR-D** `feat/git-collab-cli-and-hooks` | **G1+G3+G4** | PR-A, PR-B, PR-C | Sequential join | `<= 140` | Low | `+5s` (Exp E arm 4) |

**Total Core `+LOC` Budget:** `<= 700` LOC (`src/cktir/` stays `< 14,000` LOC, zero external dependencies).

---

## 4. Disjoint Write-Set Matrix (Zero Merge Collisions in Wave 1)

| PR | Allowed Write-Set | Forbidden Files (Reserved for Other PRs / Wave 2) |
|---|---|---|
| **PR-A** | `src/cktir/merge_driver.py` (new), `tests/test_merge_driver.py` (new) | `src/cktir/svs.py`, `src/cktir/cache.py`, `src/cktir/cli/*`, `benchmarks/*`, `docs/*` |
| **PR-B** | `src/cktir/svs.py`, `tests/test_hierarchical_svs.py` (new) | `src/cktir/merge_driver.py`, `src/cktir/cache.py`, `src/cktir/cli/*`, `benchmarks/*` |
| **PR-C** | `src/cktir/cache.py` (new), `tests/test_merkle_cache.py` (new) | `src/cktir/merge_driver.py`, `src/cktir/svs.py`, `src/cktir/cli/*`, `benchmarks/*` |
| **PR-D** | `src/cktir/cli/_ir.py`, `src/cktir/cli/_sim.py`, `src/cktir/cli/_eda.py`, `.pre-commit-hooks.yaml` (new), `benchmarks/spice_vs_cktir/exp_e_git_collab.py`, `docs/reports/exp_e_git_collab.json`, `docs/reports/exp_e_git_collab_benchmark.md`, `tests/test_spice_vs_cktir_exp_e.py` | Do not modify `src/cktir/svs.py` algorithm internals or `.github/workflows/cktir-pr-review.yml` |

---

## 5. Explicit Interface, Schema & CLI Contracts

### PR-A (`src/cktir/merge_driver.py`)
```python
@dataclass(frozen=True)
class MergeConflict:
    path: str          # e.g. "devices.M1" or "params.wf"
    base: Any
    ours: Any
    theirs: Any

@dataclass(frozen=True)
class MergeResult:
    ok: bool           # True iff 0 conflicts AND merged JSON parses cleanly
    merged_doc: dict[str, Any]
    conflicts: tuple[MergeConflict, ...]
    erc_error_count: int
    erc_codes: tuple[str, ...]

def merge_ckt_dicts(
    base: Mapping[str, Any],
    ours: Mapping[str, Any],
    theirs: Mapping[str, Any],
    *,
    run_erc: bool = True,
) -> MergeResult: ...

def run_git_merge_driver(
    base_path: Path,
    ours_path: Path,
    theirs_path: Path,
    *,
    check_erc: bool = True,
) -> int:
    """Git custom merge driver (%O %A %B). Writes formatted merged JSON into ours_path.
    Returns 0 on clean semantic merge, 1 on true key-level conflict (writes conflict markers
    or leaves conflict summary cleanly for manual resolution).
    """
```

### PR-B (`src/cktir/svs.py`)
```python
def flatten_design(
    design: Design,
    *,
    opaque_modules: frozenset[str] = frozenset(),
) -> tuple[list[FlatDevice], set[str]]:
    """Expand hierarchy while treating modules in `opaque_modules` as typed leaf devices
    keyed by (module_name, merkle_hash) instead of flattening their internal transistors.
    """

def check_svs(
    design_a: Design,
    design_b: Design,
    *,
    allow_port_rename: bool = False,
    hierarchical_prune: bool = True,
) -> SvsResult:
    """When hierarchical_prune=True, compute bottom-up module Merkle hashes for both designs
    and pass any module whose name and merkle_hash match identically in both designs into
    `opaque_modules`, falling back to full flattening when hashes differ.
    """
```
- **Invariant:** `check_svs(a, b, hierarchical_prune=True).equivalent == check_svs(a, b, hierarchical_prune=False).equivalent` on every existing corpus circuit (100% soundness & completeness preservation).

### PR-C (`src/cktir/cache.py`)
```python
@dataclass(frozen=True)
class CacheLookup:
    hit: bool
    key: str
    artifact_path: Path | None

class MerkleCache:
    """Pure-stdlib content-addressed cache rooted at `.cktir_cache/` (or $CKTIR_CACHE_DIR)."""
    def __init__(self, cache_dir: Path | None = None) -> None: ...
    def make_key(self, namespace: str, merkle_hash: str, extra: Mapping[str, Any] | None = None) -> str: ...
    def get_json(self, key: str) -> dict[str, Any] | None: ...
    def put_json(self, key: str, payload: Mapping[str, Any]) -> Path: ...
    def get_files(self, key: str, out_dir: Path) -> bool: ...
    def put_files(self, key: str, files: Sequence[Path]) -> Path: ...
    def stats(self) -> dict[str, int]: ...
```

### PR-D (CLI & Git Ecosystem Glue)
- `cktir merge-driver <base> <ours> <theirs> [--no-erc]` — Git custom merge driver entry point.
- `cktir git-setup [--write-gitattributes]` — Configures local `git config merge.cktir.driver "cktir merge-driver %O %A %B"` and optionally appends `*.ckt.json merge=cktir` to `.gitattributes`.
- `cktir sim <file> --cache` / `cktir materialize <file> -b <backend> --cache` — Opt-in Merkle cache hit/miss reporting (default off for zero surprise to existing callers).
- `.pre-commit-hooks.yaml` — Exposes 3 standard hooks: `cktir-fmt` (`cktir fmt --check`), `cktir-validate` (`cktir validate`), and `cktir-erc` (`cktir validate --strict`).

---

## 6. Non-Goals & Compatibility Guardrails

- **Zero New Core Dependencies:** `pyproject.toml` `dependencies` MUST remain `[]` (enforced by `tests/test_packaging_and_docs_hygiene.py`).
- **No Schema Breaking Changes:** `.ckt.json` v0.1 / v0.2 syntax remains 100% unchanged; no new required JSON fields.
- **No Duplicate PR Review Workflow:** Keep `.github/workflows/cktir-pr-review.yml` as the single reusable PR subspace diff workflow; do not create a competing workflow.
- **Opt-In Cache Only:** `cktir sim` and `cktir materialize` MUST preserve exact current behavior when `--cache` is omitted.
- **Docs Hygiene:** Root `docs/*.md` count MUST remain `<= 6` (plan lives in `docs/plans/`, reports live in `docs/reports/`).

---

## 7. Risks & Mitigations

| PR | Primary Risk | Mitigation |
|---|---|---|
| **PR-A** | Silent electrical corruption when two branches make individually valid but mutually conflicting edits (e.g., Branch A deletes net `n1`, Branch B connects a new device to `n1`). | Run `lint_design()` (ERC) automatically on the merged IR inside `merge_ckt_dicts`; fail/warn cleanly if new ERC errors appear post-merge. |
| **PR-B** | Unsound pruning if two subtrees share a module name with identical `merkle_hash` but different port-binding polarity at the parent instance. | Only mark a child module opaque when BOTH `merkle_hash` AND `ports` signature match identically; retain parent instance pin bindings intact in the pruned leaf device so parent-level pin swaps are still caught with 100% fidelity. |
| **PR-C** | Stale cache hits when simulator version, backend version, or PDK library path changes. | Include `cktir.__version__`, `namespace` (`sim:<backend>` / `materialize:<backend>`), and sorted `extra` options (simulator/corner/backend version) in `make_key()`. |
| **PR-D** | Exp E runtime regression in CI when adding the 4th `cktir_merge_driver` arm. | Keep unit tests scoped to `core` split (`< 15 s`); full corpus runs only via CLI `--exp e`. |

---

## 8. Quantitative DoD & Per-Track Handoff Packets

### Before-vs-Target Acceptance Dashboard

| KPI | Baseline (`7dceb78`) | Target After Wave 2 | Verification Command |
|---|---|---|---|
| Exp E1 `same_module_adjacent` CktIR conflict rate | `100.0%` (`12/12`) | **`0.0%` (`0/12`)** with `cktir merge-driver` (`0` silent corruptions) | `PYTHONPATH=src:. python3 -m benchmarks.spice_vs_cktir.run_all --exp e` |
| `check_svs` on `serdes_pll_top_r6/pll_clock_frontend_r6_saff` (`1,556` flat devs) | Timeout (`> 10 s`) | **`< 50 ms`** (with `100%` equivalence parity on all existing SVS tests) | `pytest -q tests/test_hierarchical_svs.py` |
| Merkle cache hit latency on unchanged / cosmetic commit | N/A (re-runs full emit/sim) | **`100.0%` hit rate** on cosmetic commits, `< 5 ms` lookup | `pytest -q tests/test_merkle_cache.py` |
| Pre-commit & Git setup ergonomics | Manual CLI only | `.pre-commit-hooks.yaml` + `cktir git-setup` tested end-to-end | `pytest -q tests/test_spice_vs_cktir_exp_e.py` |
| Global lint & docs hygiene | `ruff` clean, `5/5` hygiene | `ruff` clean, `5/5` hygiene, core `dependencies == []` | `ruff check src/ tests/ benchmarks/ && pytest -q tests/test_packaging_and_docs_hygiene.py` |

### Independent Per-Track Handoff Packets (Wave 1 Parallel Execution)

1. **Track A (`feat/git-merge-driver`):**
   - Implement `src/cktir/merge_driver.py` (`MergeConflict`, `MergeResult`, `merge_ckt_dicts`, `run_git_merge_driver`).
   - Test with real temporary `git` repos configured with `git config merge.cktir.driver` covering: (a) adjacent-line device edits (`0%` conflict), (b) true same-device same-param conflict (exit `1`), (c) post-merge ERC catch on dangling net.
   - Gate: `ruff check src/cktir/merge_driver.py tests/test_merge_driver.py && pytest -q tests/test_merge_driver.py`.

2. **Track B (`perf/hierarchical-merkle-svs`):**
   - Update `src/cktir/svs.py` (`flatten_design(..., opaque_modules=...)` and `check_svs(..., hierarchical_prune=True)`).
   - Add `tests/test_hierarchical_svs.py` verifying: (a) `pll_clock_frontend_r6_saff` completes in `< 100 ms` (both identical and 1-device-mutated cases), (b) parent-level pin swap on an identical child module is still caught (`equivalent == False`), (c) 100% parity with `hierarchical_prune=False` on all 22 built-in circuits.
   - Gate: `ruff check src/cktir/svs.py tests/test_hierarchical_svs.py && pytest -q tests/test_hierarchical_svs.py`.

3. **Track C (`feat/merkle-build-cache`):**
   - Implement `src/cktir/cache.py` (`CacheLookup`, `MerkleCache`) using only Python stdlib (`hashlib`, `json`, `shutil`, `pathlib`).
   - Add `tests/test_merkle_cache.py` verifying deterministic keys, cosmetic-edit cache hit invariance via `build_modules_index`, electrical-edit cache miss, and version/option invalidation.
   - Gate: `ruff check src/cktir/cache.py tests/test_merkle_cache.py && pytest -q tests/test_merkle_cache.py`.

4. **Track D (`feat/git-collab-cli-and-hooks`, Wave 2 after A+B+C merge):**
   - Wire `cktir merge-driver`, `cktir git-setup`, `--cache` flags, and `.pre-commit-hooks.yaml`.
   - Extend `benchmarks/spice_vs_cktir/exp_e_git_collab.py` with `cktir_merge_driver` arm, regenerate `docs/reports/exp_e_git_collab.json` and `docs/reports/exp_e_git_collab_benchmark.md` per `BENCHMARK_STANDARD.md`.
   - Gate: `ruff check src/ tests/ benchmarks/ && pytest -q tests/test_spice_vs_cktir_exp_e.py tests/test_packaging_and_docs_hygiene.py`.
