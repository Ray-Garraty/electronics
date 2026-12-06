from __future__ import annotations

from pathlib import Path

from harness.gates.handoff import G8Result, check_g8
from harness.resolve.context import Context


def check_board(repo_root: Path, context: Context) -> G8Result:
    return check_g8(repo_root, context.root, context.board_id, context.machine, context.process)
