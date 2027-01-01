from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.gui.job_sources import (
    Operation,
    classify_nc,
    list_boards,
    list_nc_files,
    list_operations,
)


def _board(repo: Path, board_id: str, *, files: tuple[str, ...] = ()) -> Path:
    board = repo / "boards" / board_id
    (board / "gcode").mkdir(parents=True)
    (board / "board.yaml").write_text("machine: test\n", encoding="utf-8")
    for name in files:
        (board / "gcode" / name).write_text("G0 X0\n", encoding="utf-8")
    return board


def test_lists_board_directories_with_board_yaml_only(tmp_path: Path) -> None:
    _board(tmp_path, "beta", files=("02.nc",))
    _board(tmp_path, "alpha", files=("01.nc",))
    (tmp_path / "boards" / "without_binding" / "gcode").mkdir(parents=True)
    _board(tmp_path, "Bad-Id")
    (tmp_path / "boards" / "not_a_dir").write_text("x", encoding="utf-8")

    assert list_boards(tmp_path) == ("alpha", "beta")


def test_missing_boards_directory_returns_no_sources(tmp_path: Path) -> None:
    assert list_boards(tmp_path) == ()
    assert list_nc_files(tmp_path, "alpha") == ()


def test_lists_only_regular_nc_files_in_name_order(tmp_path: Path) -> None:
    board = _board(tmp_path, "alpha", files=("02_isolation.nc", "01_drill.nc", "notes.txt"))
    (board / "gcode" / "nested.nc").mkdir()
    (board / "gcode" / "upper.NC").write_text("G0\n", encoding="utf-8")

    assert list_nc_files(tmp_path, "alpha") == (
        board / "gcode" / "01_drill.nc",
        board / "gcode" / "02_isolation.nc",
        board / "gcode" / "upper.NC",
    )


def test_board_without_gcode_has_no_files(tmp_path: Path) -> None:
    board = tmp_path / "boards" / "empty"
    board.mkdir(parents=True)
    (board / "board.yaml").write_text("machine: test\n", encoding="utf-8")

    assert list_nc_files(tmp_path, "empty") == ()


@pytest.mark.parametrize("board_id", ["../escape", "Upper", "missing", ""])
def test_invalid_or_missing_board_has_no_files(tmp_path: Path, board_id: str) -> None:
    _board(tmp_path, "valid", files=("01.nc",))
    (tmp_path / "escape" / "gcode").mkdir(parents=True)
    (tmp_path / "escape" / "gcode" / "01.nc").write_text("G0\n", encoding="utf-8")

    assert list_nc_files(tmp_path, board_id) == ()


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("01_isolation_top.nc", Operation.ISOLATION_TOP),
        ("02_isolation_back.nc", Operation.ISOLATION_BACK),
        ("isolation.nc", Operation.ISOLATION_TOP),
        ("03_drill.nc", Operation.DRILL),
        ("02_drill_3.nc", Operation.DRILL),
        ("04_outline.nc", Operation.OUTLINE),
        ("upper.NC", None),
        ("runner.nc", None),
    ],
)
def test_classify_nc_maps_operation_tokens(name: str, expected: Operation | None) -> None:
    assert classify_nc(Path(name)) is expected


def test_list_operations_returns_available_files_in_fixed_ui_order(tmp_path: Path) -> None:
    board = _board(
        tmp_path,
        "alpha",
        files=(
            "04_outline.nc",
            "01_drill.nc",
            "03_isolation_back.nc",
            "01_isolation_top.nc",
            "notes.txt",
            "runner.nc",
        ),
    )

    assert list_operations(tmp_path, "alpha") == (
        (Operation.ISOLATION_TOP, board / "gcode" / "01_isolation_top.nc"),
        (Operation.ISOLATION_BACK, board / "gcode" / "03_isolation_back.nc"),
        (Operation.DRILL, board / "gcode" / "01_drill.nc"),
        (Operation.OUTLINE, board / "gcode" / "04_outline.nc"),
    )


def test_list_operations_keeps_first_file_per_operation(tmp_path: Path) -> None:
    board = _board(tmp_path, "alpha", files=("02_isolation_top.nc", "01_isolation_top.nc"))

    assert list_operations(tmp_path, "alpha") == (
        (Operation.ISOLATION_TOP, board / "gcode" / "01_isolation_top.nc"),
    )


def test_list_operations_for_board_without_files_is_empty(tmp_path: Path) -> None:
    _board(tmp_path, "empty")

    assert list_operations(tmp_path, "empty") == ()
