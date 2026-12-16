from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from harness.resolve.board_create import BOARD_DIRECTORIES, BoardCreateError, create_board
from harness.schemas.manifest import BOARD_SCHEMA, validation_errors


def test_creates_board_from_template(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    target = create_board(root, "fresh_board", "synth_mill")
    assert target == root / "boards" / "fresh_board"
    manifest = yaml.safe_load((target / "board.yaml").read_text(encoding="utf-8"))
    assert validation_errors(manifest, BOARD_SCHEMA) == []
    assert manifest["id"] == "fresh_board"
    assert manifest["machine"] == "synth_mill"
    assert manifest["process"] == "milled_single_sided"
    assert (target / "spec" / "ts.md").is_file()
    assert (target / "spec" / "decisions.md").is_file()
    for name in BOARD_DIRECTORIES:
        assert (target / name).is_dir()


def test_refuses_to_overwrite_existing_board(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    create_board(root, "fresh_board", "synth_mill")
    with pytest.raises(BoardCreateError, match="already exists"):
        create_board(root, "fresh_board", "synth_mill")


def test_rejects_invalid_board_id(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    with pytest.raises(BoardCreateError, match="snake_case"):
        create_board(root, "Bad Id", "synth_mill")


def test_rejects_invalid_machine_id(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    with pytest.raises(BoardCreateError, match="snake_case"):
        create_board(root, "fresh_board", "../machine")


def test_identifier_patterns_have_one_owner() -> None:
    from harness.common.identifiers import ID_PATTERN, VARIANT_PATTERN
    from harness.gates import catalog, datasheet, machine
    from harness.resolve import board_create, context

    assert board_create.ID_PATTERN is ID_PATTERN
    assert context.ID_PATTERN is ID_PATTERN
    assert machine.ID_PATTERN is ID_PATTERN
    assert catalog.VARIANT_PATTERN is VARIANT_PATTERN
    assert datasheet.VARIANT_PATTERN is VARIANT_PATTERN
