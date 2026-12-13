from __future__ import annotations

from pathlib import Path

from harness.gates.handoff import HandoffResult, generate_handoff
from harness.resolve.context import Context


def check_board(repo_root: Path, context: Context) -> HandoffResult:
    return generate_handoff(
        repo_root, context.root, context.board_id, context.machine, context.process
    )
