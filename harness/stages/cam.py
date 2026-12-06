from __future__ import annotations

from pathlib import Path

from harness.gates.cam import G7Result, check_g7
from harness.resolve.context import Context


def check_board(repo_root: Path, context: Context) -> G7Result:
    return check_g7(repo_root, context.root, context.board_id, context.machine)
