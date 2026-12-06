from __future__ import annotations

from pathlib import Path

from harness.gates.bom import G2Result, check_g2
from harness.resolve.context import Context


def check_board(repo_root: Path, context: Context) -> G2Result:
    return check_g2(
        repo_root,
        context.root,
        context.board_id,
        context.machine,
        context.cam_overrides,
    )
