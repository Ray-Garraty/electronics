"""Fail-closed geometry and readability checks for a KiCad schematic sheet.

The rules are owned by ``docs/specs/schematic_generation.md`` §2, §4, §5 and §6.
This module parses the committed S-expression directly; it never repairs a
drawing and never relaxes a finding to make a layout pass.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from harness.gates.connectivity import (
    build_union as _build_union,
)
from harness.gates.connectivity import (
    close_point as _close,
)
from harness.gates.connectivity import (
    library_pins as _lib_pins,
)
from harness.gates.connectivity import (
    no_connect_positions as _no_connect_positions,
)
from harness.gates.connectivity import (
    on_segment as _on_segment,
)
from harness.gates.connectivity import (
    placed_pins as _placed_pins,
)
from harness.gates.connectivity import (
    point_key as _key,
)
from harness.gates.connectivity import (
    positions as _positions,
)
from harness.gates.connectivity import (
    transform_point as _transform,
)
from harness.gates.connectivity import (
    wires as _wires,
)
from harness.gates.sexpr import (
    Node,
    SexprError,
    child_lists,
    child_value,
    first_child,
    head,
    parse,
    scalar,
)

GATE = "G3"
GRID_MM = 1.27
TOLERANCE_MM = 0.001
MIN_TEXT_MM = 1.0
LABEL_CHAR_WIDTH = 0.8
LABEL_TEXT_ABOVE = 1.10
LABEL_TEXT_BELOW = 0.71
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
_UNIT_SUFFIX = re.compile(r"_(\d+)_(\d+)$")

Point = tuple[float, float]
Box = tuple[float, float, float, float]


class SchematicGeometryError(Exception):
    """The schematic drawing violates a layout or readability rule."""


@dataclass(frozen=True)
class GeometrySummary:
    pins: int
    wires: int
    junctions: int
    labels: int
    power_symbols: int


@dataclass(frozen=True)
class _Label:
    kind: str
    text: str
    point: Point
    angle: float
    justify: str
    box: Box


def check_schematic_geometry(text: str) -> GeometrySummary:
    root = _parse(text)
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        raise SchematicGeometryError(f"{GATE}: schematic has no lib_symbols block")
    lib_pins = _lib_pins(lib_symbols)
    pins = _placed_pins(root, lib_pins)
    wires = _wires(root)
    junctions = _positions(root, "junction")
    labels = _labels(root)
    findings = _geometry_findings(root, lib_symbols, pins, wires, junctions, labels)
    if findings:
        shown = "; ".join(findings[:20])
        more = "" if len(findings) <= 20 else f" (+{len(findings) - 20} more)"
        raise SchematicGeometryError(
            f"{GATE}: schematic geometry has {len(findings)} violation(s): {shown}{more}"
        )
    return GeometrySummary(
        pins=len(pins),
        wires=len(wires),
        junctions=len(junctions),
        labels=len(labels),
        power_symbols=len(_power_references(root, lib_symbols)),
    )


def _parse(text: str) -> Node:
    try:
        return parse(text)
    except SexprError as exc:
        raise SchematicGeometryError(
            f"{GATE}: design/schematic.kicad_sch is not valid S-expression: {exc}"
        ) from exc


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


def _at(node: Node) -> Point | None:
    at = first_child(node, "at")
    if at is None:
        return None
    x = _number(scalar(at, 1))
    y = _number(scalar(at, 2))
    if x is None or y is None:
        return None
    return (x, y)


def _angle(node: Node) -> float:
    at = first_child(node, "at")
    return _number(scalar(at, 3) or "0") or 0.0 if at is not None else 0.0


def _justify(node: Node) -> str:
    effects = first_child(node, "effects")
    if effects is None:
        return "left"
    justify = first_child(effects, "justify")
    return (scalar(justify, 1) or "left").lower() if justify is not None else "left"


def _labels(root: Node) -> list[_Label]:
    labels: list[_Label] = []
    for kind in ("label", "global_label", "hierarchical_label"):
        for node in child_lists(root, kind):
            point = _at(node)
            if point is None or _hidden(node):
                continue
            angle = _angle(node)
            justify = _justify(node)
            text = scalar(node, 1) or ""
            labels.append(
                _Label(
                    kind=kind,
                    text=text,
                    point=point,
                    angle=angle,
                    justify=justify,
                    box=_label_box(text, point, angle, justify, kind),
                )
            )
    return labels


def _label_box(text: str, point: Point, angle: float, justify: str, kind: str) -> Box:
    """Approximate the KiCad text box from the anchor and justification.

    KiCad normalizes the text side from the justification: horizontal labels run
    right for ``left`` and left for ``right``; vertical labels run up for ``left``
    and down for ``right``. The perpendicular band is shared by both axes.
    """
    width = max(GRID_MM, len(text) * GRID_MM * LABEL_CHAR_WIDTH)
    x, y = point
    positive = justify != "right" if kind == "label" else angle in (0.0, 90.0)
    if angle in (0.0, 180.0):
        low = y - LABEL_TEXT_ABOVE
        high = y + LABEL_TEXT_BELOW
        if positive:
            return (x, low, x + width, high)
        return (x - width, low, x, high)
    low = x - LABEL_TEXT_ABOVE
    high = x + LABEL_TEXT_BELOW
    if positive:
        return (low, y - width, high, y)
    return (low, y, high, y + width)


def _sheet_pins(root: Node) -> list[Point]:
    points: list[Point] = []
    for sheet in child_lists(root, "sheet"):
        for pin in child_lists(sheet, "pin"):
            point = _at(pin)
            if point is not None:
                points.append(point)
    return points


def _grid_findings(
    pins: Mapping[tuple[str, str], Point],
    wires: list[tuple[Point, Point]],
    junctions: list[Point],
) -> list[str]:
    findings: list[str] = []
    for (ref, pin), point in sorted(pins.items()):
        if not _on_grid(point):
            findings.append(f"§2: pin {ref}.{pin} at {_fmt(point)} is off the 1.27 mm grid")
    findings.extend(
        f"§2: wire endpoint at {_fmt(point)} is off the 1.27 mm grid"
        for start, end in wires
        for point in (start, end)
        if not _on_grid(point)
    )
    findings.extend(
        f"§2: junction at {_fmt(point)} is off the 1.27 mm grid"
        for point in junctions
        if not _on_grid(point)
    )
    return findings


def _near(left: float, right: float) -> bool:
    return abs(left - right) <= TOLERANCE_MM


def _on_grid(point: Point) -> bool:
    return all(
        abs(value / GRID_MM - round(value / GRID_MM)) * GRID_MM <= TOLERANCE_MM for value in point
    )


def _fmt(point: Point) -> str:
    return f"({point[0]:g}, {point[1]:g})"


def _wire_findings(
    wires: list[tuple[Point, Point]],
    pins: Mapping[tuple[str, str], Point],
    labels: list[_Label],
    bodies: list[Box],
    sheet_pins: list[Point],
    junctions: list[Point],
    root: Node,
) -> list[str]:
    findings: list[str] = []
    findings.extend(_diagonal_findings(wires))
    findings.extend(_through_body_findings(wires, bodies))
    findings.extend(_through_pin_findings(wires, pins))
    findings.extend(_through_text_findings(wires, labels))
    findings.extend(_overlap_findings(wires))
    anchors = [
        *pins.values(),
        *(label.point for label in labels),
        *sheet_pins,
        *junctions,
        *_no_connect_positions(root),
    ]
    findings.extend(_dangling_findings(wires, anchors))
    return findings


def _diagonal_findings(wires: list[tuple[Point, Point]]) -> list[str]:
    findings: list[str] = []
    for start, end in wires:
        if _near(start[0], end[0]) and _near(start[1], end[1]):
            findings.append(f"§4: zero-length wire at {_fmt(start)}")
        elif not (_near(start[0], end[0]) or _near(start[1], end[1])):
            findings.append(f"§4: diagonal wire {_fmt(start)}->{_fmt(end)}")
    return findings


def _through_body_findings(wires: list[tuple[Point, Point]], bodies: list[Box]) -> list[str]:
    findings: list[str] = []
    for start, end in wires:
        if any(_segment_enters_box(start, end, box) for box in bodies):
            findings.append(f"§4: wire {_fmt(start)}->{_fmt(end)} passes through a symbol body")
    return findings


def _through_pin_findings(
    wires: list[tuple[Point, Point]], pins: Mapping[tuple[str, str], Point]
) -> list[str]:
    findings: list[str] = []
    for start, end in wires:
        for (ref, pin), point in sorted(pins.items()):
            if _close(point, start) or _close(point, end):
                continue
            if _on_segment(point, start, end):
                findings.append(
                    f"§4: wire {_fmt(start)}->{_fmt(end)} passes through pin {ref}.{pin}"
                )
    return findings


def _through_text_findings(wires: list[tuple[Point, Point]], labels: list[_Label]) -> list[str]:
    return [
        f"§4: wire {_fmt(start)}->{_fmt(end)} crosses label {label.text!r}"
        for start, end in wires
        for label in labels
        if not (_close(start, label.point) or _close(end, label.point))
        and _segment_enters_box(start, end, label.box)
    ]


def _overlap_findings(wires: list[tuple[Point, Point]]) -> list[str]:
    findings: list[str] = []
    for index, (first_start, first_end) in enumerate(wires):
        for second_start, second_end in wires[index + 1 :]:
            if _segments_overlap(first_start, first_end, second_start, second_end):
                findings.append(
                    f"§4: overlapping parallel wires {_fmt(first_start)}->{_fmt(first_end)} "
                    f"and {_fmt(second_start)}->{_fmt(second_end)}"
                )
    return findings


def _segments_overlap(a: Point, b: Point, c: Point, d: Point) -> bool:
    if _near(a[1], b[1]) and _near(c[1], d[1]) and _near(a[1], c[1]):
        start = max(min(a[0], b[0]), min(c[0], d[0]))
        end = min(max(a[0], b[0]), max(c[0], d[0]))
        return end - start > TOLERANCE_MM
    if _near(a[0], b[0]) and _near(c[0], d[0]) and _near(a[0], c[0]):
        start = max(min(a[1], b[1]), min(c[1], d[1]))
        end = min(max(a[1], b[1]), max(c[1], d[1]))
        return end - start > TOLERANCE_MM
    return False


def _dangling_findings(wires: list[tuple[Point, Point]], anchors: Iterable[Point]) -> list[str]:
    anchor_list = list(anchors)
    findings: list[str] = []
    for index, (start, end) in enumerate(wires):
        for point in (start, end):
            if any(_close(point, anchor) for anchor in anchor_list):
                continue
            if _touches_other_wire(index, point, wires):
                continue
            findings.append(f"§4: dangling wire end at {_fmt(point)}")
    return findings


def _touches_other_wire(index: int, point: Point, wires: list[tuple[Point, Point]]) -> bool:
    return any(
        other_index != index and _on_segment(point, start, end)
        for other_index, (start, end) in enumerate(wires)
    )


def _junction_findings(
    wires: list[tuple[Point, Point]],
    junctions: list[Point],
    pins: Mapping[tuple[str, str], Point],
) -> list[str]:
    findings: list[str] = []
    for junction in junctions:
        count = sum(1 for start, end in wires if _on_segment(junction, start, end))
        if count < 2:
            findings.append(f"§4: junction at {_fmt(junction)} is not at a T-node")
    findings.extend(
        f"§4: T-node at {_fmt(node)} has no junction dot"
        for node in _junction_nodes(wires, pins)
        if not any(_close(node, junction) for junction in junctions)
    )
    return findings


def _junction_nodes(
    wires: list[tuple[Point, Point]], pins: Mapping[tuple[str, str], Point]
) -> list[Point]:
    points: dict[tuple[int, int], Point] = {}
    for start, end in wires:
        for point in (start, end):
            points[_key(point)] = point
    for point in pins.values():
        points[_key(point)] = point
    nodes: list[Point] = []
    for point in points.values():
        degree = sum(1 for start, end in wires if _close(point, start) or _close(point, end))
        degree += 2 * sum(
            1
            for start, end in wires
            if _on_segment(point, start, end) and not (_close(point, start) or _close(point, end))
        )
        degree += sum(1 for position in pins.values() if _close(point, position))
        if degree >= 3:
            nodes.append(point)
    return nodes


def geometry_findings(text: str) -> list[str]:
    """All geometry/readability findings, without raising (candidate scoring)."""
    root = _parse(text)
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        return [f"{GATE}: schematic has no lib_symbols block"]
    lib_pins = _lib_pins(lib_symbols)
    pins = _placed_pins(root, lib_pins)
    return _geometry_findings(
        root,
        lib_symbols,
        pins,
        _wires(root),
        _positions(root, "junction"),
        _labels(root),
    )


def _geometry_findings(
    root: Node,
    lib_symbols: Node,
    pins: Mapping[tuple[str, str], Point],
    wires: list[tuple[Point, Point]],
    junctions: list[Point],
    labels: list[_Label],
) -> list[str]:
    bodies = _placed_body_boxes(root, lib_symbols)
    sheet_pins = _sheet_pins(root)
    paper = _paper_size(root)
    findings: list[str] = []
    findings.extend(_grid_findings(pins, wires, junctions))
    findings.extend(_wire_findings(wires, pins, labels, bodies, sheet_pins, junctions, root))
    findings.extend(_junction_findings(wires, junctions, pins))
    findings.extend(_label_findings(labels, _component_bodies(root, lib_symbols), wires, paper))
    findings.extend(_text_item_findings(root, lib_symbols, wires, bodies))
    findings.extend(_power_findings(root, lib_symbols, pins, wires, junctions))
    findings.extend(_single_label_findings(labels))
    findings.extend(_symbol_overlap_findings(root, lib_symbols))
    return findings


def junction_points(text: str) -> list[Point]:
    """Connected nodes of degree >= 3, as required by the §4 junction rule."""
    root = _parse(text)
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        return []
    pins = _placed_pins(root, _lib_pins(lib_symbols))
    return _junction_nodes(_wires(root), pins)


def _label_findings(
    labels: list[_Label],
    bodies: list[Box],
    wires: list[tuple[Point, Point]],
    paper: tuple[float, float],
) -> list[str]:
    findings: list[str] = []
    width, height = paper
    for index, label in enumerate(labels):
        x1, y1, x2, y2 = label.box
        if (
            x1 < -TOLERANCE_MM
            or y1 < -TOLERANCE_MM
            or x2 > width + TOLERANCE_MM
            or y2 > height + TOLERANCE_MM
        ):
            findings.append(f"§6: label {label.text!r} is outside the sheet")
        if abs(label.angle % 180.0) > TOLERANCE_MM:
            findings.append(f"§6: label {label.text!r} is rotated")
        for other in labels[index + 1 :]:
            if _boxes_overlap(label.box, other.box):
                if _near(label.point[0], other.point[0]) and _near(label.point[1], other.point[1]):
                    findings.append(
                        f"§6: stacked labels {label.text!r} and {other.text!r} at {_fmt(label.point)}"
                    )
                else:
                    findings.append(f"§6: labels {label.text!r} and {other.text!r} overlap")
        if any(_boxes_overlap(label.box, body) for body in bodies):
            findings.append(f"§6: label {label.text!r} intersects a symbol body")
        if any(
            not (_close(start, label.point) or _close(end, label.point))
            and _segment_enters_box(start, end, label.box)
            for start, end in wires
        ):
            findings.append(f"§4: label {label.text!r} intersects a wire")
    return findings


@dataclass(frozen=True)
class _TextItem:
    text: str
    point: Point
    box: Box
    owner: str


def _text_item_findings(
    root: Node,
    lib_symbols: Node,
    wires: list[tuple[Point, Point]],
    bodies: list[Box],
) -> list[str]:
    items = _text_items(root, lib_symbols)
    boxes = _symbol_body_boxes(root, lib_symbols)
    findings: list[str] = []
    findings.extend(
        f"§6: text {left.text!r} and {right.text!r} overlap"
        for index, left in enumerate(items)
        for right in items[index + 1 :]
        if left.owner != right.owner and _boxes_overlap(left.box, right.box)
    )
    findings.extend(
        f"§4: text {item.text!r} intersects a wire"
        for item in items
        if not any(_close(item.point, start) or _close(item.point, end) for start, end in wires)
        and any(_segment_enters_box(start, end, item.box) for start, end in wires)
    )
    findings.extend(
        f"§6: text {item.text!r} overlaps a symbol body"
        for item in items
        for owner, box in boxes.items()
        if not _instance_ref(owner).startswith("#")
        and owner != item.owner
        and _boxes_overlap(item.box, box)
    )
    return findings


def _instance_key(symbol: Node) -> str:
    reference = _reference(symbol)
    unit = child_value(symbol, "unit") or "1"
    return f"{reference}#{unit}"


def _instance_ref(key: str) -> str:
    return key.rsplit("#", 1)[0]


def _component_bodies(root: Node, lib_symbols: Node) -> list[Box]:
    return [
        box
        for key, box in _symbol_body_boxes(root, lib_symbols).items()
        if not _instance_ref(key).startswith("#")
    ]


def _text_items(root: Node, lib_symbols: Node) -> list[_TextItem]:
    return [*_property_text_items(root), *_pin_text_items(root, lib_symbols)]


def _property_text_items(root: Node) -> list[_TextItem]:
    items: list[_TextItem] = []
    for symbol in child_lists(root, "symbol"):
        reference = _reference(symbol)
        if not reference or _is_flag(reference):
            continue
        for prop in child_lists(symbol, "property"):
            name = scalar(prop, 1) or ""
            if name not in {"Reference", "Value"}:
                continue
            text = scalar(prop, 2) or ""
            point = _at(prop)
            if not text or point is None or _hidden(prop):
                continue
            box = _label_box(text, point, _angle(prop), _justify(prop), "label")
            items.append(_TextItem(text, point, box, _instance_key(symbol)))
    return items


def _pin_text_items(root: Node, lib_symbols: Node) -> list[_TextItem]:
    items: list[_TextItem] = []
    lib_pins = _lib_pins(lib_symbols)
    hidden = _lib_pin_numbers_hidden(lib_symbols)
    for symbol in child_lists(root, "symbol"):
        lib_id = child_value(symbol, "lib_id")
        at = first_child(symbol, "at")
        reference = _reference(symbol)
        if not lib_id or at is None or not reference or _is_flag(reference):
            continue
        placed_x = _number(scalar(at, 1))
        placed_y = _number(scalar(at, 2))
        if placed_x is None or placed_y is None:
            continue
        angle = int(_number(scalar(at, 3) or "0") or 0)
        unit = int(child_value(symbol, "unit") or "1")
        mirror_node = first_child(symbol, "mirror")
        mirror = scalar(mirror_node, 1) if mirror_node is not None else None
        if hidden.get(lib_id, False):
            continue
        for number, lx, ly, pin_unit in lib_pins.get(lib_id, []):
            if pin_unit not in (None, 0, unit):
                continue
            dx, dy = _transform(lx, ly, angle, mirror)
            point = (placed_x + dx, placed_y + dy)
            box = _label_box(number, point, 0.0, "left", "label")
            items.append(_TextItem(number, point, box, _instance_key(symbol)))
    return items


def _lib_pin_numbers_hidden(lib_symbols: Node) -> dict[str, bool]:
    return {
        scalar(symbol, 1) or "": _pin_numbers_hidden(symbol)
        for symbol in child_lists(lib_symbols, "symbol")
    }


def _is_flag(reference: str) -> bool:
    return reference.startswith("#FLG")


def _pin_numbers_hidden(symbol: Node) -> bool:
    node = first_child(symbol, "pin_numbers")
    if node is None:
        return False
    hide = first_child(node, "hide")
    if hide is not None:
        return (scalar(hide) or "").lower() in {"yes", "true"}
    return any(entry == "hide" for entry in node[1:] if isinstance(entry, str))


def _hidden(node: Node) -> bool:
    effects = first_child(node, "effects")
    if effects is None:
        return False
    hide = first_child(effects, "hide")
    if hide is None:
        return False
    return (scalar(hide) or "").lower() in {"yes", "true"} or any(
        entry == "hide" for entry in hide[1:] if isinstance(entry, str)
    )


def _symbol_overlap_findings(root: Node, lib_symbols: Node) -> list[str]:
    boxes = _symbol_body_boxes(root, lib_symbols)
    findings: list[str] = []
    entries = [(key, box) for key, box in boxes.items()]
    for index, (left_key, left) in enumerate(entries):
        left_ref = _instance_ref(left_key)
        for right_key, right in entries[index + 1 :]:
            right_ref = _instance_ref(right_key)
            if _overlap_exempt(left_ref, right_ref):
                continue
            if _boxes_overlap(left, right):
                findings.append(
                    f"§6: symbol bodies {left_ref} and {right_ref} overlap near "
                    f"{_fmt((left[0], left[1]))}"
                )
    return findings


def _overlap_exempt(left: str, right: str) -> bool:
    """Power/flag annotations sit on a net symbol; a component body may meet them.

    Only component-component collisions and stacked power symbols (DV-22) are
    body overlaps the drawing must route around. A ``PWR_FLAG`` is deliberately
    placed on the same net symbol (D-V15), so flag pairs are exempt too.
    """
    if _is_flag(left) or _is_flag(right):
        return True
    return left.startswith("#") != right.startswith("#")


def _symbol_body_boxes(root: Node, lib_symbols: Node) -> dict[str, Box]:
    library = _lib_body_boxes(lib_symbols)
    boxes: dict[str, Box] = {}
    for symbol in child_lists(root, "symbol"):
        lib_id = child_value(symbol, "lib_id")
        at = first_child(symbol, "at")
        reference = _reference(symbol)
        if not lib_id or at is None or not reference:
            continue
        placed_x = _number(scalar(at, 1))
        placed_y = _number(scalar(at, 2))
        if placed_x is None or placed_y is None:
            continue
        angle = int(_number(scalar(at, 3) or "0") or 0)
        unit = int(child_value(symbol, "unit") or "1")
        mirror_node = first_child(symbol, "mirror")
        mirror = scalar(mirror_node, 1) if mirror_node is not None else None
        key = _instance_key(symbol)
        for shape_unit, (x_min, y_min, x_max, y_max) in library.get(lib_id, []):
            if shape_unit not in (0, unit):
                continue
            corners = [
                _transform(lx, ly, angle, mirror)
                for lx, ly in ((x_min, y_min), (x_max, y_min), (x_max, y_max), (x_min, y_max))
            ]
            box = _bbox([(placed_x + dx, placed_y + dy) for dx, dy in corners])
            current = boxes.get(key)
            boxes[key] = box if current is None else _merge_boxes(current, box)
    return boxes


def _merge_boxes(left: Box, right: Box) -> Box:
    return (
        min(left[0], right[0]),
        min(left[1], right[1]),
        max(left[2], right[2]),
        max(left[3], right[3]),
    )


def _boxes_overlap(left: Box, right: Box) -> bool:
    return (
        left[0] < right[2] - TOLERANCE_MM
        and right[0] < left[2] - TOLERANCE_MM
        and left[1] < right[3] - TOLERANCE_MM
        and right[1] < left[3] - TOLERANCE_MM
    )


def _single_label_findings(labels: list[_Label]) -> list[str]:
    local = [
        label for label in labels if label.kind == "label" and label.text.strip().upper() != "NC"
    ]
    counts: dict[str, int] = defaultdict(int)
    for label in local:
        counts[label.text] += 1
    return [
        f"§4: label {label.text!r} occurs once; name the signal at its source and sink"
        for label in local
        if counts[label.text] < 2
    ]


def _power_findings(
    root: Node,
    lib_symbols: Node,
    pins: Mapping[tuple[str, str], Point],
    wires: list[tuple[Point, Point]],
    junctions: list[Point],
) -> list[str]:
    power_refs = _power_references(root, lib_symbols)
    if not power_refs:
        return []
    union = _build_union(dict(pins), wires, junctions)
    for point_group in _coincident_pin_groups(pins):
        first = _key(point_group[0])
        for point in point_group[1:]:
            union.union(first, _key(point))
    groups: dict[tuple[int, int], set[str]] = defaultdict(set)
    power_pins: dict[str, list[Point]] = defaultdict(list)
    for (ref, _pin), point in pins.items():
        groups[union.find(_key(point))].add(ref)
        if ref in power_refs:
            power_pins[ref].append(point)
    findings: list[str] = []
    for reference in sorted(power_refs):
        points = power_pins.get(reference)
        if not points:
            findings.append(f"§5: power symbol {reference} has no pin")
            continue
        roots = {union.find(_key(point)) for point in points}
        if not any(groups[root] - power_refs for root in roots):
            findings.append(f"§5: power symbol {reference} is not bound to a component pin")
    return findings


def _coincident_pin_groups(
    pins: Mapping[tuple[str, str], Point],
) -> list[list[Point]]:
    groups: dict[tuple[int, int], list[Point]] = defaultdict(list)
    for point in pins.values():
        groups[_key(point)].append(point)
    return [points for points in groups.values() if len(points) > 1]


def _power_references(root: Node, lib_symbols: Node) -> set[str]:
    power_libs = {
        scalar(symbol)
        for symbol in child_lists(lib_symbols, "symbol")
        if scalar(symbol) and first_child(symbol, "power") is not None
    }
    references: set[str] = set()
    for placed in child_lists(root, "symbol"):
        reference = _reference(placed)
        lib_id = child_value(placed, "lib_id") or ""
        if lib_id.startswith("power:") or reference.startswith("#PWR") or lib_id in power_libs:
            references.add(reference)
    return references


def _reference(node: Node) -> str:
    for prop in child_lists(node, "property"):
        if scalar(prop, 1) == "Reference":
            return scalar(prop, 2) or ""
    for instances in child_lists(node, "instances"):
        for project in child_lists(instances, "project"):
            for path in child_lists(project, "path"):
                value = child_value(path, "reference")
                if value:
                    return value
    return ""


def _shape_box(node: Node) -> Box | None:
    kind = head(node)
    if kind == "rectangle":
        start = first_child(node, "start")
        end = first_child(node, "end")
        if start is None or end is None:
            return None
        points = _points_from(start, end)
        return _bbox(points) if points else None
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
            point
            for name in ("start", "mid", "end")
            if (node_point := first_child(node, name)) is not None
            if (point := _point(node_point)) is not None
        ]
        return _bbox(coords) if coords else None
    return None


def _points_from(first: Node, second: Node) -> list[Point]:
    left = _point(first)
    right = _point(second)
    return [point for point in (left, right) if point is not None]


def _point(node: Node) -> Point | None:
    x = _number(scalar(node, 1))
    y = _number(scalar(node, 2))
    return None if x is None or y is None else (x, y)


def _bbox(points: list[Point]) -> Box:
    return (
        min(point[0] for point in points),
        min(point[1] for point in points),
        max(point[0] for point in points),
        max(point[1] for point in points),
    )


def _lib_body_boxes(lib_symbols: Node) -> dict[str, list[tuple[int, Box]]]:
    boxes: dict[str, list[tuple[int, Box]]] = {}
    for symbol in child_lists(lib_symbols, "symbol"):
        name = scalar(symbol)
        if not name:
            continue
        shapes: list[tuple[int, Box]] = []
        for sub in child_lists(symbol, "symbol"):
            match = _UNIT_SUFFIX.search(scalar(sub) or "")
            unit = int(match.group(1)) if match else 0
            for child in sub[1:]:
                shape = _shape_box(child)
                if shape is not None:
                    shapes.append((unit, shape))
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
        unit = int(child_value(symbol, "unit") or "1")
        mirror_node = first_child(symbol, "mirror")
        mirror = scalar(mirror_node, 1) if mirror_node is not None else None
        for shape_unit, (x_min, y_min, x_max, y_max) in library.get(lib_id, []):
            if shape_unit not in (0, unit):
                continue
            corners = [
                _transform(lx, ly, angle, mirror)
                for lx, ly in ((x_min, y_min), (x_max, y_min), (x_max, y_max), (x_min, y_max))
            ]
            boxes.append(_bbox([(placed_x + dx, placed_y + dy) for dx, dy in corners]))
    return boxes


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


__all__ = [
    "GATE",
    "GRID_MM",
    "GeometrySummary",
    "SchematicGeometryError",
    "check_schematic_geometry",
]
