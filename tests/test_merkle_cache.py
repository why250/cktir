"""Tests for pure-stdlib Merkle build cache (src/cktir/cache.py)."""
from __future__ import annotations

import copy
import time
from pathlib import Path

import pytest

import cktir
from cktir.cache import CacheLookup, MerkleCache
from cktir.index import build_modules_index
from cktir.parser import parse_design_dict

_BASE_DOC = {
    "$schema": "cktir/v0.2",
    "module": "inv_cell",
    "kind": "module",
    "desc": "CMOS inverter baseline",
    "ports": {"IN": "in signal", "OUT": "out signal", "VDD": "inout power", "VSS": "inout power"},
    "devices": {
        "MP1": "pmos.svt (OUT IN VDD B=VDD) w=4u l=180n",
        "MN1": "nmos.svt (OUT IN VSS B=VSS) w=2u l=180n",
    },
}


def _root_merkle(doc: dict) -> str:
    design = parse_design_dict(doc, resolve_imports=False)
    assert design.ok, design.diagnostics
    entries = build_modules_index(design.modules)
    by_name = {e.name: e.merkle_hash for e in entries}
    return by_name[design.root.name]


def test_deterministic_key_and_option_version_invalidation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = MerkleCache(tmp_path / "cache")
    h = _root_merkle(_BASE_DOC)

    k1 = cache.make_key("sim:ngspice", h, {"corner": "tt", "temp": 27})
    k2 = cache.make_key("sim:ngspice", h, {"temp": 27, "corner": "tt"})
    assert k1 == k2

    # Different option or namespace invalidates key
    assert cache.make_key("sim:ngspice", h, {"corner": "ff", "temp": 27}) != k1
    assert cache.make_key("materialize:sky130", h, {"corner": "tt", "temp": 27}) != k1

    # Different cktir.__version__ invalidates key
    monkeypatch.setattr(cktir, "__version__", "99.0.0-test")
    assert cache.make_key("sim:ngspice", h, {"corner": "tt", "temp": 27}) != k1


def test_cosmetic_edit_hits_cache_and_electrical_edit_misses(tmp_path: Path) -> None:
    cache = MerkleCache(tmp_path / "cache")

    base_hash = _root_merkle(_BASE_DOC)
    key_base = cache.make_key("sim:ngspice", base_hash, {"corner": "tt"})
    assert cache.get_json(key_base) is None
    cache.put_json(key_base, {"gain_db": 24.5, "passed": True})

    # Cosmetic-only change (desc + hints + semantics) preserves Merkle hash -> 100% cache hit
    cosmetic = copy.deepcopy(_BASE_DOC)
    cosmetic["desc"] = "Updated documentation comment only"
    cosmetic["hints"] = {"note": "cosmetic refactor"}
    cosmetic_hash = _root_merkle(cosmetic)
    assert cosmetic_hash == base_hash

    key_cosmetic = cache.make_key("sim:ngspice", cosmetic_hash, {"corner": "tt"})
    t0 = time.perf_counter()
    hit = cache.get_json(key_cosmetic)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert hit == {"gain_db": 24.5, "passed": True}
    assert elapsed_ms < 50.0  # well under 5 ms typical

    # Electrical edit changes Merkle hash -> cache miss
    electrical = copy.deepcopy(_BASE_DOC)
    electrical["devices"]["MN1"] = "nmos.svt (OUT IN VSS B=VSS) w=3u l=180n"
    elec_hash = _root_merkle(electrical)
    assert elec_hash != base_hash
    key_elec = cache.make_key("sim:ngspice", elec_hash, {"corner": "tt"})
    assert cache.get_json(key_elec) is None

    st = cache.stats()
    assert st["hits"] == 1
    assert st["misses"] == 2
    assert st["json_entries"] == 1


def test_file_bundle_put_get_and_corruption_detection(tmp_path: Path) -> None:
    cache = MerkleCache(tmp_path / "cache")
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    f1 = src_dir / "inv.spice"
    f2 = src_dir / "inv.json"
    f1.write_text("* spice netlist\nM1 out in 0 0 nmos\n", encoding="utf-8")
    f2.write_text('{"ok": true}\n', encoding="utf-8")

    key = cache.make_key("materialize:spice", _root_merkle(_BASE_DOC))
    assert cache.lookup(key, kind="files") == CacheLookup(hit=False, key=key, artifact_path=None)

    entry_dir = cache.put_files(key, [f1, f2])
    lk = cache.lookup(key, kind="files")
    assert lk.hit is True
    assert lk.artifact_path == entry_dir

    out_dir = tmp_path / "out"
    assert cache.get_files(key, out_dir) is True
    assert (out_dir / "inv.spice").read_text(encoding="utf-8") == f1.read_text(encoding="utf-8")
    assert (out_dir / "inv.json").read_text(encoding="utf-8") == f2.read_text(encoding="utf-8")

    # Corrupting a cached file causes manifest SHA-256 verification to reject it cleanly
    (entry_dir / "inv.spice").write_text("corrupted!", encoding="utf-8")
    assert cache.get_files(key, tmp_path / "out2") is False
    assert cache.stats()["file_entries"] == 1


def test_env_var_default_cache_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_dir = tmp_path / "env_cache"
    monkeypatch.setenv("CKTIR_CACHE_DIR", str(env_dir))
    cache = MerkleCache()
    assert cache.cache_dir == env_dir
    key = cache.make_key("sim:ngspice", "abc123")
    stored = cache.put_json(key, {"ok": True})
    assert stored.is_relative_to(env_dir)
