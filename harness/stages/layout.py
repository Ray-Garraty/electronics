from __future__ import annotations

from pathlib import Path

from harness.gates.layout_gate import G5Result, check_g5
from harness.resolve.context import Context


def check_board(repo_root: Path, context: Context) -> G5Result:
    return check_g5(repo_root, context)
