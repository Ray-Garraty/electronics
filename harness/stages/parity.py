from __future__ import annotations

from pathlib import Path

from harness.gates.parity import ParityResult, check_parity
from harness.resolve.context import Context


def check_board(repo_root: Path, context: Context) -> ParityResult:
    return check_parity(repo_root, context.root, context.local_parts)
