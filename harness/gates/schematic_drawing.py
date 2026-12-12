"""L6 drawing-geometry gates for the resolved diagen schematic.

These are hard gates on the same ``DrawingMetrics`` the stage records as
evidence (README §7 / G3). They read a single board-declared bend budget from
``design/schematic_layout.yaml``; the operator fixed it to ``2`` with no
exceptions (decision log, L6). A net over budget fails the gate, it is not
silently downgraded.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from harness.render.schematic_metrics import DrawingMetrics

GATE = "G3"
DEFAULT_BEND_MAX = 2
DEFAULT_ALIGN_MAX = 0


class SchematicDrawingError(Exception):
    """The resolved drawing violates a layout gate."""


@dataclass(frozen=True)
class DrawingSummary:
    nets: int
    bends: int
    bend_max: int
    align_max: int
    jogs: int
    u_turns: int
    collinear_pairs: int
    parallel_overlaps: int
    avoidable_short_segments: int
    align_offsets: int


def check_drawing_metrics(
    metrics: DrawingMetrics,
    bend_max: int = DEFAULT_BEND_MAX,
    align_max: int = DEFAULT_ALIGN_MAX,
    bend_exceptions: Mapping[str, int] | None = None,
) -> DrawingSummary:
    """Raise ``SchematicDrawingError`` on the first violated rule set.

    BEND-01  every net <= ``bend_max`` bends, unless the board records a named
             exception (``bend_exceptions``) with a geometric reason
    SEG-01   no avoidable segment shorter than two grid units (pin leads exempt)
    JOG-01   no one-grid step, U-turn or same-net overlap
    COLLIN-01 no collinear wires of different nets
    ALIGN-01 no 2-pin net bent between already-collinear pins
    """
    exceptions = dict(bend_exceptions or {})
    findings: list[str] = []
    for net in metrics.nets:
        limit = exceptions.get(net.net, bend_max)
        if net.bends > limit:
            findings.append(f"BEND-01: net {net.net!r} has {net.bends} bends (max {limit})")
    if metrics.avoidable_short_segments:
        findings.append(
            f"SEG-01: {metrics.avoidable_short_segments} avoidable segment(s) shorter than "
            "two grid units"
        )
    if metrics.jogs:
        findings.append(f"JOG-01: {metrics.jogs} one-grid step(s)")
    if metrics.u_turns:
        findings.append(f"JOG-01: {metrics.u_turns} U-turn(s)")
    if metrics.parallel_overlaps:
        findings.append(f"JOG-01: {metrics.parallel_overlaps} same-net overlap(s)")
    if metrics.collinear_pairs:
        findings.append(
            f"COLLIN-01: {metrics.collinear_pairs} collinear wire pair(s) of different nets"
        )
    if metrics.align_offsets > align_max:
        findings.append(
            f"ALIGN-01: {metrics.align_offsets} avoidable alignment offset(s) (max {align_max})"
        )
    if findings:
        shown = "; ".join(findings[:20])
        more = "" if len(findings) <= 20 else f" (+{len(findings) - 20} more)"
        raise SchematicDrawingError(
            f"{GATE}: drawing layout has {len(findings)} violation(s): {shown}{more}"
        )
    return DrawingSummary(
        nets=len(metrics.nets),
        bends=metrics.bends,
        bend_max=bend_max,
        align_max=align_max,
        jogs=metrics.jogs,
        u_turns=metrics.u_turns,
        collinear_pairs=metrics.collinear_pairs,
        parallel_overlaps=metrics.parallel_overlaps,
        avoidable_short_segments=metrics.avoidable_short_segments,
        align_offsets=metrics.align_offsets,
    )


__all__ = [
    "DEFAULT_ALIGN_MAX",
    "DEFAULT_BEND_MAX",
    "GATE",
    "DrawingSummary",
    "SchematicDrawingError",
    "check_drawing_metrics",
]
