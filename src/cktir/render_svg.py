"""Backward-compatible shim re-exporting CktIR's modular schematic compiler (`cktir.schematic`)."""
from __future__ import annotations

from . import schematic as _schematic

globals().update({k: getattr(_schematic, k) for k in dir(_schematic) if not k.startswith("__")})
__all__ = list(_schematic.__all__)
