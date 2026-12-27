"""L6 drawing-geometry gates for the resolved schematic drawing.

These are hard gates on the same ``DrawingMetrics`` the stage records as
evidence (README §7 / G3). They read a single board-declared bend budget from
``design/schematic_layout.yaml``; the operator fixed it to ``2`` with no
exceptions (decision log, L6). A net over budget fails the gate, it is not
silently downgraded. Copperhead schematics are measured from their committed
S-expression wires and pins; the gate rules are identical.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from harness.gates.connectivity import (
    build_union,
    library_pins,
    net_labels,
    placed_pins,
    point_key,
    positions,
    wires,
)
from harness.gates.sexpr import Node, SexprError, first_child, parse
from harness.render.schematic_metrics import GRID_MM, DrawingMetrics, measure_geometry

Point = tuple[float, float]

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


def _to_grid(point: Point) -> Point:
    return (point[0] / GRID_MM, point[1] / GRID_MM)


def _wire_net_map(
    root: Node,
    pins: Mapping[tuple[str, str], Point],
    segments: list[tuple[Point, Point]],
) -> dict[str, list[list[Point]]]:
    label_map: dict[str, list[Point]] = defaultdict(list)
    for name, position in net_labels(root):
        label_map[name].append(position)
    union = build_union(dict(pins), segments, positions(root, "junction"), dict(label_map))
    names: dict[tuple[int, int], str] = {}
    for name in sorted(label_map):
        for position in label_map[name]:
            names.setdefault(union.find(point_key(position)), name)
    pins_by_root: dict[tuple[int, int], list[str]] = defaultdict(list)
    for (ref, pin), position in pins.items():
        pins_by_root[union.find(point_key(position))].append(f"{ref}.{pin}")
    grouped: dict[tuple[int, int], list[tuple[Point, Point]]] = defaultdict(list)
    for start, end in segments:
        grouped[union.find(point_key(start))].append((start, end))
    wire_map: dict[str, list[list[Point]]] = {}
    for root_key in sorted(grouped):
        base = names.get(root_key)
        if base is None:
            base = ";".join(sorted(pins_by_root.get(root_key, []))) or (
                f"net:{root_key[0]}:{root_key[1]}"
            )
        unique = base
        index = 2
        while unique in wire_map:
            unique = f"{base}#{index}"
            index += 1
        wire_map[unique] = [[_to_grid(start), _to_grid(end)] for start, end in grouped[root_key]]
    return wire_map


def _grid_bbox(points: list[Point]) -> tuple[float, float, float, float]:
    if not points:
        return (0.0, 0.0, 0.0, 0.0)
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return (min(xs), min(ys), max(xs), max(ys))


def measure_schematic(schematic_text: str) -> DrawingMetrics:
    """Measure the committed copperhead schematic with the L6 metric core."""
    try:
        root = parse(schematic_text)
    except SexprError as exc:
        raise SchematicDrawingError(
            f"{GATE}: design/schematic.kicad_sch is not valid S-expression: {exc}"
        ) from exc
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        raise SchematicDrawingError(f"{GATE}: schematic has no lib_symbols block")
    pins = placed_pins(root, library_pins(lib_symbols))
    segments = wires(root)
    wire_map = _wire_net_map(root, pins, segments)
    raw_points = [*pins.values(), *(point for pair in segments for point in pair)]
    return measure_geometry(
        wire_map,
        [_to_grid(point) for point in pins.values()],
        _grid_bbox([_to_grid(point) for point in raw_points]),
    )


__all__ = [
    "DEFAULT_ALIGN_MAX",
    "DEFAULT_BEND_MAX",
    "GATE",
    "DrawingSummary",
    "SchematicDrawingError",
    "check_drawing_metrics",
    "measure_schematic",
]
