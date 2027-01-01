"""Discover boards and their generated NC files for the job picker."""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path

from harness.common.identifiers import ID_PATTERN


class Operation(StrEnum):
    ISOLATION_TOP = "isolation_top"
    ISOLATION_BACK = "isolation_back"
    DRILL = "drill"
    OUTLINE = "outline"


OPERATION_ORDER: tuple[Operation, ...] = (
    Operation.ISOLATION_TOP,
    Operation.ISOLATION_BACK,
    Operation.DRILL,
    Operation.OUTLINE,
)

OPERATION_LABELS: dict[Operation, str] = {
    Operation.ISOLATION_TOP: "Гравировка верхней стороны",
    Operation.ISOLATION_BACK: "Гравировка нижней стороны",
    Operation.DRILL: "Сверловка",
    Operation.OUTLINE: "Вырезка по контуру",
}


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


def classify_nc(path: Path) -> Operation | None:
    """Map an NC file name to its board operation, or ``None`` if unknown."""
    tokens = set(re.split(r"[^a-z0-9]+", path.stem.lower()))
    if "isolation" in tokens:
        return Operation.ISOLATION_BACK if "back" in tokens else Operation.ISOLATION_TOP
    if "drill" in tokens:
        return Operation.DRILL
    if "outline" in tokens:
        return Operation.OUTLINE
    return None


def list_operations(repo_root: Path, board_id: str) -> tuple[tuple[Operation, Path], ...]:
    """Return available operations with their NC files in fixed UI order."""
    by_operation: dict[Operation, Path] = {}
    for path in list_nc_files(repo_root, board_id):
        operation = classify_nc(path)
        if operation is not None and operation not in by_operation:
            by_operation[operation] = path
    return tuple(
        (operation, by_operation[operation])
        for operation in OPERATION_ORDER
        if operation in by_operation
    )


def _board_dir(repo_root: Path, board_id: str) -> Path | None:
    if ID_PATTERN.fullmatch(board_id) is None:
        return None
    boards_root = (repo_root / "boards").resolve()
    board_dir = (repo_root / "boards" / board_id).resolve()
    if board_dir.parent != boards_root or not board_dir.is_dir():
        return None
    return board_dir


__all__ = [
    "OPERATION_LABELS",
    "OPERATION_ORDER",
    "Operation",
    "classify_nc",
    "list_boards",
    "list_nc_files",
    "list_operations",
]
