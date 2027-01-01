from __future__ import annotations

from pathlib import Path

import pytest

from harness.common.firmware_identity import FirmwareIdentityError, firmware_build_id


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "vendor" / "grbl" / "grbl").mkdir(parents=True)
    (root / "vendor" / "grbl" / "grbl" / "grbl.h").write_text("// vendor\n", encoding="utf-8")
    firmware = root / "firmware" / "grbl_cnc3020"
    (firmware / "config").mkdir(parents=True)
    (firmware / "patches").mkdir()
    (firmware / "config" / "compile_config.json").write_text("{}", encoding="utf-8")
    (firmware / "grbl_build.py").write_text("# build\n", encoding="utf-8")
    (firmware / "patches" / "0001-test.patch").write_text("patch one\n", encoding="utf-8")
    limits = root / "lib" / "machine" / "cnc3020"
    limits.mkdir(parents=True)
    (limits / "limits.yaml").write_text(
        "limit_pulloff_mm: 2.0\nlimit_pulloff_feed: 50\n",
        encoding="utf-8",
    )
    return root


def test_build_id_is_stable_eight_hex_digits(tmp_path: Path) -> None:
    root = _repo(tmp_path)

    first = firmware_build_id(root, "cnc3020")
    second = firmware_build_id(root, "cnc3020")

    assert first == second
    assert len(first) == 8
    assert all(char in "0123456789abcdef" for char in first)


def test_build_id_changes_when_a_build_input_changes(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    baseline = firmware_build_id(root, "cnc3020")

    patch = root / "firmware" / "grbl_cnc3020" / "patches" / "0001-test.patch"
    patch.write_text("patch changed\n", encoding="utf-8")
    after_patch = firmware_build_id(root, "cnc3020")
    limits = root / "lib" / "machine" / "cnc3020" / "limits.yaml"
    limits.write_text("limit_pulloff_mm: 3.0\nlimit_pulloff_feed: 50\n", encoding="utf-8")
    after_limits = firmware_build_id(root, "cnc3020")

    assert after_patch != baseline
    assert after_limits != after_patch


def test_build_id_rejects_an_unknown_machine(tmp_path: Path) -> None:
    root = _repo(tmp_path)

    with pytest.raises(FirmwareIdentityError):
        firmware_build_id(root, "not-a-machine")


def test_build_id_rejects_a_missing_patch_series(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    patch = root / "firmware" / "grbl_cnc3020" / "patches" / "0001-test.patch"
    patch.unlink()

    with pytest.raises(FirmwareIdentityError):
        firmware_build_id(root, "cnc3020")
