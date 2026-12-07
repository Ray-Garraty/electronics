"""Quality metrics for schematic fixtures and the recorded baseline.

This module is test-only evidence. It measures defects that the Phase 3 gate
must later enforce; it is never imported by ``harness/`` and never decides a
stage transition on its own.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import TypeAlias

from harness.gates.connectivity import (
    _close,
    _lib_pins,
    _no_connect_positions,
    _on_segment,
    _placed_pins,
    _positions,
    _transform,
    _wires,
)
from harness.gates.sexpr import (
    Node,
    child_lists,
    child_value,
    first_child,
    head,
    parse,
    scalar,
)

Point: TypeAlias = tuple[float, float]
Box: TypeAlias = tuple[float, float, float, float]

GRID_MM = 1.27
TOLERANCE_MM = 0.001
MIN_TEXT_MM = 1.0
_TEXT_TAG_RE = re.compile(r"<text\b[^>]*>", re.DOTALL)
_ATTR_RE = re.compile(r'([\w:-]+)="([^"]*)"')
_SIZE_RE = re.compile(r"-?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_VIEWBOX_RE = re.compile(r'<svg\b[^>]*\bviewBox="([^"]*)"', re.DOTALL)
_PAPER_SIZES = {
    "A0": (1189.0, 841.0),
    "A1": (841.0, 594.0),
    "A2": (594.0, 420.0),
    "A3": (420.0, 297.0),
    "A4": (297.0, 210.0),
    "A5": (210.0, 148.0),
    "LETTER": (279.4, 215.9),
    "LEGAL": (355.6, 215.9),
    "USLETTER": (279.4, 215.9),
    "USLEGAL": (355.6, 215.9),
}
_DEFAULT_PAPER = (297.0, 210.0)


@dataclass(frozen=True)
class WireMetrics:
    segments: int
    total_length_mm: float
    crossings: int
    diagonal: int
    grid_violations: int
    dangling_ends: int
    through_bodies: int


@dataclass(frozen=True)
class LabelMetrics:
    count: int
    overlaps: int
    off_sheet: int
    stacked: int


@dataclass(frozen=True)
class JunctionMetrics:
    count: int
    bad: int
    missing: int


@dataclass(frozen=True)
class SchematicMetrics:
    paper_mm: tuple[float, float]
    wires: WireMetrics
    labels: LabelMetrics
    junctions: JunctionMetrics


@dataclass(frozen=True)
class SvgMetrics:
    text_elements: int
    text_length_attributes: int
    length_adjust_attributes: int
    hidden_text: int
    stroked_text_groups: int
    font_size_min: float | None
    text_below_minimum: int
    sans_serif: bool
    has_title: bool
    has_desc: bool
    has_metadata: bool
    viewbox: tuple[float, float, float, float] | None


@dataclass(frozen=True)
class _Label:
    text: str
    point: Point
    angle: float
    justify: str
    kind: str

    def box(self) -> Box:
        width = max(GRID_MM, len(self.text) * GRID_MM * 0.8)
        x, y = self.point
        positive = self.justify != "right" if self.kind == "label" else self.angle in (0.0, 90.0)
        if self.angle in (0.0, 180.0):
            low, high = y - 1.10, y + 0.71
            if positive:
                return (x, low, x + width, high)
            return (x - width, low, x, high)
        low, high = x - 1.10, x + 0.71
        if positive:
            return (low, y - width, high, y)
        return (low, y, high, y + width)


def measure_schematic(text: str) -> SchematicMetrics:
    root = parse(text)
    lib_symbols = first_child(root, "lib_symbols")
    pins: list[Point] = []
    bodies: list[Box] = []
    if lib_symbols is not None:
        pins = list(_placed_pins(root, _lib_pins(lib_symbols)).values())
        bodies = _placed_body_boxes(root, lib_symbols)
    wires = _wires(root)
    junctions = _positions(root, "junction")
    no_connects = _no_connect_positions(root)
    labels = _labels(root)
    paper = _paper_size(root)
    return SchematicMetrics(
        paper_mm=paper,
        wires=_wire_metrics(wires, pins, labels, junctions, no_connects, bodies),
        labels=_label_metrics(labels, paper),
        junctions=_junction_metrics(wires, junctions),
    )


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _paper_size(root: Node) -> tuple[float, float]:
    paper = first_child(root, "paper")
    if paper is None:
        return _DEFAULT_PAPER
    name = (scalar(paper, 1) or "").upper()
    if name in _PAPER_SIZES:
        return _PAPER_SIZES[name]
    if name == "USER":
        width = _number(scalar(paper, 2))
        height = _number(scalar(paper, 3))
        if width is not None and height is not None:
            return (width, height)
    return _DEFAULT_PAPER


def _labels(root: Node) -> list[_Label]:
    records: list[_Label] = []
    for name in ("label", "global_label"):
        for node in child_lists(root, name):
            at = first_child(node, "at")
            if at is None:
                continue
            x = _number(scalar(at, 1))
            y = _number(scalar(at, 2))
            if x is None or y is None:
                continue
            angle = _number(scalar(at, 3) or "0") or 0.0
            justify_node = first_child(node, "effects")
            justify = "left"
            if justify_node is not None:
                justify_child = first_child(justify_node, "justify")
                if justify_child is not None:
                    justify = (scalar(justify_child, 1) or "left").lower()
            records.append(_Label(scalar(node, 1) or "", (x, y), angle, justify, name))
    return records


def _wire_metrics(
    wires: list[tuple[Point, Point]],
    pins: list[Point],
    labels: list[_Label],
    junctions: list[Point],
    no_connects: list[Point],
    bodies: list[Box],
) -> WireMetrics:
    return WireMetrics(
        segments=len(wires),
        total_length_mm=round(sum(_length(start, end) for start, end in wires), 4),
        crossings=_crossings(wires),
        diagonal=sum(1 for start, end in wires if _is_diagonal(start, end)),
        grid_violations=_grid_violations(wires, junctions),
        dangling_ends=_dangling_ends(wires, pins, labels, junctions, no_connects),
        through_bodies=_through_bodies(wires, bodies),
    )


def _label_metrics(labels: list[_Label], paper: tuple[float, float]) -> LabelMetrics:
    boxes = [label.box() for label in labels]
    overlaps = 0
    for index, left in enumerate(boxes):
        for right in boxes[index + 1 :]:
            if _boxes_overlap(left, right):
                overlaps += 1
    width, height = paper
    off_sheet = sum(
        1
        for x, y in (label.point for label in labels)
        if x < -TOLERANCE_MM
        or y < -TOLERANCE_MM
        or x > width + TOLERANCE_MM
        or y > height + TOLERANCE_MM
    )
    groups: dict[tuple[int, int], int] = {}
    for label in labels:
        key = _point_key(label.point)
        groups[key] = groups.get(key, 0) + 1
    stacked = sum(count - 1 for count in groups.values() if count > 1)
    return LabelMetrics(count=len(labels), overlaps=overlaps, off_sheet=off_sheet, stacked=stacked)


def _junction_metrics(wires: list[tuple[Point, Point]], junctions: list[Point]) -> JunctionMetrics:
    bad = sum(
        1
        for junction in junctions
        if not any(_on_segment(junction, start, end) for start, end in wires)
    )
    t_nodes = _t_nodes(wires)
    missing = sum(1 for node in t_nodes if not any(_close(node, dot) for dot in junctions))
    return JunctionMetrics(count=len(junctions), bad=bad, missing=missing)


def _t_nodes(wires: list[tuple[Point, Point]]) -> list[Point]:
    nodes: dict[tuple[int, int], Point] = {}
    for index, (start, end) in enumerate(wires):
        for point in (start, end):
            for other_index, (other_start, other_end) in enumerate(wires):
                if index == other_index:
                    continue
                if _close(point, other_start) or _close(point, other_end):
                    continue
                if _on_segment(point, other_start, other_end):
                    nodes[_point_key(point)] = point
    return list(nodes.values())


def _length(start: Point, end: Point) -> float:
    return math.hypot(end[0] - start[0], end[1] - start[1])


def _is_diagonal(start: Point, end: Point) -> bool:
    return not (_near(start[0], end[0]) or _near(start[1], end[1]))


def _near(left: float, right: float) -> bool:
    return abs(left - right) <= TOLERANCE_MM


def _grid_violations(wires: list[tuple[Point, Point]], junctions: list[Point]) -> int:
    points = [point for segment in wires for point in segment] + junctions
    return sum(1 for x, y in points if not (_on_grid(x) and _on_grid(y)))


def _on_grid(value: float) -> bool:
    return abs(value / GRID_MM - round(value / GRID_MM)) * GRID_MM <= TOLERANCE_MM


def _dangling_ends(
    wires: list[tuple[Point, Point]],
    pins: list[Point],
    labels: list[_Label],
    junctions: list[Point],
    no_connects: list[Point],
) -> int:
    anchors = [*pins, *(label.point for label in labels), *junctions, *no_connects]
    dangling = 0
    for index, (start, end) in enumerate(wires):
        for point in (start, end):
            if any(_close(point, anchor) for anchor in anchors):
                continue
            if _touches_other_wire(index, point, wires):
                continue
            dangling += 1
    return dangling


def _touches_other_wire(index: int, point: Point, wires: list[tuple[Point, Point]]) -> bool:
    for other_index, (start, end) in enumerate(wires):
        if other_index == index:
            continue
        if _on_segment(point, start, end):
            return True
    return False


def _crossings(wires: list[tuple[Point, Point]]) -> int:
    crossings = 0
    for index, (first_start, first_end) in enumerate(wires):
        for second_start, second_end in wires[index + 1 :]:
            if _segments_cross(first_start, first_end, second_start, second_end):
                crossings += 1
    return crossings


def _segments_cross(a: Point, b: Point, c: Point, d: Point) -> bool:
    if _share_endpoint(a, b, c, d):
        return False
    first = _orientation(a, b, c) * _orientation(a, b, d)
    second = _orientation(c, d, a) * _orientation(c, d, b)
    return first < 0 and second < 0


def _share_endpoint(a: Point, b: Point, c: Point, d: Point) -> bool:
    return any(_close(left, right) for left in (a, b) for right in (c, d))


def _orientation(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _boxes_overlap(left: Box, right: Box) -> bool:
    return (
        left[0] < right[2] - TOLERANCE_MM
        and right[0] < left[2] - TOLERANCE_MM
        and left[1] < right[3] - TOLERANCE_MM
        and right[1] < left[3] - TOLERANCE_MM
    )


def _point_key(point: Point) -> tuple[int, int]:
    return (round(point[0] / TOLERANCE_MM), round(point[1] / TOLERANCE_MM))


def _shape_box(node: Node) -> Box | None:
    kind = head(node)
    if kind == "rectangle":
        start = first_child(node, "start")
        end = first_child(node, "end")
        if start is None or end is None:
            return None
        x1 = _number(scalar(start, 1))
        y1 = _number(scalar(start, 2))
        x2 = _number(scalar(end, 1))
        y2 = _number(scalar(end, 2))
        if None in (x1, y1, x2, y2):
            return None
        return _bbox([(x1, y1), (x2, y2)])
    if kind in {"polyline", "polygon"}:
        points = first_child(node, "pts")
        if points is None:
            return None
        coords = [
            (x, y)
            for xy in child_lists(points, "xy")
            if (x := _number(scalar(xy, 1))) is not None
            and (y := _number(scalar(xy, 2))) is not None
        ]
        return _bbox(coords) if coords else None
    if kind == "circle":
        center = first_child(node, "center")
        radius = _number(child_value(node, "radius"))
        if center is None or radius is None:
            return None
        x = _number(scalar(center, 1))
        y = _number(scalar(center, 2))
        if x is None or y is None:
            return None
        return (x - radius, y - radius, x + radius, y + radius)
    if kind == "arc":
        coords = [
            (x, y)
            for name in ("start", "mid", "end")
            if (point := first_child(node, name)) is not None
            and (x := _number(scalar(point, 1))) is not None
            and (y := _number(scalar(point, 2))) is not None
        ]
        return _bbox(coords) if coords else None
    return None


def _bbox(points: list[Point]) -> Box:
    return (
        min(point[0] for point in points),
        min(point[1] for point in points),
        max(point[0] for point in points),
        max(point[1] for point in points),
    )


def _lib_body_boxes(lib_symbols: Node) -> dict[str, list[Box]]:
    boxes: dict[str, list[Box]] = {}
    for symbol in child_lists(lib_symbols, "symbol"):
        name = scalar(symbol)
        if not name:
            continue
        shapes: list[Box] = []
        for sub in child_lists(symbol, "symbol"):
            for child in sub[1:]:
                shape = _shape_box(child)
                if shape is not None:
                    shapes.append(shape)
        boxes[name] = shapes
    return boxes


def _placed_body_boxes(root: Node, lib_symbols: Node) -> list[Box]:
    library = _lib_body_boxes(lib_symbols)
    boxes: list[Box] = []
    for symbol in child_lists(root, "symbol"):
        lib_id = child_value(symbol, "lib_id")
        at = first_child(symbol, "at")
        if not lib_id or at is None:
            continue
        placed_x = _number(scalar(at, 1))
        placed_y = _number(scalar(at, 2))
        if placed_x is None or placed_y is None:
            continue
        angle = int(_number(scalar(at, 3) or "0") or 0)
        mirror_node = first_child(symbol, "mirror")
        mirror = scalar(mirror_node, 1) if mirror_node is not None else None
        for x_min, y_min, x_max, y_max in library.get(lib_id, []):
            corners = [
                _transform(lx, ly, angle, mirror)
                for lx, ly in ((x_min, y_min), (x_max, y_min), (x_max, y_max), (x_min, y_max))
            ]
            boxes.append(_bbox([(placed_x + dx, placed_y + dy) for dx, dy in corners]))
    return boxes


def _through_bodies(wires: list[tuple[Point, Point]], bodies: list[Box]) -> int:
    return sum(
        1 for start, end in wires if any(_segment_enters_box(start, end, box) for box in bodies)
    )


def _segment_enters_box(start: Point, end: Point, box: Box) -> bool:
    x_min, y_min, x_max, y_max = box
    if x_max - x_min <= 2 * TOLERANCE_MM or y_max - y_min <= 2 * TOLERANCE_MM:
        return False
    x_min += TOLERANCE_MM
    y_min += TOLERANCE_MM
    x_max -= TOLERANCE_MM
    y_max -= TOLERANCE_MM
    delta_x = end[0] - start[0]
    delta_y = end[1] - start[1]
    lower, upper = 0.0, 1.0
    for denominator, numerator in (
        (-delta_x, start[0] - x_min),
        (delta_x, x_max - start[0]),
        (-delta_y, start[1] - y_min),
        (delta_y, y_max - start[1]),
    ):
        if denominator == 0:
            if numerator < 0:
                return False
            continue
        ratio = numerator / denominator
        if denominator < 0:
            if ratio > upper:
                return False
            lower = max(lower, ratio)
        else:
            if ratio < lower:
                return False
            upper = min(upper, ratio)
    return lower < upper


def measure_svg(text: str) -> SvgMetrics:
    text_tags = _TEXT_TAG_RE.findall(text)
    attributes = [dict(_ATTR_RE.findall(tag)) for tag in text_tags]
    sizes = [_number(attrs.get("font-size")) for attrs in attributes if "font-size" in attrs]
    numeric_sizes = [size for size in sizes if size is not None]
    viewbox_match = _VIEWBOX_RE.search(text)
    viewbox = None
    if viewbox_match is not None:
        numbers = [float(value) for value in _SIZE_RE.findall(viewbox_match.group(1))]
        if len(numbers) == 4:
            viewbox = (numbers[0], numbers[1], numbers[2], numbers[3])
    return SvgMetrics(
        text_elements=len(text_tags),
        text_length_attributes=len(re.findall(r'\btextLength="', text)),
        length_adjust_attributes=len(re.findall(r'\blengthAdjust="', text)),
        hidden_text=sum(
            1
            for attrs in attributes
            if attrs.get("opacity") == "0"
            or attrs.get("visibility") == "hidden"
            or attrs.get("display") == "none"
        ),
        stroked_text_groups=text.count('class="stroked-text"'),
        font_size_min=min(numeric_sizes) if numeric_sizes else None,
        text_below_minimum=sum(1 for size in numeric_sizes if size < MIN_TEXT_MM),
        sans_serif=_uses_sans_serif(text),
        has_title="<title>" in text,
        has_desc="<desc>" in text,
        has_metadata="<metadata>" in text,
        viewbox=viewbox,
    )


def _uses_sans_serif(text: str) -> bool:
    return "font-family:sans-serif" in text or 'font-family="sans-serif"' in text


__all__ = [
    "GRID_MM",
    "MIN_TEXT_MM",
    "JunctionMetrics",
    "LabelMetrics",
    "SchematicMetrics",
    "SvgMetrics",
    "WireMetrics",
    "measure_schematic",
    "measure_svg",
]
