"""Advisory geometry metrics for the resolved diagen schematic drawing.

This module measures the same object both consumers use, the ``Drawing``
resolved by the layout engine; it never re-derives placement from the SVG or
from the committed KiCad schematic. The numbers are stage evidence for the
schematic-layout-quality plan and are not a gate: the gate contract lives in
``docs/specs/schematic_generation.md`` and ``harness/gates/``.

Rules measured here are defined in ``docs/plans/schematic-layout-bends.md`` §12:
a bend is a vertex whose incoming and outgoing directions are perpendicular,
a straight net is one segment, and two segments of different nets are collinear
when they share a line and their spans overlap or sit closer than the parallel
clearance.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

from diagen.geom import Drawing

GRID_MM = 1.27
# Advisory parallel clearance for the collinear-different-net metric. The hard
# threshold is decided with the gate contract; until then the drawing keeps at
# least one grid unit between parallel wires of different nets.
PARALLEL_CLEARANCE_MM = GRID_MM
SHEET_WIDTH_MM = 420.0
SHEET_HEIGHT_MM = 297.0
SHEET_MARGIN_MM = 20.0

Point = tuple[float, float]
Segment = tuple[Point, Point]


@dataclass(frozen=True)
class NetGeometry:
    net: str
    segments: int
    bends: int
    length_mm: float
    min_segment_mm: float
    straight: bool


@dataclass(frozen=True)
class DrawingMetrics:
    layout_units: tuple[float, float]
    extent_mm: tuple[float, float]
    wire_length_mm: float
    segments: int
    bends: int
    crossings: int
    short_segments: int
    min_segment_mm: float
    collinear_pairs: int
    straight_ratio: float
    sheet_utilisation: float
    nets: tuple[NetGeometry, ...]

    def bends_of(self, net: str) -> int:
        for item in self.nets:
            if item.net == net:
                return item.bends
        return 0

    def as_dict(self) -> dict[str, object]:
        return {
            "layout_units": list(self.layout_units),
            "extent_mm": list(self.extent_mm),
            "wire_length_mm": self.wire_length_mm,
            "segments": self.segments,
            "bends": self.bends,
            "crossings": self.crossings,
            "short_segments": self.short_segments,
            "min_segment_mm": self.min_segment_mm,
            "collinear_pairs": self.collinear_pairs,
            "straight_ratio": self.straight_ratio,
            "sheet_utilisation": self.sheet_utilisation,
            "per_net": [
                {
                    "net": item.net,
                    "segments": item.segments,
                    "bends": item.bends,
                    "length_mm": item.length_mm,
                    "min_segment_mm": item.min_segment_mm,
                    "straight": item.straight,
                }
                for item in self.nets
            ],
        }


def _length(segment: Segment) -> float:
    (x1, y1), (x2, y2) = segment
    return math.hypot(x2 - x1, y2 - y1) * GRID_MM


def _horizontal(segment: Segment) -> bool:
    return abs(segment[0][1] - segment[1][1]) <= 1e-9


def _vertical(segment: Segment) -> bool:
    return abs(segment[0][0] - segment[1][0]) <= 1e-9


def _point_key(point: Point) -> tuple[float, float]:
    return (round(point[0], 6), round(point[1], 6))


def _net_segments(drawing: Drawing) -> list[tuple[str, Segment]]:
    segments: list[tuple[str, Segment]] = []
    for net, paths in drawing.wires.items():
        for path in paths:
            if len(path) != 2:
                continue
            segments.append((net, (path[0], path[1])))
    return segments


def _net_bends(segments: list[Segment]) -> int:
    directions: dict[tuple[float, float], set[str]] = defaultdict(set)
    for segment in segments:
        orientation = "h" if _horizontal(segment) else "v" if _vertical(segment) else "?"
        for point in segment:
            directions[_point_key(point)].add(orientation)
    # A tee is a junction, not a bend: the trunk stays straight and the branch
    # is perpendicular to it. Only a vertex with both directions counts.
    return sum(1 for value in directions.values() if value == {"h", "v"})


def _intersection(left: Segment, right: Segment) -> Point | None:
    lh, lv = _horizontal(left), _vertical(left)
    rh, rv = _horizontal(right), _vertical(right)
    if lh and rv:
        horizontal, vertical = left, right
    elif lv and rh:
        horizontal, vertical = right, left
    else:
        return None
    y = horizontal[0][1]
    x = vertical[0][0]
    hx0, hx1 = sorted((horizontal[0][0], horizontal[1][0]))
    vy0, vy1 = sorted((vertical[0][1], vertical[1][1]))
    if hx0 <= x <= hx1 and vy0 <= y <= vy1:
        return (x, y)
    return None


def _crossings(segments: list[tuple[str, Segment]]) -> int:
    points: set[tuple[float, float]] = set()
    for index, (left_net, left) in enumerate(segments):
        for right_net, right in segments[index + 1 :]:
            if left_net == right_net:
                continue
            point = _intersection(left, right)
            if point is not None:
                points.add(_point_key(point))
    return len(points)


def _collinear_pairs(segments: list[tuple[str, Segment]]) -> int:
    pairs = 0
    for index, (left_net, left) in enumerate(segments):
        for right_net, right in segments[index + 1 :]:
            if left_net == right_net:
                continue
            if _horizontal(left) and _horizontal(right):
                if abs(left[0][1] - right[0][1]) > 1e-9:
                    continue
                a0, a1 = sorted((left[0][0], left[1][0]))
                b0, b1 = sorted((right[0][0], right[1][0]))
            elif _vertical(left) and _vertical(right):
                if abs(left[0][0] - right[0][0]) > 1e-9:
                    continue
                a0, a1 = sorted((left[0][1], left[1][1]))
                b0, b1 = sorted((right[0][1], right[1][1]))
            else:
                continue
            gap = max(b0 - a1, a0 - b1, 0.0) * GRID_MM
            if gap < PARALLEL_CLEARANCE_MM - 1e-9:
                pairs += 1
    return pairs


def _extent(segments: list[tuple[str, Segment]]) -> tuple[float, float, float, float]:
    if not segments:
        return (0.0, 0.0, 0.0, 0.0)
    xs = [point[0] for _, segment in segments for point in segment]
    ys = [point[1] for _, segment in segments for point in segment]
    return (min(xs), min(ys), max(xs), max(ys))


def measure_drawing(drawing: Drawing) -> DrawingMetrics:
    """Measure per-net bends, segments, crossings and layout extent."""
    flat = _net_segments(drawing)
    by_net: dict[str, list[Segment]] = defaultdict(list)
    for net, segment in flat:
        by_net[net].append(segment)

    nets: list[NetGeometry] = []
    for net in sorted(by_net):
        segments = by_net[net]
        lengths = [_length(segment) for segment in segments]
        nets.append(
            NetGeometry(
                net=net,
                segments=len(segments),
                bends=_net_bends(segments),
                length_mm=round(sum(lengths), 4),
                min_segment_mm=round(min(lengths), 4) if lengths else 0.0,
                straight=len(segments) == 1,
            )
        )

    x0, y0, x1, y1 = _extent(flat)
    extent_width = (x1 - x0) * GRID_MM
    extent_height = (y1 - y0) * GRID_MM
    usable_width = SHEET_WIDTH_MM - 2 * SHEET_MARGIN_MM
    usable_height = SHEET_HEIGHT_MM - 2 * SHEET_MARGIN_MM
    all_lengths = [_length(segment) for _, segment in flat]
    signal_nets = len(nets)
    straight = sum(1 for item in nets if item.straight)
    return DrawingMetrics(
        layout_units=(
            round(drawing.bbox[2] - drawing.bbox[0], 4),
            round(drawing.bbox[3] - drawing.bbox[1], 4),
        ),
        extent_mm=(round(extent_width, 4), round(extent_height, 4)),
        wire_length_mm=round(sum(all_lengths), 4),
        segments=len(flat),
        bends=sum(item.bends for item in nets),
        crossings=_crossings(flat),
        short_segments=sum(1 for length in all_lengths if length < 2 * GRID_MM - 1e-9),
        min_segment_mm=round(min(all_lengths), 4) if all_lengths else 0.0,
        collinear_pairs=_collinear_pairs(flat),
        straight_ratio=round(straight / signal_nets, 4) if signal_nets else 0.0,
        sheet_utilisation=(
            round(extent_width * extent_height / (usable_width * usable_height), 4)
            if extent_width and extent_height
            else 0.0
        ),
        nets=tuple(nets),
    )


def format_metrics_table(metrics: DrawingMetrics) -> str:
    """Render the advisory metrics as a Markdown table for stage evidence."""
    lines = [
        "| metric | value |",
        "| --- | --- |",
        f"| layout units | {metrics.layout_units[0]:g} x {metrics.layout_units[1]:g} |",
        f"| wire extent mm | {metrics.extent_mm[0]:g} x {metrics.extent_mm[1]:g} |",
        f"| wire length mm | {metrics.wire_length_mm:g} |",
        f"| segments | {metrics.segments} |",
        f"| bends | {metrics.bends} |",
        f"| crossings | {metrics.crossings} |",
        f"| segments < 2 grid | {metrics.short_segments} |",
        f"| min segment mm | {metrics.min_segment_mm:g} |",
        f"| collinear different-net pairs | {metrics.collinear_pairs} |",
        f"| straight ratio | {metrics.straight_ratio:g} |",
        f"| sheet utilisation | {metrics.sheet_utilisation:g} |",
        "",
        "| net | segments | bends | length mm | min segment mm | straight |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    lines.extend(
        f"| {item.net} | {item.segments} | {item.bends} | {item.length_mm:g} | "
        f"{item.min_segment_mm:g} | {'yes' if item.straight else 'no'} |"
        for item in metrics.nets
    )
    return "\n".join(lines) + "\n"


__all__ = [
    "PARALLEL_CLEARANCE_MM",
    "DrawingMetrics",
    "NetGeometry",
    "format_metrics_table",
    "measure_drawing",
]
