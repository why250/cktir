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
    """Result of probing the content-addressed Merkle cache."""

    hit: bool
    key: str
    artifact_path: Path | None


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _sanitize_namespace(namespace: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in namespace.strip())
    return cleaned or "default"


class MerkleCache:
    """Pure-stdlib content-addressed cache rooted at `.cktir_cache/` (or $CKTIR_CACHE_DIR)."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        if cache_dir is not None:
            self.cache_dir = Path(cache_dir)
        else:
            self.cache_dir = Path(os.environ.get("CKTIR_CACHE_DIR", ".cktir_cache"))
        self._hits = 0
        self._misses = 0

    def make_key(
        self,
        namespace: str,
        merkle_hash: str,
        extra: Mapping[str, Any] | None = None,
    ) -> str:
        """Compute a deterministic cache key incorporating cktir.__version__, namespace, merkle_hash, and options."""
        from . import __version__

        payload = {
            "cktir_version": __version__,
            "namespace": str(namespace),
            "merkle_hash": str(merkle_hash),
            "extra": dict(sorted((str(k), v) for k, v in (extra or {}).items())),
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
        digest = hashlib.sha256(canonical).hexdigest()[:32]
        return f"{_sanitize_namespace(namespace)}_{digest}"

    def _json_path(self, key: str) -> Path:
        return self.cache_dir / "json" / f"{key}.json"

    def _files_dir(self, key: str) -> Path:
        return self.cache_dir / "files" / key

    def lookup(self, key: str, *, kind: str = "json") -> CacheLookup:
        """Probe whether an artifact exists in the cache without reading its payload."""
        target = self._json_path(key) if kind == "json" else self._files_dir(key)
        exists = target.is_file() if kind == "json" else (target / "manifest.json").is_file()
        return CacheLookup(hit=exists, key=key, artifact_path=target if exists else None)

    def get_json(self, key: str) -> dict[str, Any] | None:
        """Retrieve a cached JSON object by key, or None on miss/corruption."""
        path = self._json_path(key)
        if not path.is_file():
            self._misses += 1
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self._misses += 1
            return None
        if not isinstance(data, dict):
            self._misses += 1
            return None
        self._hits += 1
        return data

    def put_json(self, key: str, payload: Mapping[str, Any]) -> Path:
        """Atomically store a JSON-serializable mapping under `key`."""
        dest = self._json_path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(dict(payload), sort_keys=True, indent=2, ensure_ascii=False) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=dest.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp_name, dest)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        return dest

    def get_files(self, key: str, out_dir: Path) -> bool:
        """Materialize a cached file bundle into `out_dir` if manifest and checksums verify."""
        entry_dir = self._files_dir(key)
        manifest_path = entry_dir / "manifest.json"
        if not manifest_path.is_file():
            self._misses += 1
            return False
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            entries = manifest.get("files", [])
            if not isinstance(entries, list):
                self._misses += 1
                return False
            for item in entries:
                src = entry_dir / item["name"]
                if not src.is_file() or _sha256_file(src) != item["sha256"]:
                    self._misses += 1
                    return False
            out_p = Path(out_dir)
            out_p.mkdir(parents=True, exist_ok=True)
            for item in entries:
                shutil.copy2(entry_dir / item["name"], out_p / item["name"])
        except (OSError, KeyError, TypeError, json.JSONDecodeError):
            self._misses += 1
            return False
        self._hits += 1
        return True

    def put_files(self, key: str, files: Sequence[Path]) -> Path:
        """Store a verified bundle of files with SHA-256 manifest under `key`."""
        dest = self._files_dir(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".stage_", dir=dest.parent))
        try:
            manifest_entries: list[dict[str, str]] = []
            for fp in files:
                src = Path(fp)
                if not src.is_file():
                    raise FileNotFoundError(f"Cannot cache non-existent file: {src}")
                shutil.copy2(src, stage / src.name)
                manifest_entries.append({"name": src.name, "sha256": _sha256_file(src)})
            manifest = {"key": key, "files": manifest_entries}
            (stage / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
            if dest.exists():
                shutil.rmtree(dest)
            stage.rename(dest)
        except Exception:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
            raise
        return dest

    def stats(self) -> dict[str, int]:
        """Return in-memory hit/miss counters plus on-disk entry counts."""
        json_dir = self.cache_dir / "json"
        files_dir = self.cache_dir / "files"
        json_count = sum(1 for p in json_dir.glob("*.json")) if json_dir.is_dir() else 0
        file_count = (
            sum(1 for p in files_dir.iterdir() if p.is_dir() and (p / "manifest.json").is_file())
            if files_dir.is_dir()
            else 0
        )
        return {
            "hits": self._hits,
            "misses": self._misses,
            "json_entries": json_count,
            "file_entries": file_count,
        }
