from __future__ import annotations

import contextlib
import importlib
import os
import site
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

DIST_PACKAGES = (
    Path("/usr/lib/python3/dist-packages"),
    Path("/usr/local/lib/python3/dist-packages"),
)


class LayoutToolError(Exception):
    """A layout-authoring tool is unavailable or failed to run."""


def _candidate_paths() -> list[Path]:
    paths = list(DIST_PACKAGES)
    paths.extend(
        Path(root) / "lib" / "python3" / "dist-packages" for root in (sys.prefix, sys.base_prefix)
    )
    with contextlib.suppress(IndexError, AttributeError):
        paths.append(Path(site.getsitepackages()[0]) / "dist-packages")
    unique: list[Path] = []
    for path in paths:
        if path.is_dir() and path not in unique:
            unique.append(path)
    return unique


def pcbnew() -> ModuleType:
    try:
        return importlib.import_module("pcbnew")
    except ModuleNotFoundError:
        for path in _candidate_paths():
            if str(path) not in sys.path:
                sys.path.append(str(path))
        try:
            return importlib.import_module("pcbnew")
        except ModuleNotFoundError as exc:
            raise LayoutToolError(
                "KiCad's pcbnew Python module is missing; install KiCad with "
                "sudo scripts/provision/dev_pc/system.sh"
            ) from exc


def load_board(board_path: Path) -> Any:
    module = pcbnew()
    if not board_path.is_file():
        raise LayoutToolError(f"PCB does not exist: {board_path}")
    board = module.LoadBoard(str(board_path))
    if board is None:
        raise LayoutToolError(f"KiCad could not load board: {board_path}")
    return board


def save_board(board: Any, board_path: Path) -> None:
    board_path.parent.mkdir(parents=True, exist_ok=True)
    if not pcbnew().SaveBoard(str(board_path), board):
        raise LayoutToolError(f"KiCad could not save board: {board_path}")


def from_mm(value: float) -> int:
    return int(pcbnew().FromMM(value))


def to_mm(value: int) -> float:
    return float(value) / 1e6


def java_command(env: dict[str, str] | None = None) -> str:
    source = env if env is not None else os.environ
    explicit = source.get("FREEROUTING_JAVA", "").strip()
    if explicit:
        return explicit
    return "java"
