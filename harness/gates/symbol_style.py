from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import cast

import yaml

from harness.gates.bom import BomError, load_selected
from harness.gates.sexpr import (
    Node,
    SexprError,
    child_lists,
    child_value,
    first_child,
    head,
    iter_lists,
    parse,
    scalar,
)

GATE = "G3"
SCHEMATIC_PATH = Path("design") / "schematic.kicad_sch"

Point = tuple[float, float]
Segment = tuple[Point, Point]
Box = tuple[float, float, float, float]

CAPACITOR = "capacitor"
RESISTOR = "resistor"
DIODE = "diode"
OPAMP = "opamp"
IC = "ic"
CONNECTOR = "connector"
COAX_CONNECTOR = "coax_connector"
NET_TIE = "net_tie"
UNKNOWN = "unknown"

VISUAL_RULES_PATH = Path(__file__).resolve().parents[2] / "lib" / "components" / "visual_rules.yaml"
_PIN_LEAD_TOLERANCE_MM = 0.3
TOLERANCE_MM = 0.001
_PARALLEL_EPSILON = 1e-6
_CONCENTRIC_EPSILON = 1e-6
_MIN_SEGMENT_MM = 0.5
_MIN_PLATE_GAP_MM = 0.2


class SymbolStyleError(Exception):
    """A schematic symbol does not follow the accepted drawing convention."""


def _kind_from_block(block: str) -> str:
    value = block.strip().lower()
    if value.startswith("cap"):
        return CAPACITOR
    if value.startswith("resistor") or value.startswith("res_"):
        return RESISTOR
    if value in {"clamp", "diode"} or value.startswith("diode"):
        return DIODE
    if value.startswith(("opamp", "amplifier")):
        return OPAMP
    if value.startswith(("adc", "voltage_reference", "regulator", "reference")):
        return IC
    if value.startswith(("bnc", "coax")):
        return COAX_CONNECTOR
    if value.startswith(("header", "connector", "banana", "jack")):
        return CONNECTOR
    if value in {"net_tie", "nettie"}:
        return NET_TIE
    return UNKNOWN


def _kind_from_lib_id(lib_id: str) -> str:
    name = lib_id.rsplit(":", 1)[-1].upper()
    if name in {"NET_TIE", "NETTIE_2"} or name.startswith("NET_TIE"):
        return NET_TIE
    if name == "BNC" or name.startswith(("BNC_", "COAX")):
        return COAX_CONNECTOR
    if name in {"C", "CP"} or name.startswith(("C_", "CP_")):
        return CAPACITOR
    if name in {"R", "RN"} or name.startswith(("R_", "RN_")):
        return RESISTOR
    if name in {"D"} or name.startswith(("D_", "DIODE")):
        return DIODE
    return UNKNOWN


def _number(node: Node, index: int) -> float | None:
    value = scalar(node, index)
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _float(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _xy(node: Node) -> Point | None:
    x = _number(node, 1)
    y = _number(node, 2)
    if x is None or y is None:
        return None
    return (x, y)


def _segments(symbol: Node) -> list[Segment]:
    segments: list[Segment] = []
    for polyline in iter_lists(symbol, "polyline"):
        points = first_child(polyline, "pts")
        if points is None:
            continue
        coords = [_xy(xy) for xy in child_lists(points, "xy")]
        valid = [coord for coord in coords if coord is not None]
        segments.extend(itertools.pairwise(valid))
    for line in iter_lists(symbol, "line"):
        start = _xy(first_child(line, "start") or ())
        end = _xy(first_child(line, "end") or ())
        if start is not None and end is not None:
            segments.append((start, end))
    return segments


def _length(segment: Segment) -> float:
    (x1, y1), (x2, y2) = segment
    return math.hypot(x2 - x1, y2 - y1)


def _cross(left: Segment, right: Segment) -> float:
    (x1, y1), (x2, y2) = left
    (x3, y3), (x4, y4) = right
    return (x2 - x1) * (y4 - y3) - (y2 - y1) * (x4 - x3)


def _point_line_distance(point: Point, line: Segment) -> float:
    (x1, y1), (x2, y2) = line
    length = math.hypot(x2 - x1, y2 - y1)
    if length == 0:
        return math.hypot(point[0] - x1, point[1] - y1)
    return abs((x2 - x1) * (y1 - point[1]) - (x1 - point[0]) * (y2 - y1)) / length


def _parallel_plates(segments: list[Segment]) -> bool:
    plates = [segment for segment in segments if _length(segment) >= _MIN_SEGMENT_MM]
    for index, first in enumerate(plates):
        for second in plates[index + 1 :]:
            if abs(_cross(first, second)) > _PARALLEL_EPSILON:
                continue
            gap = _point_line_distance(second[0], first)
            if gap >= _MIN_PLATE_GAP_MM:
                return True
    return False


def _closed_triangle(symbol: Node) -> bool:
    for polyline in iter_lists(symbol, "polyline"):
        points = first_child(polyline, "pts")
        if points is None:
            continue
        coords = [_xy(xy) for xy in child_lists(points, "xy")]
        valid = [coord for coord in coords if coord is not None]
        if len(valid) < 4:
            continue
        if len(set(valid[:-1])) < 3:
            continue
        if math.hypot(valid[0][0] - valid[-1][0], valid[0][1] - valid[-1][1]) <= 1e-6:
            return True
    return False


def _has_rectangle(symbol: Node) -> bool:
    return any(True for _ in iter_lists(symbol, "rectangle"))


@dataclass(frozen=True)
class _Circle:
    center: Point
    radius: float
    filled: bool


def _circles(symbol: Node) -> list[_Circle]:
    circles: list[_Circle] = []
    for circle in iter_lists(symbol, "circle"):
        center = _xy(first_child(circle, "center") or ())
        radius = _number(first_child(circle, "radius") or (), 1)
        if center is None or radius is None or radius <= 0:
            continue
        fill = first_child(circle, "fill")
        fill_type = (child_value(fill, "type") if fill is not None else None) or "none"
        circles.append(_Circle(center=center, radius=radius, filled=fill_type.lower() != "none"))
    return circles


def _on_circle(point: Point, circle: _Circle) -> bool:
    return (
        abs(math.hypot(point[0] - circle.center[0], point[1] - circle.center[1]) - circle.radius)
        <= _CONCENTRIC_EPSILON
    )


def _lead_endpoints(symbol: Node) -> list[Point]:
    return [point for segment in _segments(symbol) for point in segment]


def _check_coax_connector(symbol: Node, label: str) -> None:
    circles = _circles(symbol)
    screens = [circle for circle in circles if not circle.filled]
    pins = [circle for circle in circles if circle.filled]
    if not screens:
        raise SymbolStyleError(
            f"{label}: coaxial connector must show the circular screen (end view)"
        )
    if not pins:
        raise SymbolStyleError(f"{label}: coaxial connector must show the filled centre-pin dot")
    pair = next(
        (
            (screen, pin)
            for screen in screens
            for pin in pins
            if pin.radius < screen.radius
            and math.hypot(pin.center[0] - screen.center[0], pin.center[1] - screen.center[1])
            <= _CONCENTRIC_EPSILON
        ),
        None,
    )
    if pair is None:
        raise SymbolStyleError(
            f"{label}: coaxial connector needs a filled centre-pin dot concentric "
            "with the screen circle"
        )
    screen, pin = pair
    endpoints = _lead_endpoints(symbol)
    if not any(_on_circle(point, screen) for point in endpoints):
        raise SymbolStyleError(f"{label}: the shield lead must start on the outer screen circle")
    if not any(_on_circle(point, pin) for point in endpoints):
        raise SymbolStyleError(
            f"{label}: the centre lead must start on the filled centre-pin circle"
        )


def _pin_numbers_hidden(symbol: Node) -> bool:
    node = first_child(symbol, "pin_numbers")
    if node is None:
        return False
    hide = first_child(node, "hide")
    if hide is not None:
        return (scalar(hide) or "").lower() in {"yes", "true"}
    return any(entry == "hide" for entry in node[1:] if isinstance(entry, str))


def _pin_names_unnamed(symbol: Node) -> bool:
    node = first_child(symbol, "pin_names")
    if node is not None:
        hide = first_child(node, "hide")
        if hide is not None and (scalar(hide) or "").lower() in {"yes", "true"}:
            return True
        if any(entry == "hide" for entry in node[1:] if isinstance(entry, str)):
            return True
    for pin in iter_lists(symbol, "pin"):
        name = child_value(pin, "name")
        if name not in (None, "", "~"):
            return False
    return True


def _check_capacitor(symbol: Node, label: str) -> None:
    if _has_rectangle(symbol):
        raise SymbolStyleError(
            f"{label}: capacitor is drawn as a rectangle; use two parallel plates"
        )
    if not _parallel_plates(_segments(symbol)):
        raise SymbolStyleError(
            f"{label}: capacitor must be drawn as two parallel plates with a gap"
        )
    if not _pin_numbers_hidden(symbol) or not _pin_names_unnamed(symbol):
        raise SymbolStyleError(f"{label}: capacitor pin numbering must be hidden")


def _check_resistor(symbol: Node, label: str) -> None:
    if not _has_rectangle(symbol):
        raise SymbolStyleError(f"{label}: resistor must be drawn as a rectangle (IEC)")
    if not _pin_numbers_hidden(symbol) or not _pin_names_unnamed(symbol):
        raise SymbolStyleError(f"{label}: resistor pin numbering must be hidden")


def _check_diode(symbol: Node, label: str) -> None:
    if _has_rectangle(symbol):
        raise SymbolStyleError(
            f"{label}: diode is drawn as a rectangle; use the triangle-and-bar symbol"
        )
    if not _closed_triangle(symbol):
        raise SymbolStyleError(f"{label}: diode must use the triangle-and-bar symbol")


@lru_cache(maxsize=1)
def _visual_rules() -> dict[str, object]:
    try:
        with VISUAL_RULES_PATH.open(encoding="utf-8") as stream:
            data = yaml.safe_load(stream)
    except (OSError, yaml.YAMLError):
        return {}
    return cast(dict[str, object], data) if isinstance(data, dict) else {}


def _pin_visibility_rule(kind: str) -> str | None:
    rules = _visual_rules().get("pin_numbers")
    if not isinstance(rules, dict):
        return None
    value = cast(dict[str, object], rules).get(kind)
    return value if isinstance(value, str) else None


def check_pin_visibility(symbol: Node, kind: str, label: str) -> None:
    rule = _pin_visibility_rule(kind)
    if rule is None:
        return
    hidden = _pin_numbers_hidden(symbol)
    if rule == "visible" and hidden:
        raise SymbolStyleError(f"{label}: pin numbers must be visible for a {kind}")
    if rule == "hidden" and not hidden:
        raise SymbolStyleError(f"{label}: pin numbers must be hidden for a {kind}")


def _pin_inner_end(pin: Node) -> Point | None:
    at = first_child(pin, "at")
    length = _float(child_value(pin, "length"))
    if at is None or length is None:
        return None
    x = _float(scalar(at, 1))
    y = _float(scalar(at, 2))
    angle = _float(scalar(at, 3) or "0") or 0.0
    if x is None or y is None:
        return None
    return (x + length * math.cos(math.radians(angle)), y + length * math.sin(math.radians(angle)))


def check_lead_contact(symbol: Node, label: str) -> None:
    shapes = _shapes(symbol)
    if not shapes:
        return
    for pin in iter_lists(symbol, "pin"):
        end = _pin_inner_end(pin)
        if end is None:
            continue
        gap = min(_distance_to_shape(end, shape) for shape in shapes)
        if gap > _PIN_LEAD_TOLERANCE_MM:
            number = child_value(pin, "number") or "?"
            raise SymbolStyleError(
                f"{label}: pin {number} lead does not reach the symbol body (gap {gap:.3f} mm)"
            )


def _distance_to_shape(point: Point, shape: Node) -> float:
    kind = head(shape)
    if kind == "rectangle":
        start = _xy(first_child(shape, "start") or ())
        end = _xy(first_child(shape, "end") or ())
        if start is None or end is None:
            return math.inf
        (x1, y1), (x2, y2) = start, end
        corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
        return min(
            _point_segment_distance(point, (corners[i], corners[(i + 1) % 4])) for i in range(4)
        )
    if kind in {"polyline", "polygon"}:
        points = first_child(shape, "pts")
        if points is None:
            return math.inf
        coords = [
            (x, y)
            for xy in child_lists(points, "xy")
            if (x := _number(xy, 1)) is not None and (y := _number(xy, 2)) is not None
        ]
        if len(coords) < 2:
            return math.inf
        pairs = list(itertools.pairwise(coords))
        if kind == "polygon" and coords[0] != coords[-1]:
            pairs.append((coords[-1], coords[0]))
        return min(_point_segment_distance(point, segment) for segment in pairs)
    if kind == "circle":
        center = _xy(first_child(shape, "center") or ())
        radius = _float(child_value(shape, "radius"))
        if center is None or radius is None:
            return math.inf
        return abs(math.hypot(point[0] - center[0], point[1] - center[1]) - radius)
    return math.inf


def _point_segment_distance(point: Point, segment: Segment) -> float:
    (x1, y1), (x2, y2) = segment
    dx, dy = x2 - x1, y2 - y1
    length_squared = dx * dx + dy * dy
    if length_squared == 0:
        return math.hypot(point[0] - x1, point[1] - y1)
    t = ((point[0] - x1) * dx + (point[1] - y1) * dy) / length_squared
    t = max(0.0, min(1.0, t))
    return math.hypot(point[0] - (x1 + t * dx), point[1] - (y1 + t * dy))


def check_pin_names_inside(symbol: Node, label: str) -> None:
    body = _body_box(symbol)
    if body is None:
        return
    x_min, y_min, x_max, y_max = body
    for pin in iter_lists(symbol, "pin"):
        name_node = first_child(pin, "name")
        name = scalar(name_node, 1) if name_node is not None else None
        if name in (None, "", "~"):
            continue
        end = _pin_inner_end(pin)
        if end is None:
            continue
        if not (x_min - TOLERANCE_MM <= end[0] <= x_max + TOLERANCE_MM):
            raise SymbolStyleError(f"{label}: pin name {name!r} is outside the symbol body")
        if not (y_min - TOLERANCE_MM <= end[1] <= y_max + TOLERANCE_MM):
            raise SymbolStyleError(f"{label}: pin name {name!r} is outside the symbol body")


def check_polarity_marks(symbol: Node, label: str) -> None:
    triangle = _triangle_points(symbol)
    if not triangle:
        return
    for text in iter_lists(symbol, "text"):
        content = scalar(text, 1)
        if content not in {"+", "-"}:
            continue
        point = _pin_inner_end_like(text)
        if point is not None and not _point_in_polygon(point, triangle):
            raise SymbolStyleError(
                f"{label}: polarity mark {content!r} is outside the amplifier triangle"
            )


def _triangle_points(symbol: Node) -> list[Point]:
    for polyline in iter_lists(symbol, "polyline"):
        points = first_child(polyline, "pts")
        if points is None:
            continue
        coords = [
            (x, y)
            for xy in child_lists(points, "xy")
            if (x := _float(scalar(xy, 1))) is not None and (y := _float(scalar(xy, 2))) is not None
        ]
        if len(coords) >= 4 and coords[0] == coords[-1]:
            return coords[:-1]
    return []


def _pin_inner_end_like(node: Node) -> Point | None:
    at = first_child(node, "at")
    if at is None:
        return None
    x = _float(scalar(at, 1))
    y = _float(scalar(at, 2))
    return None if x is None or y is None else (x, y)


def _point_in_polygon(point: Point, polygon: list[Point]) -> bool:
    x, y = point
    inside = False
    for index, (x1, y1) in enumerate(polygon):
        x2, y2 = polygon[(index + 1) % len(polygon)]
        if (y1 > y) != (y2 > y):
            intersection = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < intersection:
                inside = not inside
    return inside


def _shape_box(node: Node) -> Box | None:
    kind = head(node)
    if kind == "rectangle":
        start = first_child(node, "start")
        end = first_child(node, "end")
        if start is None or end is None:
            return None
        coords = [
            (x, y) for point in (start, end) if (xy := _xy(point)) is not None for x, y in [xy]
        ]
        return _box(coords)
    if kind in {"polyline", "polygon"}:
        points = first_child(node, "pts")
        if points is None:
            return None
        coords = [
            (x, y)
            for xy in child_lists(points, "xy")
            if (x := _number(xy, 1)) is not None and (y := _number(xy, 2)) is not None
        ]
        return _box(coords)
    if kind == "circle":
        center = first_child(node, "center")
        radius = _float(child_value(node, "radius"))
        if center is None or radius is None:
            return None
        center_point = _xy(center)
        if center_point is None:
            return None
        x, y = center_point
        return (x - radius, y - radius, x + radius, y + radius)
    return None


def _box(points: list[Point]) -> Box | None:
    if not points:
        return None
    return (
        min(point[0] for point in points),
        min(point[1] for point in points),
        max(point[0] for point in points),
        max(point[1] for point in points),
    )


def _body_box(symbol: Node) -> Box | None:
    boxes = [box for shape in _shapes(symbol) if (box := _shape_box(shape)) is not None]
    if not boxes:
        return None
    return (
        min(box[0] for box in boxes),
        min(box[1] for box in boxes),
        max(box[2] for box in boxes),
        max(box[3] for box in boxes),
    )


def _shapes(symbol: Node) -> list[Node]:
    shapes: list[Node] = []
    for kind in ("rectangle", "polyline", "polygon", "circle", "arc"):
        shapes.extend(iter_lists(symbol, kind))
    return shapes


def check_symbol_legacy(symbol: Node, kind: str, label: str) -> None:
    if kind == CAPACITOR:
        _check_capacitor(symbol, label)
    elif kind == RESISTOR:
        _check_resistor(symbol, label)
    elif kind == DIODE:
        _check_diode(symbol, label)
    elif kind == COAX_CONNECTOR:
        _check_coax_connector(symbol, label)


def check_symbol(symbol: Node, kind: str, label: str) -> None:
    check_symbol_legacy(symbol, kind, label)
    check_pin_visibility(symbol, kind, label)
    if kind in {IC, OPAMP, CONNECTOR, COAX_CONNECTOR}:
        check_pin_names_inside(symbol, label)
    if kind == OPAMP:
        check_polarity_marks(symbol, label)
    if kind in {CAPACITOR, RESISTOR, DIODE, IC, CONNECTOR, COAX_CONNECTOR}:
        check_lead_contact(symbol, label)


def _lib_symbols(root: Node) -> dict[str, Node]:
    symbols: dict[str, Node] = {}
    block = first_child(root, "lib_symbols")
    if block is None:
        return symbols
    for symbol in child_lists(block, "symbol"):
        name = scalar(symbol)
        if name:
            symbols[name] = symbol
    return symbols


def _reference(symbol: Node) -> str:
    for prop in child_lists(symbol, "property"):
        if scalar(prop, 1) == "Reference":
            return scalar(prop, 2) or ""
    return ""


def _placed_parts(root: Node) -> dict[str, str]:
    parts: dict[str, str] = {}
    for symbol in child_lists(root, "symbol"):
        reference = _reference(symbol)
        lib_id = child_value(symbol, "lib_id")
        if reference and not reference.startswith("#") and lib_id:
            parts[reference] = lib_id
    return parts


def _kinds(board_root: Path) -> dict[str, str]:
    kinds: dict[str, str] = {}
    try:
        rows = load_selected(board_root)
    except BomError as exc:
        raise SymbolStyleError(f"{GATE}: {exc}") from exc
    for row in rows:
        kinds[row.ref] = _kind_from_block(row.block)
    return kinds


def check_board_symbols(board_root: Path, *, visual: bool = False) -> None:
    path = board_root / SCHEMATIC_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SymbolStyleError(f"{GATE}: {path} cannot be read: {exc}") from exc
    try:
        root = parse(text)
    except SexprError as exc:
        raise SymbolStyleError(f"{GATE}: {path} is not valid S-expression: {exc}") from exc
    for label in child_lists(root, "label"):
        name = scalar(label)
        if name in {"AGND", "DGND"}:
            raise SymbolStyleError(
                f"{GATE}: net '{name}' uses a plain label; place the ground power symbol"
            )
    symbols = _lib_symbols(root)
    kinds = _kinds(board_root)
    for reference, lib_id in sorted(_placed_parts(root).items()):
        symbol = symbols.get(lib_id)
        if symbol is None:
            continue
        kind = kinds.get(reference) or _kind_from_lib_id(lib_id)
        label = f"{GATE}: {reference} ({lib_id})"
        if visual:
            check_symbol(symbol, kind, label)
        else:
            check_symbol_legacy(symbol, kind, label)


def symbol_kinds_by_lib(board_root: Path, text: str) -> dict[str, str]:
    """Map embedded lib ids to visual kinds using the board BOM grouping."""
    try:
        root = parse(text)
    except SexprError:
        return {}
    try:
        kinds = _kinds(board_root)
    except SymbolStyleError:
        kinds = {}
    result: dict[str, str] = {}
    for reference, lib_id in sorted(_placed_parts(root).items()):
        kind = kinds.get(reference) or _kind_from_lib_id(lib_id)
        result[lib_id] = kind
    return result


def check_candidate_symbols(board_root: Path, text: str, label: str = "candidate") -> None:
    """Apply the visual symbol rules to a generated candidate schematic."""
    try:
        root = parse(text)
    except SexprError as exc:
        raise SymbolStyleError(f"{label}: schematic is not valid S-expression: {exc}") from exc
    symbols = _lib_symbols(root)
    try:
        kinds = _kinds(board_root)
    except SymbolStyleError:
        kinds = {}
    for reference, lib_id in sorted(_placed_parts(root).items()):
        symbol = symbols.get(lib_id)
        if symbol is None:
            continue
        kind = kinds.get(reference) or _kind_from_lib_id(lib_id)
        check_symbol(symbol, kind, f"{label}: {reference} ({lib_id})")


__all__ = [
    "CAPACITOR",
    "COAX_CONNECTOR",
    "CONNECTOR",
    "DIODE",
    "IC",
    "OPAMP",
    "RESISTOR",
    "SCHEMATIC_PATH",
    "SymbolStyleError",
    "check_board_symbols",
    "check_candidate_symbols",
    "check_symbol",
    "check_symbol_legacy",
    "symbol_kinds_by_lib",
]
