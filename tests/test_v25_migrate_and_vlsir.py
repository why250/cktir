"""v2.5 Part 2 tests: cktir migrate (v0.1 -> v0.2 + 1-WL SVS), docs/spec-v0.2.md, and VLSIR interop bridge."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from cktir import (
    __version__,
    check_svs,
    load_design,
    migrate_doc_v01_to_v02,
    migrate_path,
)
from cktir.cli import main as cli_main

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = ROOT / "examples"
DIFF_STAGE = EXAMPLES_DIR / "diff_stage.ckt.json"
TWO_STAGE = EXAMPLES_DIR / "two_stage_opamp.ckt.json"
SAR_TOP = ROOT / "benchmarks" / "sar_adc" / "sar_adc_top.ckt.json"


def test_version_and_spec_v02_present() -> None:
    assert tuple(int(x) for x in __version__.split(".")[:2]) >= (2, 5)
    spec_path = ROOT / "docs" / "spec-v0.2.md"
    assert spec_path.is_file()
    content = spec_path.read_text(encoding="utf-8")
    assert "cktir/v0.2" in content
    assert "SimRunner" in content
    assert "SpectreRunner" in content
    assert "cktir[vlsir]" in content


def test_migrate_doc_deterministic_and_idempotent() -> None:
    raw = {
        "$schema": "cktir/v0.1",
        "module": "RC_SIMPLE",
        "ports": {"IN": "in signal", "OUT": "out signal", "VSS": "inout power"},
        "devices": {"R1": "res (IN OUT) 1000", "C1": "cap (OUT VSS) 1e-12"},
    }
    upgraded, changes = migrate_doc_v01_to_v02(raw)
    assert upgraded["$schema"] == "cktir/v0.2"
    assert upgraded["kind"] == "module"
    assert "1k" in upgraded["devices"]["R1"]
    assert "1p" in upgraded["devices"]["C1"]
    assert any("cktir/v0.1 -> cktir/v0.2" in c for c in changes)

    # Idempotent second pass
    upgraded2, changes2 = migrate_doc_v01_to_v02(upgraded)
    assert upgraded2 == upgraded
    assert changes2 == []


def test_migrate_examples_tree_check_write_and_svs_equivalence(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dst = tmp_path / "examples_copy"
    shutil.copytree(EXAMPLES_DIR, dst)
    # Remove any stray dc_op sidecar if present
    for sc in dst.glob("*.dc_op.json"):
        sc.unlink()

    # 1. Dry-run --check detects v0.1 files and does not modify them
    rc_check = cli_main(["migrate", str(dst), "--check", "--json"])
    check_payload = json.loads(capsys.readouterr().out)
    assert rc_check == 1
    assert check_payload["ok"] is False
    assert check_payload["changed_files"] > 0

    # 2. Actual migration upgrades all files & verifies 1-WL SVS
    rc_mig = cli_main(["migrate", str(dst), "--json"])
    mig_payload = json.loads(capsys.readouterr().out)
    assert rc_mig == 0
    assert mig_payload["ok"] is True
    assert mig_payload["failed_files"] == 0
    assert mig_payload["changed_files"] > 0
    for entry in mig_payload["entries"]:
        if entry["changed"]:
            assert entry["svs_equivalent"] is True

    # JSONC comment preservation check
    jsonc_text = (dst / "rc_lowpass.ckt.jsonc").read_text(encoding="utf-8")
    assert '"cktir/v0.2"' in jsonc_text
    assert "//" in jsonc_text

    # 3. Second --check pass is clean (exit 0)
    rc_check2 = cli_main(["migrate", str(dst), "--check", "--json"])
    check2_payload = json.loads(capsys.readouterr().out)
    assert rc_check2 == 0
    assert check2_payload["ok"] is True
    assert check2_payload["changed_files"] == 0

    # 4. Missing path returns error cleanly
    bad = migrate_path(tmp_path / "does_not_exist.ckt.json")
    assert bad.ok is False
    assert bad.failed_files == 1


@pytest.mark.parametrize("circuit_path", [DIFF_STAGE, TWO_STAGE, SAR_TOP])
def test_vlsir_dict_roundtrip_preserves_1wl_svs_equivalence(circuit_path: Path) -> None:
    pytest.importorskip("cktir_eda")
    from cktir import design_to_vlsir_dict, vlsir_dict_to_design
    orig = load_design(circuit_path)
    assert orig.ok

    pkg_dict = design_to_vlsir_dict(orig)
    assert pkg_dict["domain"] == "cktir"
    assert pkg_dict["top"] == orig.root.name
    assert len(pkg_dict["modules"]) == len(orig.modules)

    restored = vlsir_dict_to_design(pkg_dict)
    assert restored.ok
    svs = check_svs(orig, restored)
    assert svs.equivalent is True, f"VLSIR roundtrip SVS mismatch on {circuit_path.name}: {svs.summary}"


def test_vlsir_proto_bridge_duck_typed_and_missing_extra() -> None:
    pytest.importorskip("cktir_eda")
    from cktir import (
        VlsirUnavailableError,
        design_to_vlsir_dict,
        design_to_vlsir_package,
        vlsir_package_to_design,
    )
    orig = load_design(DIFF_STAGE)
    assert orig.ok

    # Duck-typed Protobuf-like objects verify vlsir_package_to_design without requiring external wheel
    pkg_dict = design_to_vlsir_dict(orig)

    class _FakeModRef:
        def __init__(self, d: dict) -> None:
            self._d = d
            if "external" in d:
                self.external = SimpleNamespace(**d["external"])
            else:
                self.local = d["local"]

        def WhichOneof(self, _field: str) -> str:
            return "external" if "external" in self._d else "local"

    fake_modules = []
    for m in pkg_dict["modules"]:
        fake_insts = [
            SimpleNamespace(
                name=i["name"],
                module=_FakeModRef(i["module"]),
                parameters=[SimpleNamespace(name=p["name"], value=SimpleNamespace(string_value=p["value"])) for p in i["parameters"]],
                connections=[SimpleNamespace(portname=c["portname"], target=SimpleNamespace(sig=c["target"]["sig"])) for c in i["connections"]],
            )
            for i in m["instances"]
        ]
        fake_modules.append(
            SimpleNamespace(
                name=m["name"],
                ports=[SimpleNamespace(direction=p["direction"], signal=p["signal"]) for p in m["ports"]],
                signals=[SimpleNamespace(name=s["name"], width=s["width"]) for s in m["signals"]],
                parameters=[SimpleNamespace(name=p["name"], value=SimpleNamespace(string_value=p["value"])) for p in m["parameters"]],
                instances=fake_insts,
            )
        )
    fake_pkg = SimpleNamespace(domain="cktir", modules=fake_modules)
    rt = vlsir_package_to_design(fake_pkg, top_module=orig.root.name)
    assert check_svs(orig, rt).equivalent is True

    # If vlsir package is not installed in this environment, verify clean VlsirUnavailableError
    try:
        import vlsir  # noqa: F401
    except ImportError:
        with pytest.raises(VlsirUnavailableError, match=r"cktir\[vlsir\]"):
            design_to_vlsir_package(orig)
