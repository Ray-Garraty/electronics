from __future__ import annotations

from pathlib import Path

from harness.gates.schematic import G3Result, check_g3
from harness.resolve.context import Context


def check_board(repo_root: Path, context: Context) -> G3Result:
    return check_g3(repo_root, context)
