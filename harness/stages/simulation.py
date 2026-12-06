from __future__ import annotations

from pathlib import Path

from harness.gates.simulation import G4Result, check_g4
from harness.resolve.context import Context


def check_board(repo_root: Path, context: Context) -> G4Result:
    return check_g4(repo_root, context)
