from __future__ import annotations

import itertools
import math
import re
from collections import defaultdict
from dataclasses import dataclass

from harness.gates.sexpr import (
    Node,
    SexprError,
    child_lists,
    child_value,
    first_child,
    parse,
    scalar,
)

GATE = "G3"
TOLERANCE_MM = 0.001

Point = tuple[float, float]
PinKey = tuple[str, str]
NodeKey = tuple[int, int]


class WireConnectivityError(Exception):
    """A component pin is not joined to another component by a wire."""


@dataclass(frozen=True)
class ConnectivitySummary:
    pins: int
    wires: int
    junctions: int
    no_connects: int


def check_wire_connectivity(schematic_text: str) -> ConnectivitySummary:
    try:
        root = parse(schematic_text)
    except SexprError as exc:
        raise WireConnectivityError(
            f"{GATE}: design/schematic.kicad_sch is not valid S-expression: {exc}"
        ) from exc
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        raise WireConnectivityError(f"{GATE}: schematic has no lib_symbols block")
    pins = _placed_pins(root, _lib_pins(lib_symbols))
    if not pins:
        raise WireConnectivityError(f"{GATE}: schematic has no placed component pins")
    wires = _wires(root)
    junctions = _positions(root, "junction")
    no_connects = _no_connect_positions(root)

    union = _build_union(pins, wires, junctions)
    floating = _floating_pins(pins, no_connects, union)

    if floating:
        shown = ", ".join(f"{ref}.{pin}" for ref, pin in sorted(floating)[:20])
        more = "" if len(floating) <= 20 else f" (+{len(floating) - 20} more)"
        raise WireConnectivityError(
            f"{GATE}: {len(floating)} component pin(s) are not joined by a wire to "
            f"another component: {shown}{more}. Net labels are annotations, not "
            "connections; wire every on-board pin to another component."
        )
    return ConnectivitySummary(
        pins=len(pins),
        wires=len(wires),
        junctions=len(junctions),
        no_connects=len(no_connects),
    )


def _build_union(
    pins: dict[PinKey, Point],
    wires: list[tuple[Point, Point]],
    junctions: list[Point],
) -> _UnionFind:
    union = _UnionFind()
    for start, end in wires:
        union.union(_key(start), _key(end))
    _union_junctions(union, junctions, wires)
    _union_overlapping_wires(union, wires)
    _union_pins(union, pins, wires)
    return union


def _union_junctions(
    union: _UnionFind, junctions: list[Point], wires: list[tuple[Point, Point]]
) -> None:
    for junction in junctions:
        for start, end in wires:
            if _on_segment(junction, start, end):
                union.union(_key(junction), _key(start))
                union.union(_key(junction), _key(end))


def _union_overlapping_wires(union: _UnionFind, wires: list[tuple[Point, Point]]) -> None:
    for start, end in wires:
        for other_start, other_end in wires:
            if (start, end) == (other_start, other_end):
                continue
            if _on_segment(start, other_start, other_end):
                union.union(_key(start), _key(other_start))
                union.union(_key(start), _key(other_end))
            if _on_segment(end, other_start, other_end):
                union.union(_key(end), _key(other_start))
                union.union(_key(end), _key(other_end))


def _union_pins(
    union: _UnionFind, pins: dict[PinKey, Point], wires: list[tuple[Point, Point]]
) -> None:
    for position in pins.values():
        for start, end in wires:
            if (
                _close(position, start)
                or _close(position, end)
                or _on_segment(position, start, end)
            ):
                union.union(_key(position), _key(start))
                union.union(_key(position), _key(end))
        union.find(_key(position))


def _floating_pins(
    pins: dict[PinKey, Point], no_connects: list[Point], union: _UnionFind
) -> list[PinKey]:
    pins_by_root: dict[NodeKey, list[PinKey]] = defaultdict(list)
    for pin, position in pins.items():
        pins_by_root[union.find(_key(position))].append(pin)

    floating: list[PinKey] = []
    for pin, position in pins.items():
        if any(_close(position, marker) for marker in no_connects):
            continue
        peers = [
            other
            for other in pins_by_root[union.find(_key(position))]
            if other != pin and other[0] != pin[0]
        ]
        if not peers:
            floating.append(pin)
    return floating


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


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _at(node: Node) -> Point | None:
    at = first_child(node, "at")
    if at is None:
        return None
    x = _number(scalar(at, 1))
    y = _number(scalar(at, 2))
    if x is None or y is None:
        return None
    return (x, y)


def _positions(root: Node, name: str) -> list[Point]:
    positions: list[Point] = []
    for node in child_lists(root, name):
        position = _at(node)
        if position is not None:
            positions.append(position)
    return positions


def _no_connect_positions(root: Node) -> list[Point]:
    positions = _positions(root, "no_connect")
    for name in ("label", "text"):
        for node in child_lists(root, name):
            if (scalar(node, 1) or "").strip().upper() == "NC":
                position = _at(node)
                if position is not None:
                    positions.append(position)
    return positions


def _xy(node: Node) -> Point | None:
    x = _number(scalar(node, 1))
    y = _number(scalar(node, 2))
    if x is None or y is None:
        return None
    return (x, y)


def _wires(root: Node) -> list[tuple[Point, Point]]:
    segments: list[tuple[Point, Point]] = []
    for wire in child_lists(root, "wire"):
        points = first_child(wire, "pts")
        if points is None:
            continue
        coords = [_xy(xy) for xy in child_lists(points, "xy")]
        valid = [coord for coord in coords if coord is not None]
        for start, end in itertools.pairwise(valid):
            segments.append((start, end))
    return segments


def _sub_unit(name: str | None) -> int | None:
    match = re.search(r"_(\d+)_(\d+)$", name or "")
    return int(match.group(1)) if match else None


def _lib_pins(lib_symbols: Node) -> dict[str, list[tuple[str, float, float, int | None]]]:
    result: dict[str, list[tuple[str, float, float, int | None]]] = {}
    for symbol in child_lists(lib_symbols, "symbol"):
        name = scalar(symbol, 1)
        if not name:
            continue
        pins: list[tuple[str, float, float, int | None]] = []
        for sub in child_lists(symbol, "symbol"):
            unit = _sub_unit(scalar(sub, 1))
            for pin in child_lists(sub, "pin"):
                number = child_value(pin, "number")
                at = first_child(pin, "at")
                if not number or at is None:
                    continue
                x = _number(scalar(at, 1))
                y = _number(scalar(at, 2))
                if x is None or y is None:
                    continue
                pins.append((number, x, y, unit))
        result[name] = pins
    return result


def _transform(lx: float, ly: float, angle: int, mirror: str | None) -> Point:
    """Place a symbol-local point with KiCad's mirror-then-rotate transform.

    The matrices are the ones KiCad stores for each orientation. The earlier
    table applied the rotation before the mirror, so a mirrored symbol (the BNC
    connector, the op-amp units) landed its pins beside the router's correctly
    drawn wires and the geometry gate reported false dangling ends.
    """
    normal = {
        0: (1.0, 0.0, 0.0, -1.0),
        90: (0.0, -1.0, -1.0, 0.0),
        180: (-1.0, 0.0, 0.0, 1.0),
        270: (0.0, 1.0, 1.0, 0.0),
    }
    mirrored_x = {
        0: (1.0, 0.0, 0.0, 1.0),
        90: (0.0, -1.0, 1.0, 0.0),
        180: (-1.0, 0.0, 0.0, -1.0),
        270: (0.0, 1.0, -1.0, 0.0),
    }
    mirrored_y = {
        0: (-1.0, 0.0, 0.0, -1.0),
        90: (0.0, 1.0, -1.0, 0.0),
        180: (1.0, 0.0, 0.0, -1.0),
        270: (0.0, -1.0, 1.0, 0.0),
    }
    tables = {None: normal, "x": mirrored_x, "y": mirrored_y}
    table = tables.get(mirror)
    if table is None:
        raise WireConnectivityError(f"{GATE}: unsupported symbol mirror '{mirror}'")
    transform = table.get(angle % 360)
    if transform is None:
        raise WireConnectivityError(f"{GATE}: unsupported symbol rotation {angle} degrees")
    a, b, c, d = transform
    return (a * lx + b * ly, c * lx + d * ly)


def _placed_pins(
    root: Node, lib_pins: dict[str, list[tuple[str, float, float, int | None]]]
) -> dict[PinKey, Point]:
    pins: dict[PinKey, Point] = {}
    for symbol in child_lists(root, "symbol"):
        lib_id = child_value(symbol, "lib_id")
        at = first_child(symbol, "at")
        if not lib_id or at is None:
            continue
        px = _number(scalar(at, 1))
        py = _number(scalar(at, 2))
        angle = _number(scalar(at, 3) or "0")
        if px is None or py is None or angle is None:
            continue
        reference = _reference(symbol)
        if not reference:
            continue
        unit = int(child_value(symbol, "unit") or "1")
        mirror_node = first_child(symbol, "mirror")
        mirror = scalar(mirror_node, 1) if mirror_node is not None else None
        for number, lx, ly, pin_unit in lib_pins.get(lib_id, []):
            if pin_unit not in (None, 0, unit):
                continue
            dx, dy = _transform(lx, ly, int(angle), mirror)
            pins[(reference, number)] = (px + dx, py + dy)
    return pins


def _key(point: Point) -> NodeKey:
    return (round(point[0] / TOLERANCE_MM), round(point[1] / TOLERANCE_MM))


def _close(left: Point, right: Point) -> bool:
    return abs(left[0] - right[0]) <= TOLERANCE_MM and abs(left[1] - right[1]) <= TOLERANCE_MM


def _on_segment(point: Point, start: Point, end: Point) -> bool:
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    length = math.hypot(dx, dy)
    if length == 0:
        return _close(point, start)
    cross = dx * (point[1] - start[1]) - dy * (point[0] - start[0])
    if abs(cross) / length > TOLERANCE_MM:
        return False
    dot = (point[0] - start[0]) * dx + (point[1] - start[1]) * dy
    return -TOLERANCE_MM <= dot <= length * length + TOLERANCE_MM


class _UnionFind:
    def __init__(self) -> None:
        self._parent: dict[NodeKey, NodeKey] = {}

    def find(self, key: NodeKey) -> NodeKey:
        self._parent.setdefault(key, key)
        while self._parent[key] != key:
            self._parent[key] = self._parent[self._parent[key]]
            key = self._parent[key]
        return key

    def union(self, left: NodeKey, right: NodeKey) -> None:
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root != right_root:
            self._parent[right_root] = left_root


build_union = _build_union
close_point = _close
library_pins = _lib_pins
no_connect_positions = _no_connect_positions
on_segment = _on_segment
placed_pins = _placed_pins
point_key = _key
positions = _positions
transform_point = _transform
wires = _wires


__all__ = [
    "GATE",
    "TOLERANCE_MM",
    "ConnectivitySummary",
    "WireConnectivityError",
    "build_union",
    "check_wire_connectivity",
    "close_point",
    "library_pins",
    "no_connect_positions",
    "on_segment",
    "placed_pins",
    "point_key",
    "positions",
    "transform_point",
    "wires",
]
