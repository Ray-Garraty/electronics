"""Discover boards and their generated NC files for the job picker."""

from __future__ import annotations

from pathlib import Path

from harness.common.identifiers import ID_PATTERN


def list_boards(repo_root: Path) -> tuple[str, ...]:
    """Return board ids that have ``boards/<id>/board.yaml`` in name order."""
    boards_root = (repo_root / "boards").resolve()
    if not boards_root.is_dir():
        return ()
    board_ids: list[str] = []
    for entry in boards_root.iterdir():
        if not entry.is_dir() or ID_PATTERN.fullmatch(entry.name) is None:
            continue
        board_dir = _board_dir(repo_root, entry.name)
        if board_dir is not None and (board_dir / "board.yaml").is_file():
            board_ids.append(entry.name)
    return tuple(sorted(board_ids))


def list_nc_files(repo_root: Path, board_id: str) -> tuple[Path, ...]:
    """Return regular NC files under ``boards/<id>/gcode`` in name order."""
    board_dir = _board_dir(repo_root, board_id)
    if board_dir is None:
        return ()
    gcode_dir = board_dir / "gcode"
    if not gcode_dir.is_dir():
        return ()
    files = (
        path for path in gcode_dir.iterdir() if path.is_file() and path.suffix.lower() == ".nc"
    )
    return tuple(sorted(files, key=lambda path: path.name))


def _board_dir(repo_root: Path, board_id: str) -> Path | None:
    if ID_PATTERN.fullmatch(board_id) is None:
        return None
    boards_root = (repo_root / "boards").resolve()
    board_dir = (repo_root / "boards" / board_id).resolve()
    if board_dir.parent != boards_root or not board_dir.is_dir():
        return None
    return board_dir


__all__ = ["list_boards", "list_nc_files"]
