from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from harness.gates.checks.registry import (
    PARAMS_SUFFIX,
    SCHEMA_DIR,
    TARGET_SUFFIX,
    CheckerRegistryError,
    load_checkers,
)


def _names(suffix: str) -> set[str]:
    return {path.name.removesuffix(suffix) for path in SCHEMA_DIR.glob(f"*{suffix}")}


def test_target_and_params_schemas_are_paired() -> None:
    targets = _names(TARGET_SUFFIX)
    params = _names(PARAMS_SUFFIX)
    assert targets, "no checker target schemas found"
    assert targets == params


def test_loader_returns_every_paired_checker() -> None:
    checkers = load_checkers()
    assert {checker.name for checker in checkers} == _names(TARGET_SUFFIX)
    for checker in checkers:
        assert checker.target_schema["type"] == "object"
        assert checker.params_schema["type"] == "object"


def test_loader_discovers_a_new_schema_pair(tmp_path: Path) -> None:
    schemas = tmp_path / "schemas"
    shutil.copytree(SCHEMA_DIR, schemas)
    for suffix in (TARGET_SUFFIX, PARAMS_SUFFIX):
        (schemas / f"scratch_check{suffix}").write_text('{"type": "object"}', encoding="utf-8")
    names = {checker.name for checker in load_checkers(schemas)}
    assert "scratch_check" in names


def test_loader_rejects_an_unpaired_schema(tmp_path: Path) -> None:
    schemas = tmp_path / "schemas"
    shutil.copytree(SCHEMA_DIR, schemas)
    (schemas / f"orphan_check{TARGET_SUFFIX}").write_text('{"type": "object"}', encoding="utf-8")
    with pytest.raises(CheckerRegistryError, match="missing params schema for orphan_check"):
        load_checkers(schemas)
