"""Unit tests for CktIR v1.4 cold-path RNLBackend export and coordinate-free roundtrip."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cktir import (  # noqa: E402
    RNLBackend,
    check_svs,
    emit_netlist,
    get_backend,
    import_spice_text,
    load_design,
    parse_design_dict,
)


class TestV14RNLBackend(unittest.TestCase):
    def test_rnl_backend_registered_and_emits_cold_annotations(self) -> None:
        backend = get_backend("rnl")
        self.assertIsInstance(backend, RNLBackend)

        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        rnl_text = emit_netlist(design, backend="rnl")

        self.assertIn('*# @VERSION("0.4")', rnl_text)
        self.assertIn('*# @CELL("DIFF_STAGE")', rnl_text)
        self.assertIn('*# @PLACE("M1"', rnl_text)
        self.assertIn('role="input_n"', rnl_text)

        # Round-trip back into CktIR strips RNL comments and proves SVS equivalence
        imported = import_spice_text(rnl_text)
        self.assertIn("DIFF_STAGE", imported)
        reloaded = parse_design_dict(imported["DIFF_STAGE"])
        self.assertTrue(reloaded.ok)
        svs = check_svs(design, reloaded, allow_port_rename=False)
        self.assertTrue(svs.equivalent, svs.mismatches)

        # Verify no coordinates leaked into pure CktIR JSON
        raw_json = str(imported["DIFF_STAGE"])
        self.assertNotIn("@PLACE", raw_json)

    def test_rnl_materialize_writes_file(self) -> None:
        design = load_design(ROOT / "examples" / "diff_stage.ckt.json")
        with tempfile.TemporaryDirectory() as tmpdir:
            written = RNLBackend().materialize(design, Path(tmpdir))
            self.assertEqual(len(written), 1)
            self.assertTrue(written[0].name.endswith(".rnl.sp"))
            self.assertTrue(written[0].is_file())


if __name__ == "__main__":
    unittest.main()


def test_v141_version_rnl_entrypoint_and_doc_convergence() -> None:
    import tomllib

    import cktir

    root = Path(__file__).resolve().parent.parent
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))

    assert cktir.__version__ == pyproject["project"]["version"]
    backends = pyproject["project"]["entry-points"]["cktir.backends"]
    assert backends["rnl"] == "cktir.backends_eda:RNLBackend"
    assert (root / "docs" / "archive" / "implementation-blueprint.md").is_file()
    for archived in ("roadmap.md", "improvement-plan.md", "long-term-direction.md"):
        assert not (root / "docs" / archived).exists()
        assert (root / "docs" / "archive" / archived).is_file()
