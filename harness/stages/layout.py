from __future__ import annotations

from pathlib import Path

from harness.gates.layout_gate import G5Result, check_g5
from harness.gates.pcb import PcbError
from harness.layout.metrics import advisory_report_lines, routing_metrics
from harness.resolve.context import Context


def check_board(repo_root: Path, context: Context) -> G5Result:
    try:
        routing_lines = advisory_report_lines(routing_metrics(context.root))
    except PcbError:
        routing_lines = ()
    return check_g5(repo_root, context, routing_lines=routing_lines)
