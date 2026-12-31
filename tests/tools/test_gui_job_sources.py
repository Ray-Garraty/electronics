from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.gui.job_sources import list_boards, list_nc_files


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
