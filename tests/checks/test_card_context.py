from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / ".opencode" / "skills" / "plan-authoring" / "scripts" / "card_context.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("card_context", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["card_context"] = module
    spec.loader.exec_module(module)
    return module


card_context = _load()


def _plan(tmp_path: Path, read_set: str, affects: str) -> Path:
    plan = tmp_path / "docs" / "plans" / "999_sample.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(
        "# Sample\n\n## Tasks\n"
        "- [ ] TASK-1: Measure one card\n"
        "      ACTIONS: read and edit.\n"
        "      DONE WHEN: pytest exits 0\n"
        f"      AFFECTS: {affects}\n"
        f"      READ SET: {read_set}\n",
        encoding="utf-8",
    )
    return plan


def _file(tmp_path: Path, name: str, size: int) -> Path:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


def test_loaded_union_counts_card_read_set_and_affects(tmp_path: Path) -> None:
    doc = _file(tmp_path, "docs/spec.md", 2_000)
    src = _file(tmp_path, "harness/render.py", 3_000)
    test_file = _file(tmp_path, "tests/test_render.py", 1_500)
    plan = _plan(
        tmp_path,
        f"`{doc.relative_to(tmp_path)}`; `{src.relative_to(tmp_path)}`",
        f"{src.relative_to(tmp_path)}; {test_file.relative_to(tmp_path)}",
    )
    result = card_context.measure(plan, "TASK-1", tmp_path)
    assert result.card_bytes > 0
    assert result.file_bytes == 6_500
    assert result.loaded == result.card_bytes + 6_500
    assert result.verdict == card_context.FITS
    assert [row.path for row in result.rows].count(src.resolve()) == 1


def test_band_boundaries_and_tight_strict(tmp_path: Path) -> None:
    assert card_context.OK_MAX == 100 * 1024
    assert card_context.HARD_MAX == 150 * 1024
    _file(tmp_path, "docs/spec.md", 1_000)
    assert (
        card_context.measure(
            _plan(tmp_path, "`docs/spec.md`", "small.txt"), "TASK-1", tmp_path
        ).verdict
        == card_context.FITS
    )
    _file(tmp_path, "docs/spec.md", 110 * 1024)
    assert (
        card_context.measure(
            _plan(tmp_path, "`docs/spec.md`", "small.txt"), "TASK-1", tmp_path
        ).verdict
        == card_context.TIGHT
    )
    _file(tmp_path, "docs/spec.md", 151 * 1024)
    assert (
        card_context.measure(
            _plan(tmp_path, "`docs/spec.md`", "small.txt"), "TASK-1", tmp_path
        ).verdict
        == card_context.SPLIT
    )


def test_missing_read_set_path_fails_and_missing_affects_is_future(tmp_path: Path) -> None:
    plan = _plan(tmp_path, "`missing.py`", "future/file.py")
    with pytest.raises(card_context.FootprintError):
        card_context.measure(plan, "TASK-1", tmp_path)
    _file(tmp_path, "missing.py", 10)
    result = card_context.measure(plan, "TASK-1", tmp_path)
    assert any(row.note == "missing (future)" and row.size == 0 for row in result.rows)


def test_directory_read_set_expands_without_caches_and_affects_dir_is_scope_only(
    tmp_path: Path,
) -> None:
    _file(tmp_path, "tests/checks/test_a.py", 200)
    _file(tmp_path, "tests/checks/__pycache__/test_a.pyc", 5_000)
    _file(tmp_path, "boards/b/output/old.svg", 9_000)
    plan = _plan(tmp_path, "`tests/checks`", "boards/b/output/")
    result = card_context.measure(plan, "TASK-1", tmp_path)
    assert result.file_bytes == 200
    assert any(row.label == "AFFECTS (dir)" and row.size == 0 for row in result.rows)


def test_cli_exit_codes(tmp_path: Path) -> None:
    _file(tmp_path, "docs/spec.md", 40 * 1024)
    plan = _plan(tmp_path, "`docs/spec.md`", "out.txt")
    assert card_context.main([str(plan), "TASK-1", "--root", str(tmp_path)]) == 0
    _file(tmp_path, "docs/spec.md", 120 * 1024)
    assert card_context.main([str(plan), "TASK-1", "--root", str(tmp_path)]) == 0
    assert card_context.main([str(plan), "TASK-1", "--root", str(tmp_path), "--strict"]) == 1
    _file(tmp_path, "docs/spec.md", 151 * 1024)
    assert card_context.main([str(plan), "TASK-1", "--root", str(tmp_path)]) == 1
    assert card_context.main([str(plan), "TASK-999", "--root", str(tmp_path)]) == 2
