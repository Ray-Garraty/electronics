from __future__ import annotations

import itertools
import math
from pathlib import Path

from harness.gates.bom import BomError, load_selected
from harness.gates.sexpr import (
    Node,
    SexprError,
    child_lists,
    child_value,
    first_child,
    iter_lists,
    parse,
    scalar,
)

GATE = "G3"
SCHEMATIC_PATH = Path("design") / "schematic.kicad_sch"

Point = tuple[float, float]
Segment = tuple[Point, Point]

CAPACITOR = "capacitor"
RESISTOR = "resistor"
DIODE = "diode"
OPAMP = "opamp"
IC = "ic"
CONNECTOR = "connector"
NET_TIE = "net_tie"
UNKNOWN = "unknown"

_PARALLEL_EPSILON = 1e-6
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
    if value.startswith(("header", "connector", "bnc", "banana", "jack")):
        return CONNECTOR
    if value in {"net_tie", "nettie"}:
        return NET_TIE
    return UNKNOWN


def _kind_from_lib_id(lib_id: str) -> str:
    name = lib_id.rsplit(":", 1)[-1].upper()
    if name in {"NET_TIE", "NETTIE_2"} or name.startswith("NET_TIE"):
        return NET_TIE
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


def check_symbol(symbol: Node, kind: str, label: str) -> None:
    if kind == CAPACITOR:
        _check_capacitor(symbol, label)
    elif kind == RESISTOR:
        _check_resistor(symbol, label)
    elif kind == DIODE:
        _check_diode(symbol, label)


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


def check_board_symbols(board_root: Path) -> None:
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
        check_symbol(symbol, kind, f"{GATE}: {reference} ({lib_id})")


__all__ = [
    "CAPACITOR",
    "CONNECTOR",
    "DIODE",
    "IC",
    "OPAMP",
    "RESISTOR",
    "SCHEMATIC_PATH",
    "SymbolStyleError",
    "check_board_symbols",
    "check_symbol",
]
