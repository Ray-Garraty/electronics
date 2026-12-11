from __future__ import annotations

from pathlib import Path

from harness.gates.fabrication import G6Result, check_g6
from harness.resolve.context import Context


def check_board(repo_root: Path, context: Context) -> G6Result:
    return check_g6(repo_root, context.root, context.board_id, context.process)
