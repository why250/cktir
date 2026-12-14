"""Pluggable frontend protocol (cktir.frontends) and built-in SPICE frontend."""
from __future__ import annotations

import sys
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

FRONTEND_ENTRY_POINT_GROUP = "cktir.frontends"


@runtime_checkable
class FrontendPlugin(Protocol):
    """Protocol implemented by any CktIR project/netlist importer frontend plugin."""

    name: str
    extensions: tuple[str, ...]

    def can_import(self, path: Path) -> bool:
        """Return True if this frontend can import the given file or project directory."""

    def import_project(
        self, path: Path, out_dir: Path, *, pdk: str | None = None, **kwargs: Any,
    ) -> list[Path]:
        """Import an external circuit project/file into canonical .ckt.json file(s)."""


class SpiceFrontend:
    """Built-in SPICE / CDL netlist frontend wrapping import_spice_file()."""

    name = "spice"
    extensions: tuple[str, ...] = (".sp", ".spice", ".cir", ".net", ".cdl")

    def can_import(self, path: Path) -> bool:
        return path.suffix.lower() in self.extensions

    def import_project(
        self, path: Path, out_dir: Path, *, pdk: str | None = None, **kwargs: Any,
    ) -> list[Path]:
        from .import_spice import import_spice_file

        pdk_profile = None if pdk in (None, "", "none") else pdk
        return import_spice_file(path, out_dir, pdk_profile=pdk_profile)


_FRONTENDS: dict[str, FrontendPlugin] = {}
_DISCOVERED = False


def register_frontend(plugin: FrontendPlugin) -> None:
    """Register a frontend plugin under its lowercase name."""
    _FRONTENDS[plugin.name.strip().lower()] = plugin


def discover_frontends(*, force: bool = False, strict: bool = False) -> dict[str, FrontendPlugin]:
    """Discover and register external frontends declared via Python entry_points."""
    global _DISCOVERED
    if _DISCOVERED and not force:
        return dict(_FRONTENDS)
    _DISCOVERED = True
    for ep in entry_points(group=FRONTEND_ENTRY_POINT_GROUP):
        key = ep.name.strip().lower()
        if key in _FRONTENDS and not force:
            continue
        try:
            loaded = ep.load()
            plugin = loaded() if isinstance(loaded, type) or (callable(loaded) and not hasattr(loaded, "import_project")) else loaded
            register_frontend(plugin)
        except Exception as exc:
            dist_name = getattr(getattr(ep, "dist", None), "name", ep.value)
            msg = f"Failed to load cktir.frontends entry point '{ep.name}' from '{dist_name}': {exc}"
            if strict:
                raise RuntimeError(msg) from exc
            print(f"WARNING: {msg}", file=sys.stderr)
    return dict(_FRONTENDS)


def get_frontend(name: str) -> FrontendPlugin:
    """Retrieve a registered frontend plugin by name."""
    discover_frontends()
    key = name.strip().lower()
    if key not in _FRONTENDS:
        raise KeyError(f"Unknown frontend '{name}'. Available: {sorted(_FRONTENDS)}")
    return _FRONTENDS[key]


def list_frontends() -> list[str]:
    """Return sorted names of registered frontends."""
    discover_frontends()
    return sorted(_FRONTENDS)


def detect_frontend(path: Path | str) -> FrontendPlugin:
    """Unambiguously detect the frontend plugin matching a file or project path."""
    p = Path(path)
    discover_frontends()
    matches = [fe for _, fe in sorted(_FRONTENDS.items()) if fe.can_import(p)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError(f"No registered frontend can import '{p}'. Available frontends: {sorted(_FRONTENDS)}")
    names = [m.name for m in matches]
    raise ValueError(f"Ambiguous frontend for '{p}'; multiple frontends matched: {names}. Specify --frontend explicitly.")


register_frontend(SpiceFrontend())
