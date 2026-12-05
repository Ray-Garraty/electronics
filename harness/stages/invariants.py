from __future__ import annotations

from pathlib import Path

from harness.gates import invariants
from harness.resolve.context import Context


def render_board(repo_root: Path, context: Context) -> invariants.RenderedInvariants:
    return invariants.render_board(context.root)


def check_board(repo_root: Path, context: Context) -> invariants.G1Result:
    return invariants.check_g1(context.root)
