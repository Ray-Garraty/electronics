from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from firmware.grbl_cnc3020.grbl_build import (
    BuildError,
    CompileConfig,
    apply_patch,
    check_effective_macros,
    check_image_fits,
    check_source_definitions,
    compare_images,
    comparison_lines,
    load_config,
    patch_series,
    pin_makefile,
    pulloff_defines,
    pulloff_flags,
    version_string,
)

REPO_ROOT = Path(__file__).parents[2]
LIMITS = REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml"


def _config(**overrides: object) -> CompileConfig:
    values: dict[str, object] = {
        "device": "atmega328p",
        "clock": "16000000",
        "compile_flags": "-Os -flto",
        "bootloader_start": 8,
        "required_defines": ("#define CPU_MAP_ATMEGA328P",),
        "forbidden_defines": ("COREXY",),
        "required_macros": ("BLOCK_BUFFER_SIZE 16",),
    }
    values.update(overrides)
    return CompileConfig(**values)  # type: ignore[arg-type]


def _tree(tmp_path: Path, text: str) -> Path:
    grbl = tmp_path / "grbl"
    grbl.mkdir()
    (grbl / "config.h").write_text(text, encoding="utf-8")
    return tmp_path


def _flash(region: bytes, bootloader_start: int, bootloader: bytes = b"BOOT") -> bytes:
    padding = b"\xff" * (bootloader_start - len(region))
    return region + padding + bootloader


def test_load_config_reads_values(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(
            {
                "device": "atmega328p",
                "clock": "16000000",
                "compile_flags": "-Os",
                "bootloader_start": 30720,
                "required_defines": ["#define X"],
                "forbidden_defines": ["Y"],
                "required_macros": ["Z 1"],
            }
        ),
        encoding="utf-8",
    )

    config = load_config(path)

    assert config.bootloader_start == 30720
    assert config.required_defines == ("#define X",)
    assert config.forbidden_defines == ("Y",)


def test_load_config_rejects_missing_key(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"device": "atmega328p"}), encoding="utf-8")

    with pytest.raises(ValueError):
        load_config(path)


def test_required_define_present(tmp_path: Path) -> None:
    tree = _tree(tmp_path, "#define CPU_MAP_ATMEGA328P\n")

    assert check_source_definitions(tree, _config()) == []


def test_required_define_missing(tmp_path: Path) -> None:
    tree = _tree(tmp_path, "#define DEFAULTS_GENERIC\n")

    assert check_source_definitions(tree, _config()) == [
        "required define missing: #define CPU_MAP_ATMEGA328P"
    ]


def test_forbidden_define_active(tmp_path: Path) -> None:
    tree = _tree(tmp_path, "#define CPU_MAP_ATMEGA328P\n#define COREXY\n")

    assert check_source_definitions(tree, _config()) == ["forbidden define is active: COREXY"]


def test_forbidden_define_commented_is_allowed(tmp_path: Path) -> None:
    tree = _tree(tmp_path, "#define CPU_MAP_ATMEGA328P\n// #define COREXY\n")

    assert check_source_definitions(tree, _config()) == []


def test_effective_macros_present() -> None:
    macros = "#define BLOCK_BUFFER_SIZE 16\n#define VARIABLE_SPINDLE \n"
    config = _config(required_macros=("BLOCK_BUFFER_SIZE 16", "VARIABLE_SPINDLE"))

    assert check_effective_macros(macros, config) == []


def test_effective_macro_missing() -> None:
    macros = "#define BLOCK_BUFFER_SIZE 16\n"
    config = _config(required_macros=("BLOCK_BUFFER_SIZE 16", "VARIABLE_SPINDLE"))

    assert check_effective_macros(macros, config) == ["effective macro mismatch: VARIABLE_SPINDLE"]


def test_version_string(tmp_path: Path) -> None:
    grbl_h = tmp_path / "grbl.h"
    grbl_h.write_text(
        '#define GRBL_VERSION "1.1f"\n#define GRBL_VERSION_BUILD "20170801"\n',
        encoding="utf-8",
    )

    assert version_string(grbl_h) == "1.1f.20170801"
    assert version_string(grbl_h, build_id="abc12345") == "1.1f.abc12345"


def test_build_id_patch_keeps_the_fallback_and_allows_override(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    (tree / "grbl").mkdir(parents=True)
    shutil.copyfile(
        REPO_ROOT / "vendor" / "grbl" / "grbl" / "grbl.h",
        tree / "grbl" / "grbl.h",
    )
    patch = REPO_ROOT / "firmware" / "grbl_cnc3020" / "patches" / "0009-build-id-override.patch"

    apply_patch(tree, patch, git=shutil.which("git") or "git")

    grbl_h = tree / "grbl" / "grbl.h"
    text = grbl_h.read_text(encoding="utf-8")
    assert "#ifndef GRBL_VERSION_BUILD" in text
    assert version_string(grbl_h) == "1.1f.20170801"


def test_pin_makefile_replaces_single_compile_line(tmp_path: Path) -> None:
    makefile = tmp_path / "Makefile"
    makefile.write_text("X = 1\nCOMPILE = avr-gcc old\nY = 2\n", encoding="utf-8")

    pin_makefile(makefile, _config())

    text = makefile.read_text(encoding="utf-8")
    assert "COMPILE = avr-gcc -Os -flto" in text
    assert "COMPILE = avr-gcc old" not in text


def test_pin_makefile_requires_a_compile_line(tmp_path: Path) -> None:
    makefile = tmp_path / "Makefile"
    makefile.write_text("X = 1\n", encoding="utf-8")

    with pytest.raises(BuildError):
        pin_makefile(makefile, _config())


def test_compare_match_excludes_bootloader() -> None:
    flash = _flash(b"HELLO", bootloader_start=8, bootloader=b"BOOT")

    comparison = compare_images(b"HELLO", flash, bootloader_start=8)

    assert comparison.matched
    assert comparison.grbl_end == 5
    assert comparison.differing == 0


def test_compare_delta_reports_first_and_last_diff() -> None:
    region = b"HELXO"
    flash = _flash(region, bootloader_start=8)

    comparison = compare_images(b"HELLO", flash, bootloader_start=8)

    assert not comparison.matched
    assert comparison.differing == 1
    assert comparison.first_diff == 3
    assert comparison.last_diff == 3


def test_compare_detects_layout_difference() -> None:
    built = b"xxGrbl 1.1f"
    region = b"Grbl 1.1fxx"
    flash = _flash(region, bootloader_start=len(region))

    comparison = compare_images(built, flash, bootloader_start=len(region))

    assert comparison.matched is False
    assert comparison.same_layout is False


def test_comparison_lines_reports_match() -> None:
    comparison = compare_images(b"HELLO", _flash(b"HELLO", 8), bootloader_start=8)

    lines = comparison_lines(comparison, "image.bin", "deadbeef")

    assert any("MATCH" in line for line in lines)


def test_comparison_lines_reports_delta() -> None:
    comparison = compare_images(b"HELLO", _flash(b"HELXO", 8), bootloader_start=8)

    lines = comparison_lines(comparison, "image.bin", "deadbeef")

    assert any("DELTA" in line for line in lines)
    assert any("compiler codegen" in line for line in lines)


def test_pulloff_flags_are_build_defines() -> None:
    assert pulloff_flags(2.0, 50.0) == (
        "-DLIMIT_PULLOFF_MM=2",
        "-DLIMIT_PULLOFF_FEED=50",
    )


def test_pulloff_flags_fail_closed_on_a_missing_value() -> None:
    with pytest.raises(BuildError):
        pulloff_flags(None, 50.0)
    with pytest.raises(BuildError):
        pulloff_flags(2.0, None)


def test_pulloff_defines_read_the_operator_profile() -> None:
    assert pulloff_defines(LIMITS) == (
        "-DLIMIT_PULLOFF_MM=2",
        "-DLIMIT_PULLOFF_FEED=50",
    )


def test_patch_series_is_ordered(tmp_path: Path) -> None:
    for name in ("0002-b.patch", "0001-a.patch", "notes.txt"):
        (tmp_path / name).write_text("x", encoding="utf-8")

    assert [path.name for path in patch_series(tmp_path)] == ["0001-a.patch", "0002-b.patch"]


def test_apply_patch_changes_the_copy(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (work / "f.txt").write_text("hello\n", encoding="utf-8")
    patch = tmp_path / "0001.patch"
    patch.write_text(
        "diff --git a/f.txt b/f.txt\n--- a/f.txt\n+++ b/f.txt\n@@ -1 +1 @@\n-hello\n+world\n",
        encoding="utf-8",
    )

    apply_patch(work, patch, git=shutil.which("git") or "git")

    assert (work / "f.txt").read_text(encoding="utf-8") == "world\n"


def test_check_image_fits_accepts_the_application_region(tmp_path: Path) -> None:
    image = tmp_path / "grbl.bin"
    image.write_bytes(b"x" * 100)

    assert check_image_fits(image, bootloader_start=128) == 100


def test_check_image_fits_rejects_a_bootloader_overlap(tmp_path: Path) -> None:
    image = tmp_path / "grbl.bin"
    image.write_bytes(b"x" * 200)

    with pytest.raises(BuildError):
        check_image_fits(image, bootloader_start=128)


def test_flash_headroom_patch_matches_the_compile_config(tmp_path: Path) -> None:
    vendor_config = REPO_ROOT / "vendor" / "grbl" / "grbl" / "config.h"
    patch = REPO_ROOT / "firmware" / "grbl_cnc3020" / "patches" / "0004-flash-headroom.patch"
    config_path = REPO_ROOT / "firmware" / "grbl_cnc3020" / "config" / "compile_config.json"
    tree = tmp_path / "tree"
    (tree / "grbl").mkdir(parents=True)
    shutil.copyfile(vendor_config, tree / "grbl" / "config.h")

    apply_patch(tree, patch, git=shutil.which("git") or "git")

    config = load_config(config_path)
    assert "#define N_STARTUP_LINE 0" in config.required_defines
    assert check_source_definitions(tree, config) == []
    patched = (tree / "grbl" / "config.h").read_text(encoding="utf-8")
    for name in (
        "REPORT_FIELD_PIN_STATE",
        "REPORT_FIELD_WORK_COORD_OFFSET",
        "MESSAGE_PROBE_COORDINATES",
        "VARIABLE_SPINDLE",
        "ADAPTIVE_MULTI_AXIS_STEP_SMOOTHING",
    ):
        assert f"#define {name}" in patched
