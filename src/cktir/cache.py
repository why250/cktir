"""Pure-stdlib content-addressed Merkle build cache for CktIR artifacts."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CacheLookup:
    hit: bool
    key: str
    artifact_path: Path | None


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class MerkleCache:
    """Pure-stdlib content-addressed cache rooted at `.cktir_cache/` (or $CKTIR_CACHE_DIR)."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else Path(os.environ.get("CKTIR_CACHE_DIR", ".cktir_cache"))
        self._hits, self._misses = 0, 0

    def make_key(self, namespace: str, merkle_hash: str, extra: Mapping[str, Any] | None = None) -> str:
        from . import __version__

        payload = {"cktir_version": __version__, "namespace": str(namespace), "merkle_hash": str(merkle_hash), "extra": dict(sorted((str(k), v) for k, v in (extra or {}).items()))}
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()[:32]
        ns = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in namespace.strip()) or "default"
        return f"{ns}_{digest}"

    def lookup(self, key: str, *, kind: str = "json") -> CacheLookup:
        target = (self.cache_dir / "json" / f"{key}.json") if kind == "json" else (self.cache_dir / "files" / key)
        exists = target.is_file() if kind == "json" else (target / "manifest.json").is_file()
        return CacheLookup(hit=exists, key=key, artifact_path=target if exists else None)

    def get_json(self, key: str) -> dict[str, Any] | None:
        path = self.cache_dir / "json" / f"{key}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        except (OSError, json.JSONDecodeError):
            data = None
        if isinstance(data, dict):
            self._hits += 1
            return data
        self._misses += 1
        return None

    def put_json(self, key: str, payload: Mapping[str, Any]) -> Path:
        dest = self.cache_dir / "json" / f"{key}.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=dest.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(dict(payload), sort_keys=True, indent=2, ensure_ascii=False) + "\n")
            os.replace(tmp_name, dest)
        except Exception:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        return dest

    def get_files(self, key: str, out_dir: Path) -> bool:
        entry_dir, manifest_path = self.cache_dir / "files" / key, self.cache_dir / "files" / key / "manifest.json"
        try:
            entries = json.loads(manifest_path.read_text(encoding="utf-8")).get("files", []) if manifest_path.is_file() else None
            if not isinstance(entries, list) or any(not (entry_dir / it["name"]).is_file() or _sha256_file(entry_dir / it["name"]) != it["sha256"] for it in entries):
                self._misses += 1
                return False
            Path(out_dir).mkdir(parents=True, exist_ok=True)
            for it in entries:
                shutil.copy2(entry_dir / it["name"], Path(out_dir) / it["name"])
        except (OSError, KeyError, TypeError, json.JSONDecodeError):
            self._misses += 1
            return False
        self._hits += 1
        return True

    def put_files(self, key: str, files: Sequence[Path]) -> Path:
        dest = self.cache_dir / "files" / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".stage_", dir=dest.parent))
        try:
            entries = [{"name": Path(fp).name, "sha256": _sha256_file(Path(shutil.copy2(fp, stage / Path(fp).name)))} for fp in files]
            (stage / "manifest.json").write_text(json.dumps({"key": key, "files": entries}, sort_keys=True, indent=2) + "\n", encoding="utf-8")
            shutil.rmtree(dest, ignore_errors=True)
            stage.rename(dest)
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        return dest

    def stats(self) -> dict[str, int]:
        jdir, fdir = self.cache_dir / "json", self.cache_dir / "files"
        return {
            "hits": self._hits, "misses": self._misses,
            "json_entries": sum(1 for _ in jdir.glob("*.json")) if jdir.is_dir() else 0,
            "file_entries": sum(1 for p in fdir.iterdir() if p.is_dir() and (p / "manifest.json").is_file()) if fdir.is_dir() else 0,
        }
