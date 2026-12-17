"""Quality metrics for schematic fixtures and the recorded baseline.

This module is test-only evidence. It measures defects that the Phase 3 gate
must later enforce; it is never imported by ``harness/`` and never decides a
stage transition on its own.
"""

from __future__ import annotations

import itertools
import math
import re
from collections.abc import Callable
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
class VisualAudit:
    """Frozen visual-defect evidence for the fidelity plan.

    The fields are measured, not asserted: ``audit_svg`` fills the SVG half and
    ``audit_schematic`` fills the schematic half. A zero tolerance test compares
    them with the values frozen in the plan.
    """

    duplicate_text: int = 0
    duplicate_paths: int = 0
    zero_length_paths: int = 0
    text_text_overlaps: int = 0
    text_wire_overlaps: int = 0
    text_body_overlaps: int = 0
    text_overlaps: int = 0
    part_overlaps: int = 0
    crossings: int = 0
    wirelength_mm: float = 0.0
    degree3_nodes: int = 0
    junction_dots: int = 0
    missing_junction_dots: int = 0
    visible_pin_numbers: int = 0
    missing_pin_numbers: int = 0
    lead_gap_mm: float | None = None
    single_occurrence_labels: int = 0
    semantic_pins: int = 0
    semantic_ports: int = 0
    semantic_bodies: int = 0
    rotated_text: int = 0
    font_sizes: tuple[float, ...] = ()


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


def audit_svg(text: str) -> VisualAudit:
    """Measure the SVG-only visual defects frozen by the fidelity plan."""
    text_keys: dict[tuple[object, ...], int] = {}
    path_keys: dict[tuple[object, ...], int] = {}
    zero_length = 0
    circles: list[tuple[float, float, float]] = []
    class_counts: dict[str, int] = {}
    font_sizes: set[float] = set()
    unique_texts: dict[tuple[object, ...], tuple[Point, float, str, str]] = {}
    rotated = 0

    for match in re.finditer(r"<text\b([^>]*)>(.*?)</text>", text, re.DOTALL):
        attributes = dict(_ATTR_RE.findall(match.group(1)))
        content = re.sub(r"<[^>]+>", "", match.group(2)).strip()
        key = (tuple(sorted(attributes.items())), content)
        text_keys[key] = text_keys.get(key, 0) + 1
        unique_texts.setdefault(
            key,
            (
                (_number(attributes.get("x")) or 0.0, _number(attributes.get("y")) or 0.0),
                _number(attributes.get("font-size")) or 1.27,
                attributes.get("text-anchor") or "start",
                content,
            ),
        )
        font_sizes.add(round(_number(attributes.get("font-size")) or 1.27, 6))

    for match in re.finditer(r"<path\b([^>]*)>", text):
        attributes = dict(_ATTR_RE.findall(match.group(1)))
        key = tuple(sorted(attributes.items()))
        path_keys[key] = path_keys.get(key, 0) + 1
        if _path_is_zero_length(attributes.get("d") or ""):
            zero_length += 1

    circle_classes: dict[int, set[str]] = {}
    for match in re.finditer(r"<circle\b([^>]*)>", text):
        attributes = dict(_ATTR_RE.findall(match.group(1)))
        circle_classes[len(circles)] = set((attributes.get("class") or "").split())
        circles.append(
            (
                _number(attributes.get("cx")) or 0.0,
                _number(attributes.get("cy")) or 0.0,
                _number(attributes.get("r")) or 0.0,
            )
        )

    for match in re.finditer(r"<[A-Za-z]+\b[^>]*\bclass=\"([^\"]*)\"", text):
        for name in match.group(1).split():
            class_counts[name] = class_counts.get(name, 0) + 1

    rotated = _rotated_text_count(text)
    duplicate_text = sum(count - 1 for count in text_keys.values() if count > 1)
    duplicate_paths = sum(count - 1 for count in path_keys.values() if count > 1)
    junction_dots = sum(
        1
        for index, (cx, cy, radius) in enumerate(circles)
        if radius <= 0.9
        and not (circle_classes.get(index, set()) & {"pin", "port"})
        and (
            "dot" in circle_classes.get(index, set())
            or not _has_concentric_circle(cx, cy, radius, circles)
        )
    )
    boxes = [
        _svg_text_box(point, size, anchor, content)
        for point, size, anchor, content in unique_texts.values()
    ]
    text_text = sum(
        1
        for index, left in enumerate(boxes)
        for right in boxes[index + 1 :]
        if _boxes_overlap(left, right)
    )
    return VisualAudit(
        duplicate_text=duplicate_text,
        duplicate_paths=duplicate_paths,
        zero_length_paths=zero_length,
        text_text_overlaps=text_text,
        junction_dots=junction_dots,
        semantic_pins=class_counts.get("pin", 0),
        semantic_ports=class_counts.get("port", 0),
        semantic_bodies=class_counts.get("body", 0),
        rotated_text=rotated,
        font_sizes=tuple(sorted(font_sizes)),
    )


def _rotated_text_count(text: str) -> int:
    rotated = 0
    stack = [False]
    for match in re.finditer(r"<g\b([^>]*)>|</g>|<text\b([^>]*)>", text):
        if match.group(0) == "</g>":
            if len(stack) > 1:
                stack.pop()
        elif match.group(2) is not None:
            if stack[-1] or _has_nonzero_rotation(match.group(2)):
                rotated += 1
        else:
            attributes = dict(_ATTR_RE.findall(match.group(1)))
            parent = stack[-1]
            stack.append(parent or _has_nonzero_rotation(attributes.get("transform") or ""))
    return rotated


def audit_schematic(text: str) -> VisualAudit:
    """Measure the schematic-only visual defects frozen by the fidelity plan."""
    root = parse(text)
    lib_symbols = first_child(root, "lib_symbols")
    pins: dict[tuple[str, str], Point] = {}
    if lib_symbols is not None:
        pins = _placed_pins(root, _lib_pins(lib_symbols))
    wires = _wires(root)
    junctions = _positions(root, "junction")
    nodes = _degree3_nodes(wires, pins)
    labels = _labels(root)
    counts: dict[str, int] = {}
    for label in labels:
        counts[label.text] = counts.get(label.text, 0) + 1
    single_labels = sum(1 for count in counts.values() if count == 1)
    visible, missing = _pin_number_visibility(root, lib_symbols)
    lead_gap = _capacitor_lead_gap(lib_symbols)
    overlaps = _schematic_overlaps(text)

    return VisualAudit(
        text_overlaps=overlaps["text_overlaps"],
        part_overlaps=overlaps["part_overlaps"],
        crossings=overlaps["crossings"],
        wirelength_mm=overlaps["wirelength"],
        degree3_nodes=len(nodes),
        junction_dots=len(junctions),
        missing_junction_dots=sum(
            1 for node in nodes if not any(_close(node, dot) for dot in junctions)
        ),
        visible_pin_numbers=visible,
        missing_pin_numbers=missing,
        lead_gap_mm=lead_gap,
        single_occurrence_labels=single_labels,
    )


def _has_nonzero_rotation(transform: str) -> bool:
    for match in re.finditer(r"rotate\(\s*(-?\d+(?:\.\d*)?)", transform):
        angle = float(match.group(1)) % 360.0
        if not (_near(angle, 0.0) or _near(angle, 360.0)):
            return True
    return False


def _path_is_zero_length(path_data: str) -> bool:
    coords = [
        (float(x), float(y))
        for x, y in re.findall(
            r"(-?\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)\s*,?\s*(-?\d+(?:\.\d*)?(?:[eE][+-]?\d+)?)",
            path_data,
        )
    ]
    if len(coords) < 2:
        return False
    first = coords[0]
    return all(_near(x, first[0]) and _near(y, first[1]) for x, y in coords[1:])


def _has_concentric_circle(
    cx: float, cy: float, radius: float, circles: list[tuple[float, float, float]]
) -> bool:
    return any(
        other_radius > radius + TOLERANCE_MM and _near(cx, other_cx) and _near(cy, other_cy)
        for other_cx, other_cy, other_radius in circles
    )


def _svg_text_box(point: Point, size: float, anchor: str, content: str) -> Box:
    width = max(size, len(content) * size * 0.6)
    x, y = point
    if anchor == "middle":
        x1, x2 = x - width / 2, x + width / 2
    elif anchor == "end":
        x1, x2 = x - width, x
    else:
        x1, x2 = x, x + width
    return (x1, y - size * 0.78, x2, y + size * 0.22)


def _degree3_nodes(
    wires: list[tuple[Point, Point]], pins: dict[tuple[str, str], Point]
) -> list[Point]:
    points: dict[tuple[int, int], Point] = {}
    for start, end in wires:
        for point in (start, end):
            points[_point_key(point)] = point
    for point in pins.values():
        points[_point_key(point)] = point
    nodes: list[Point] = []
    for point in points.values():
        degree = sum(1 for start, end in wires if _close(point, start) or _close(point, end))
        degree += (
            sum(
                1
                for start, end in wires
                if _on_segment(point, start, end)
                and not (_close(point, start) or _close(point, end))
            )
            * 2
        )
        degree += sum(1 for position in pins.values() if _close(point, position))
        if degree >= 3:
            nodes.append(point)
    return nodes


_VISIBLE_KINDS = (
    "TLC",
    "LM",
    "OPAMP",
    "AMPLIFIER",
    "ADS",
    "ADC",
    "REF",
    "REGULATOR",
    "CONN",
    "BNC",
    "COAX",
    "BANANA",
    "HEADER",
    "JACK",
)


def _pin_number_visibility(root: Node, lib_symbols: Node | None) -> tuple[int, int]:
    if lib_symbols is None:
        return (0, 0)
    hidden: dict[str, bool] = {}
    for symbol in child_lists(lib_symbols, "symbol"):
        name = scalar(symbol, 1) or ""
        text = " ".join(str(part) for part in symbol)
        hidden[name] = "pin_numbers" in text and "hide" in text
    visible = 0
    missing = 0
    for symbol in child_lists(root, "symbol"):
        lib_id = child_value(symbol, "lib_id")
        if not lib_id:
            continue
        name = lib_id.rsplit(":", 1)[-1].upper()
        if not any(name.startswith(prefix) for prefix in _VISIBLE_KINDS):
            continue
        if hidden.get(lib_id, False):
            missing += 1
        else:
            visible += 1
    return (visible, missing)


def _capacitor_lead_gap(lib_symbols: Node | None) -> float | None:
    if lib_symbols is None:
        return None
    for symbol in child_lists(lib_symbols, "symbol"):
        name = (scalar(symbol, 1) or "").rsplit(":", 1)[-1].upper()
        if name not in {"C", "CP"} and not name.startswith(("C_", "CP_")):
            continue
        segments: list[tuple[Point, Point]] = []
        inner_ends: list[Point] = []
        for sub in child_lists(symbol, "symbol"):
            for child in sub[1:]:
                segments.extend(_shape_segments(child))
            for pin in child_lists(sub, "pin"):
                at = first_child(pin, "at")
                length = _number(child_value(pin, "length"))
                if at is None or length is None:
                    continue
                x = _number(scalar(at, 1))
                y = _number(scalar(at, 2))
                angle = _number(scalar(at, 3) or "0") or 0.0
                if x is None or y is None:
                    continue
                inner_ends.append(
                    (
                        x + length * math.cos(math.radians(angle)),
                        y + length * math.sin(math.radians(angle)),
                    )
                )
        gaps = [
            _point_segment_distance(end, start, finish)
            for end in inner_ends
            for start, finish in segments
        ]
        if gaps:
            return round(min(gaps), 4)
    return None


def _shape_segments(node: Node) -> list[tuple[Point, Point]]:
    kind = head(node)
    if kind in {"polyline", "polygon"}:
        points = first_child(node, "pts")
        if points is None:
            return []
        coords = [
            (x, y)
            for xy in child_lists(points, "xy")
            if (x := _number(scalar(xy, 1))) is not None
            and (y := _number(scalar(xy, 2))) is not None
        ]
        return list(itertools.pairwise(coords))
    if kind == "rectangle":
        start = first_child(node, "start")
        end = first_child(node, "end")
        if start is None or end is None:
            return []
        x1 = _number(scalar(start, 1))
        y1 = _number(scalar(start, 2))
        x2 = _number(scalar(end, 1))
        y2 = _number(scalar(end, 2))
        if None in (x1, y1, x2, y2):
            return []
        return [
            ((x1, y1), (x2, y1)),
            ((x2, y1), (x2, y2)),
            ((x2, y2), (x1, y2)),
            ((x1, y2), (x1, y1)),
        ]
    return []


def _point_segment_distance(point: Point, start: Point, end: Point) -> float:
    delta_x = end[0] - start[0]
    delta_y = end[1] - start[1]
    length_squared = delta_x * delta_x + delta_y * delta_y
    if length_squared == 0:
        return math.hypot(point[0] - start[0], point[1] - start[1])
    ratio = ((point[0] - start[0]) * delta_x + (point[1] - start[1]) * delta_y) / length_squared
    ratio = max(0.0, min(1.0, ratio))
    closest = (start[0] + ratio * delta_x, start[1] + ratio * delta_y)
    return math.hypot(point[0] - closest[0], point[1] - closest[1])


# The overlap and wire scores below are adapted from ``schematizer.quality``
# (MIT License, Copyright (c) Dave Vandenbout). They stay test-only because
# schematizer is no longer a project dependency, and keep the frozen visual
# baseline measurable without it.

_QUALITY_CHAR_W = 0.95
_QUALITY_CHAR_H = 1.25
_QUALITY_FONT_SIZE = 1.27
_QUALITY_LABEL_H = 2.0
_QUALITY_LABEL_END = 2.0
_QUALITY_TOUCH = 0.1
_QUALITY_WIRE_RE = re.compile(
    r"\(wire\s*\(pts\s*\(xy\s+([-\d.]+)\s+([-\d.]+)\)\s*\(xy\s+([-\d.]+)\s+([-\d.]+)\)"
)
_QUALITY_JUNCTION_RE = re.compile(r"\(junction\s*\(at\s+([-\d.]+)\s+([-\d.]+)")


def _quality_wires(text: str) -> list[tuple[Point, Point]]:
    return [
        ((round(float(x1), 2), round(float(y1), 2)), (round(float(x2), 2), round(float(y2), 2)))
        for x1, y1, x2, y2 in _QUALITY_WIRE_RE.findall(text)
    ]


def _quality_crossings(segments: list[tuple[Point, Point]], junctions: set[Point]) -> int:
    horizontal = [(min(a[0], b[0]), max(a[0], b[0]), a[1]) for a, b in segments if a[1] == b[1]]
    vertical = [(min(a[1], b[1]), max(a[1], b[1]), a[0]) for a, b in segments if a[0] == b[0]]
    return sum(
        1
        for x1, x2, y in horizontal
        for y1, y2, x in vertical
        if x1 < x < x2 and y1 < y < y2 and (x, y) not in junctions
    )


def _quality_wire_score(text: str) -> dict[str, float]:
    segments = [segment for segment in _quality_wires(text) if segment[0] != segment[1]]
    junctions = {
        (round(float(x), 2), round(float(y), 2)) for x, y in _QUALITY_JUNCTION_RE.findall(text)
    }
    return {
        "crossings": _quality_crossings(segments, junctions),
        "wirelength": round(sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in segments), 2),
    }


def _quality_number(node: Node, index: int) -> float | None:
    value = scalar(node, index)
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _quality_graphic_points(item: Node) -> list[Point]:
    kind = head(item)
    if kind in ("polyline", "bezier"):
        coords = first_child(item, "pts")
        if coords is None:
            return []
        return [
            (x, y)
            for xy in child_lists(coords, "xy")
            if (x := _quality_number(xy, 1)) is not None
            and (y := _quality_number(xy, 2)) is not None
        ]
    if kind in ("rectangle", "arc"):
        points: list[Point] = []
        for name in ("start", "mid", "end"):
            at = first_child(item, name)
            if at is None:
                continue
            x = _quality_number(at, 1)
            y = _quality_number(at, 2)
            if x is not None and y is not None:
                points.append((x, y))
        return points
    if kind == "circle":
        center = first_child(item, "center")
        radius_node = first_child(item, "radius")
        radius = _quality_number(radius_node, 1) if radius_node is not None else None
        if center is None or radius is None:
            return []
        x = _quality_number(center, 1)
        y = _quality_number(center, 2)
        if x is None or y is None:
            return []
        return [(x - radius, y - radius), (x + radius, y + radius)]
    return []


def _quality_pin_points(item: Node, show_names: bool) -> list[Point]:
    at = first_child(item, "at")
    length_node = first_child(item, "length")
    length = _quality_number(length_node, 1) if length_node is not None else None
    if at is None or length is None:
        return []
    x = _quality_number(at, 1)
    y = _quality_number(at, 2)
    angle = _quality_number(at, 3)
    if x is None or y is None or angle is None:
        return []
    dx, dy = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[int(angle) % 360]
    points = [(x, y), (x + dx * length, y + dy * length)]
    name = first_child(item, "name")
    if show_names and name is not None and scalar(name, 1) not in (None, "~"):
        pad_x, pad_y = dy * _QUALITY_FONT_SIZE, dx * _QUALITY_FONT_SIZE
        points.extend([(x + pad_x, y + pad_y), (x - pad_x, y - pad_y)])
    return points


def _quality_symbol_points(lib_symbol: Node, unit: int) -> list[Point]:
    pin_names = first_child(lib_symbol, "pin_names")
    show_names = not (
        pin_names is not None and ("hide" in pin_names or first_child(pin_names, "hide"))
    )
    points: list[Point] = []
    for sub in child_lists(lib_symbol, "symbol"):
        name = scalar(sub, 1) or ""
        parts = name.rsplit("_", 2)
        if len(parts) < 3 or parts[-2] not in ("0", str(unit)):
            continue
        for item in sub[1:]:
            kind = head(item)
            if kind == "pin":
                points.extend(_quality_pin_points(item, show_names))
            else:
                points.extend(_quality_graphic_points(item))
    return points


def _quality_instance_map(symbol: Node) -> Callable[[float, float], Point]:
    at = first_child(symbol, "at")
    if at is None:
        raise ValueError("symbol has no at")
    ox = _quality_number(at, 1) or 0.0
    oy = _quality_number(at, 2) or 0.0
    angle = int(_quality_number(at, 3) or 0.0)
    mirror_node = first_child(symbol, "mirror")
    mirror = scalar(mirror_node, 1) if mirror_node is not None else None
    cos, sin = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}[angle % 360]

    def to_sheet(x: float, y: float) -> Point:
        y = -y
        x, y = x * cos + y * sin, -x * sin + y * cos
        if mirror == "x":
            y = -y
        elif mirror == "y":
            x = -x
        return ox + x, oy + y

    return to_sheet


def _quality_field_box(symbol: Node, field: Node, to_sheet: Callable[[float, float], Point]) -> Box:
    at = first_child(field, "at")
    if at is None:
        return (0.0, 0.0, 0.0, 0.0)
    x = _quality_number(at, 1) or 0.0
    y = _quality_number(at, 2) or 0.0
    angle = _quality_number(at, 3) or 0.0
    symbol_at = first_child(symbol, "at")
    symbol_angle = _quality_number(symbol_at, 3) or 0.0 if symbol_at is not None else 0.0
    text = scalar(field, 2) or ""
    width = len(text) * _QUALITY_FONT_SIZE * _QUALITY_CHAR_W
    height = _QUALITY_FONT_SIZE * _QUALITY_CHAR_H
    effects = first_child(field, "effects")
    justify_node = first_child(effects, "justify") if effects is not None else None
    justify = None
    if justify_node is not None:
        justify = next((value for value in justify_node[1:] if value in ("left", "right")), None)
    if (angle + symbol_angle) % 180:
        return x - height / 2, y - width / 2, x + height / 2, y + width / 2
    origin = to_sheet(0.0, 0.0)
    tip = to_sheet(1.0, 0.0) if angle % 180 == 0 else to_sheet(0.0, 1.0)
    reversed_ = tip[0] < origin[0]
    if justify is not None and reversed_:
        justify = "left" if justify == "right" else "right"
    if justify == "left":
        return x, y - height / 2, x + width, y + height / 2
    if justify == "right":
        return x - width, y - height / 2, x, y + height / 2
    return x - width / 2, y - height / 2, x + width / 2, y + height / 2


def _quality_label_box(label: Node) -> Box:
    at = first_child(label, "at")
    if at is None:
        return (0.0, 0.0, 0.0, 0.0)
    x = _quality_number(at, 1) or 0.0
    y = _quality_number(at, 2) or 0.0
    angle = int(_quality_number(at, 3) or 0.0)
    length = len(scalar(label, 1) or "") * _QUALITY_FONT_SIZE * _QUALITY_CHAR_W + _QUALITY_LABEL_END
    half = _QUALITY_LABEL_H / 2
    return {
        0: (x, y - half, x + length, y + half),
        180: (x - length, y - half, x, y + half),
        90: (x - half, y - length, x + half, y),
        270: (x - half, y, x + half, y + length),
    }[angle % 360]


def _quality_overlap(left: Box, right: Box) -> bool:
    return (
        left[0] + _QUALITY_TOUCH < right[2]
        and right[0] + _QUALITY_TOUCH < left[2]
        and left[1] + _QUALITY_TOUCH < right[3]
        and right[1] + _QUALITY_TOUCH < left[3]
    )


def _quality_crosses(box: Box, wire: Box) -> bool:
    return (
        wire[0] < box[2] - _QUALITY_TOUCH
        and box[0] + _QUALITY_TOUCH < wire[2] + _QUALITY_TOUCH * 2
        and wire[1] < box[3] - _QUALITY_TOUCH
        and box[1] + _QUALITY_TOUCH < wire[3] + _QUALITY_TOUCH * 2
    )


def _quality_score_overlaps(text: str) -> dict[str, int]:
    if not text.lstrip().startswith("(kicad_sch"):
        return {"part_overlaps": 0, "text_overlaps": 0}
    root = parse(text)
    lib_node = first_child(root, "lib_symbols")
    lib_symbols = {
        name: symbol
        for symbol in child_lists(lib_node, "symbol")
        if (name := scalar(symbol, 1)) is not None
    }
    bodies: list[Box] = []
    texts: list[tuple[Box, int | None]] = []
    for kind in ("global_label", "hierarchical_label"):
        texts.extend((_quality_label_box(label), None) for label in child_lists(root, kind))
    for symbol in child_lists(root, "symbol"):
        lib_id = child_value(symbol, "lib_id")
        if lib_id is None or lib_id not in lib_symbols:
            continue
        unit_node = first_child(symbol, "unit")
        unit = int(scalar(unit_node, 1) or "1") if unit_node is not None else 1
        to_sheet = _quality_instance_map(symbol)
        points = [to_sheet(x, y) for x, y in _quality_symbol_points(lib_symbols[lib_id], unit)]
        if not points:
            continue
        xs, ys = zip(*points, strict=False)
        index = len(bodies)
        bodies.append((min(xs), min(ys), max(xs), max(ys)))
        for field in child_lists(symbol, "property"):
            effects = first_child(field, "effects")
            hidden = effects is not None and first_child(effects, "hide") is not None
            if scalar(field, 1) in ("Reference", "Value") and scalar(field, 2) and not hidden:
                texts.append((_quality_field_box(symbol, field, to_sheet), index))
    part_overlaps = sum(
        _quality_overlap(left, right)
        for index, left in enumerate(bodies)
        for right in bodies[index + 1 :]
    )
    text_overlaps = sum(
        _quality_overlap(box, body)
        for box, owner in texts
        for index, body in enumerate(bodies)
        if index != owner
    )
    text_overlaps += sum(
        _quality_overlap(left, right)
        for index, (left, _) in enumerate(texts)
        for right, _ in texts[index + 1 :]
    )
    wires = [
        (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        for a, b in _quality_wires(text)
    ]
    text_overlaps += sum(
        _quality_crosses(box, wire) for box, owner in texts if owner is not None for wire in wires
    )
    return {"part_overlaps": part_overlaps, "text_overlaps": text_overlaps}


def _schematic_overlaps(text: str) -> dict[str, float]:
    scores = _quality_wire_score(text)
    overlaps = _quality_score_overlaps(text)
    return {
        "part_overlaps": overlaps["part_overlaps"],
        "text_overlaps": overlaps["text_overlaps"],
        "crossings": scores["crossings"],
        "wirelength": scores["wirelength"],
    }


__all__ = [
    "GRID_MM",
    "MIN_TEXT_MM",
    "JunctionMetrics",
    "LabelMetrics",
    "SchematicMetrics",
    "SvgMetrics",
    "VisualAudit",
    "WireMetrics",
    "audit_schematic",
    "audit_svg",
    "measure_schematic",
    "measure_svg",
]
