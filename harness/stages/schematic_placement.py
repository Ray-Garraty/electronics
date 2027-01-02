# pyright: reportPrivateUsage=false
from __future__ import annotations

import math
import re
import statistics
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from itertools import pairwise
from typing import cast

from harness.gates.circuit import CanonicalCircuit
from harness.gates.connectivity import library_pins, placed_pins, transform_point
from harness.gates.schematic import body_boxes_for
from harness.gates.schematic_geometry import (
    _boxes_overlap,
    _instance_ref,
    _label_box,
    _property_text_items,
    _segment_enters_box,
    _symbol_body_boxes,
    _text_items,
    _TextItem,
)
from harness.gates.sexpr import (
    Node,
    child_lists,
    child_value,
    first_child,
    head,
    parse,
    quote,
    scalar,
)
from harness.gates.symbol_style import RESISTOR, kind_from_lib_id

GRID = 1.27
_AT_RE = re.compile(r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)( -?\d+(?:\.\d+)?)?\)")
_XY_RE = re.compile(r"\(xy (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)")
_WIRE_RE = re.compile(r"(?m)^\t\(wire\n.*?\n\t\)\n", re.DOTALL)
_LABEL_RE = re.compile(r"(?m)^\t\((?:global_)?label\b.*?\n\t\)\n", re.DOTALL)
_SYMBOL_RE = re.compile(r"(?m)^\t\(symbol\n")
_RECT_RE = re.compile(r"(?m)^\t\(rectangle\b")
_TOP_RE = re.compile(r"(?m)^\t\(")
_RECT_COORDS_RE = re.compile(
    r"\(rectangle\s+\(start -?\d+(?:\.\d+)? -?\d+(?:\.\d+)?\)\s+"
    r"\(end -?\d+(?:\.\d+)? -?\d+(?:\.\d+)?\)"
)
_MOVABLE_KINDS = frozenset(
    {"wire", "symbol", "label", "global_label", "junction", "no_connect", "text"}
)
_SAFE_X1 = 22
_SAFE_X2 = 316
_SAFE_Y1 = 22
_SAFE_Y2 = 170
_COLUMN_GAP = 4
_ROW_GAP = 8
_COLUMN_GAP_MAX = 24
_ROW_GAP_MAX = 24
_TITLE_BASE_DX = 2.0
_TITLE_BASE_DY = 2.0
_WireBlock = tuple[int, int, str, tuple[float, float], tuple[float, float]]


class SchematicPlacementError(Exception):
    """The generated schematic cannot satisfy the declared block placement."""


@dataclass(frozen=True)
class _DividerPair:
    upper: str
    lower: str
    mid_net: str
    top_net: str
    bottom_net: str
    upper_top_pin: str
    upper_mid_pin: str
    lower_mid_pin: str
    lower_bottom_pin: str


def _num(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _block_end(text: str, start: int) -> int:
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        ch = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return index + 1
    return len(text)


def _symbol_blocks(text: str) -> dict[str, tuple[int, int, str]]:
    blocks: dict[str, tuple[int, int, str]] = {}
    for match in _SYMBOL_RE.finditer(text):
        start = match.start() + 1
        end = _block_end(text, start)
        block = text[start:end]
        ref_match = re.search(r'\(property "Reference" "([^"]+)"', block)
        if ref_match:
            blocks[ref_match.group(1)] = (start, end, block)
    return blocks


def _shift_block(block: str, dx: float, dy: float) -> str:
    def shift(match: re.Match[str]) -> str:
        x = float(match.group(1)) + dx
        y = float(match.group(2)) + dy
        angle = match.group(3) or ""
        return f"(at {_num(x)} {_num(y)}{angle})"

    return _AT_RE.sub(shift, block)


def _wire_blocks(text: str) -> list[tuple[int, int, str, tuple[float, float], tuple[float, float]]]:
    records: list[tuple[int, int, str, tuple[float, float], tuple[float, float]]] = []
    for match in _WIRE_RE.finditer(text):
        block = match.group(0)
        pts = re.search(
            r"\(pts \(xy (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\) "
            r"\(xy (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)\)",
            block,
        )
        if not pts:
            continue
        start = (float(pts.group(1)), float(pts.group(2)))
        end = (float(pts.group(3)), float(pts.group(4)))
        records.append((match.start(), match.end(), block, start, end))
    return records


def _shift_wire_block(block: str, dx: float, dy: float) -> str:
    def shift(match: re.Match[str]) -> str:
        x1 = float(match.group(1)) + dx
        y1 = float(match.group(2)) + dy
        x2 = float(match.group(3)) + dx
        y2 = float(match.group(4)) + dy
        return f"(pts (xy {_num(x1)} {_num(y1)}) (xy {_num(x2)} {_num(y2)}))"

    return re.sub(
        r"\(pts \(xy (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\) "
        r"\(xy (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)\)",
        shift,
        block,
    )


def _attached_power_replacements(  # noqa: C901
    text: str,
    part_pins: list[tuple[float, float]],
    dx: float,
    dy: float,
) -> list[tuple[int, int, str]]:
    root = parse(text)
    lib = first_child(root, "lib_symbols")
    if lib is None:
        return []
    pins_by_ref: dict[str, list[tuple[float, float]]] = {}
    for (ref, _pin), point in placed_pins(root, library_pins(lib)).items():
        if ref.startswith("#"):
            pins_by_ref.setdefault(ref, []).append(point)
    symbols = _symbol_blocks(text)
    wires = _wire_blocks(text)
    power_refs: set[str] = set()
    wire_spans: set[tuple[int, int]] = set()
    for start, end, _block, left, right in wires:
        touches_part = any(
            (_close(left[0], pin[0]) and _close(left[1], pin[1]))
            or (_close(right[0], pin[0]) and _close(right[1], pin[1]))
            for pin in part_pins
        )
        if not touches_part:
            continue
        for ref, ref_pins in pins_by_ref.items():
            if any(
                (_close(left[0], pin[0]) and _close(left[1], pin[1]))
                or (_close(right[0], pin[0]) and _close(right[1], pin[1]))
                for pin in ref_pins
            ):
                power_refs.add(ref)
                wire_spans.add((start, end))
                break
    replacements: list[tuple[int, int, str]] = []
    for ref in sorted(power_refs):
        if ref in symbols:
            start, end, block = symbols[ref]
            replacements.append((start, end, _shift_block(block, dx, dy)))
    for start, end, block, _left, _right in wires:
        if (start, end) in wire_spans:
            replacements.append((start, end, _shift_wire_block(block, dx, dy)))
    return replacements


def _close(a: float, b: float) -> bool:
    return abs(a - b) < 1e-6


def _on_segment(
    point: tuple[float, float], segment: tuple[tuple[float, float], tuple[float, float]]
) -> bool:
    (x1, y1), (x2, y2) = segment
    px, py = point
    if _close(y1, y2):
        return _close(py, y1) and min(x1, x2) - 1e-6 <= px <= max(x1, x2) + 1e-6
    if _close(x1, x2):
        return _close(px, x1) and min(y1, y2) - 1e-6 <= py <= max(y1, y2) + 1e-6
    return False


def _strict_interior(
    point: tuple[float, float], segment: tuple[tuple[float, float], tuple[float, float]]
) -> bool:
    (x1, y1), (x2, y2) = segment
    px, py = point
    if _close(y1, y2):
        return _close(py, y1) and min(x1, x2) + 1e-6 < px < max(x1, x2) - 1e-6
    if _close(x1, x2):
        return _close(px, x1) and min(y1, y2) + 1e-6 < py < max(y1, y2) - 1e-6
    return False


def _collinear_overlap(
    left: tuple[tuple[float, float], tuple[float, float]],
    right: tuple[tuple[float, float], tuple[float, float]],
) -> bool:
    (lx1, ly1), (lx2, ly2) = left
    (rx1, ry1), (rx2, ry2) = right
    if _close(ly1, ly2) and _close(ry1, ry2) and _close(ly1, ry1):
        return max(min(lx1, lx2), min(rx1, rx2)) <= min(max(lx1, lx2), max(rx1, rx2)) + 1e-6
    if _close(lx1, lx2) and _close(rx1, rx2) and _close(lx1, rx1):
        return max(min(ly1, ly2), min(ry1, ry2)) <= min(max(ly1, ly2), max(ry1, ry2)) + 1e-6
    return False


def _perpendicular_cross(
    left: tuple[tuple[float, float], tuple[float, float]],
    right: tuple[tuple[float, float], tuple[float, float]],
) -> tuple[float, float] | None:
    (lx1, ly1), (lx2, ly2) = left
    (rx1, ry1), (rx2, ry2) = right
    if _close(ly1, ly2) and _close(rx1, rx2):
        return (rx1, ly1)
    if _close(lx1, lx2) and _close(ry1, ry2):
        return (lx1, ry1)
    return None


def _segment_conflicts(
    segment: tuple[tuple[float, float], tuple[float, float]],
    existing: list[tuple[tuple[float, float], tuple[float, float]]],
    foreign_pins: list[tuple[float, float]],
) -> bool:
    for pin in foreign_pins:
        if _on_segment(pin, segment):
            return True
    for other in existing:
        if _collinear_overlap(segment, other):
            return True
        cross = _perpendicular_cross(segment, other)
        if (
            cross is not None
            and _on_segment(cross, segment)
            and _on_segment(cross, other)
            and not (_strict_interior(cross, segment) and _strict_interior(cross, other))
        ):
            return True
    return False


def _route(
    start: tuple[float, float],
    end: tuple[float, float],
    existing: list[tuple[tuple[float, float], tuple[float, float]]],
    foreign_pins: list[tuple[float, float]],
) -> list[tuple[tuple[float, float], tuple[float, float]]] | None:
    if start[0] > end[0]:
        start, end = end, start
    if _close(start[1], end[1]):
        segment = (start, end)
        if _segment_conflicts(segment, existing, foreign_pins):
            return None
        return [segment]
    min_x = min(start[0], end[0])
    max_x = max(start[0], end[0])
    lane_start = round(min_x / GRID) + 1
    lane_end = round(max_x / GRID)
    for lane_index in range(lane_start, lane_end):
        lane_x = lane_index * GRID
        segments = [
            (start, (lane_x, start[1])),
            ((lane_x, start[1]), (lane_x, end[1])),
            ((lane_x, end[1]), end),
        ]
        if any(_segment_conflicts(seg, existing, foreign_pins) for seg in segments):
            continue
        vertices = [(lane_x, start[1]), (lane_x, end[1])]
        if any(any(_on_segment(vertex, other) for other in existing) for vertex in vertices):
            continue
        return segments
    return None


def _divider_pairs(circuit: CanonicalCircuit) -> list[_DividerPair]:  # noqa: C901
    pin_net: dict[tuple[str, str], str] = {}
    for net, nodes in circuit.nets.items():
        for ref, pin in nodes:
            pin_net[(ref, pin)] = net
    resistors: dict[str, dict[str, str]] = {}
    for ref, part in sorted(circuit.parts.items()):
        if len(part.pins) != 2 or kind_from_lib_id(part.symbol) != RESISTOR:
            continue
        nets = {pin: pin_net.get((ref, pin)) for pin in sorted(part.pins)}
        if all(net is not None for net in nets.values()):
            resistors[ref] = {pin: str(net) for pin, net in nets.items()}
    pairs: list[_DividerPair] = []
    used: set[str] = set()
    for upper in sorted(resistors):
        if upper in used:
            continue
        for lower in sorted(resistors):
            if lower == upper or lower in used:
                continue
            shared = [
                (up_pin, lo_pin, up_net)
                for up_pin, up_net in resistors[upper].items()
                for lo_pin, lo_net in resistors[lower].items()
                if up_net == lo_net
            ]
            if len(shared) != 1:
                continue
            up_mid_pin, lo_mid_pin, mid_net = shared[0]
            up_top_pin = next(pin for pin in resistors[upper] if pin != up_mid_pin)
            lo_bottom_pin = next(pin for pin in resistors[lower] if pin != lo_mid_pin)
            top_net = resistors[upper][up_top_pin]
            bottom_net = resistors[lower][lo_bottom_pin]
            if circuit.rails.get(bottom_net) != "gnd":
                continue
            if circuit.rails.get(top_net) == "gnd":
                continue
            pairs.append(
                _DividerPair(
                    upper=upper,
                    lower=lower,
                    mid_net=mid_net,
                    top_net=top_net,
                    bottom_net=bottom_net,
                    upper_top_pin=up_top_pin,
                    upper_mid_pin=up_mid_pin,
                    lower_mid_pin=lo_mid_pin,
                    lower_bottom_pin=lo_bottom_pin,
                )
            )
            used.add(upper)
            used.add(lower)
            break
    return pairs


def _divider_receiver(
    circuit: CanonicalCircuit,
    pair: _DividerPair,
    pins: Mapping[tuple[str, str], tuple[float, float]],
    axis_x: float,
) -> tuple[str, str, tuple[float, float]] | None:
    candidates: list[tuple[int, float, str, str, tuple[float, float]]] = []
    for ref, pin in circuit.nets.get(pair.mid_net, ()):
        if ref in (pair.upper, pair.lower) or ref.startswith("#"):
            continue
        point = pins.get((ref, pin))
        if point is None:
            continue
        candidates.append(
            (
                0 if point[0] > axis_x + 1e-6 else 1,
                abs(point[0] - axis_x),
                ref,
                pin,
                point,
            )
        )
    if not candidates:
        return None
    _side, _distance, ref, pin, point = min(candidates, key=lambda item: item[:4])
    return (ref, pin, point)


def _local_pin_points(
    library: Mapping[str, list[tuple[str, float, float, int | None]]],
    ref: str,
    circuit: CanonicalCircuit,
) -> dict[str, tuple[float, float]]:
    lib_id = circuit.parts[ref].symbol
    return {number: (x, y) for number, x, y, _unit in library.get(lib_id, ())}


def _symbol_placement(block: str) -> tuple[tuple[float, float], int, str | None]:
    at = _AT_RE.search(block)
    if at is None:
        raise SchematicPlacementError("Stage 3: symbol block has no placement position")
    x = float(at.group(1))
    y = float(at.group(2))
    angle_text = (at.group(3) or "").strip()
    angle = int(float(angle_text or "0"))
    mirror_match = re.search(r"\(mirror ([xy])\)", block)
    mirror = mirror_match.group(1) if mirror_match is not None else None
    return (x, y), angle, mirror


def _set_symbol_orientation(block: str, angle: int, mirror: str | None) -> str:
    at = _AT_RE.search(block)
    if at is None:
        raise SchematicPlacementError("Stage 3: symbol block has no placement position")
    x = float(at.group(1))
    y = float(at.group(2))
    block = block[: at.start()] + f"(at {_num(x)} {_num(y)} {angle})" + block[at.end() :]
    block = re.sub(r"(?m)^\t\t\(mirror [xy]\)\n", "", block, count=1)
    if mirror is not None:
        at = _AT_RE.search(block)
        if at is None:
            raise SchematicPlacementError("Stage 3: symbol block lost its placement position")
        block = block[: at.end()] + f"\n\t\t(mirror {mirror})" + block[at.end() :]
    return block


def _set_property_at(block: str, name: str, x: float, y: float) -> str:
    pattern = re.compile(
        r'(\(property "'
        + re.escape(name)
        + r'" "(?:[^"\\]|\\.)*" \(at )'
        + r"(-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)(?: -?\d+(?:\.\d+)?)?\)"
    )
    updated, count = pattern.subn(
        lambda match: f"{match.group(1)}{_num(x)} {_num(y)} 0)", block, count=1
    )
    if count != 1:
        raise SchematicPlacementError(f"Stage 3: resistor symbol is missing property '{name}'")
    return updated


def _reposition_resistor_properties(block: str, origin: tuple[float, float], side: float) -> str:
    block = _set_property_at(block, "Reference", origin[0] + side * 4.6 * GRID, origin[1] - GRID)
    return _set_property_at(block, "Value", origin[0] + side * 4.6 * GRID, origin[1] + GRID)


def _vertical_transform(
    local_pins: Mapping[str, tuple[float, float]], top_pin: str, bottom_pin: str
) -> tuple[int, str | None, tuple[float, float], tuple[float, float]] | None:
    if top_pin not in local_pins or bottom_pin not in local_pins:
        return None
    top_local = local_pins[top_pin]
    bottom_local = local_pins[bottom_pin]
    for mirror in (None, "x", "y"):
        for angle in (0, 180, 90, 270):
            top = transform_point(top_local[0], top_local[1], angle, mirror)
            bottom = transform_point(bottom_local[0], bottom_local[1], angle, mirror)
            if _close(top[0], bottom[0]) and top[1] < bottom[1]:
                return angle, mirror, top, bottom
    return None


def _divider_vertical_placement(
    block: str,
    local_pins: Mapping[str, tuple[float, float]],
    top_pin: str,
    bottom_pin: str,
    ref: str,
) -> tuple[tuple[float, float], int, str | None, tuple[float, float], tuple[float, float], bool]:
    origin, angle, mirror = _symbol_placement(block)
    top = transform_point(*local_pins[top_pin], angle, mirror)
    bottom = transform_point(*local_pins[bottom_pin], angle, mirror)
    if _close(top[0], bottom[0]) and top[1] < bottom[1]:
        return origin, angle, mirror, top, bottom, False
    found = _vertical_transform(local_pins, top_pin, bottom_pin)
    if found is None:
        raise SchematicPlacementError(
            f"Stage 3: resistor {ref} cannot be oriented as a vertical divider"
        )
    angle, mirror, top, bottom = found
    return origin, angle, mirror, top, bottom, True


def _stack_dividers(  # noqa: C901
    text: str,
    layout: Mapping[str, object],
    circuit: CanonicalCircuit,
    affected: set[str] | None = None,
    affected_points: set[tuple[float, float]] | None = None,
) -> str:
    pairs = _divider_pairs(circuit)
    if not pairs:
        return text
    for pair in pairs:
        root = parse(text)
        lib = first_child(root, "lib_symbols")
        if lib is None:
            return text
        library = library_pins(lib)
        pins = placed_pins(root, library)
        boxes = dict(body_boxes_for(root, lib))
        blocks = _symbol_blocks(text)
        if pair.upper not in blocks or pair.lower not in blocks:
            continue
        if pair.upper not in boxes or pair.lower not in boxes:
            continue
        required = (
            (pair.upper, pair.upper_top_pin),
            (pair.upper, pair.upper_mid_pin),
            (pair.lower, pair.lower_mid_pin),
            (pair.lower, pair.lower_bottom_pin),
        )
        if any(key not in pins for key in required):
            continue
        upper_local = _local_pin_points(library, pair.upper, circuit)
        lower_local = _local_pin_points(library, pair.lower, circuit)
        if not upper_local or not lower_local:
            continue
        upper_place = _divider_vertical_placement(
            blocks[pair.upper][2],
            upper_local,
            pair.upper_top_pin,
            pair.upper_mid_pin,
            pair.upper,
        )
        lower_place = _divider_vertical_placement(
            blocks[pair.lower][2],
            lower_local,
            pair.lower_mid_pin,
            pair.lower_bottom_pin,
            pair.lower,
        )
        upper_old = upper_place[0]
        upper_mid_off = upper_place[4]
        upper_changed = upper_place[5]
        lower_old = lower_place[0]
        lower_mid_off = lower_place[3]
        lower_changed = lower_place[5]
        axis_x = round(upper_old[0] / GRID) * GRID
        receiver = _divider_receiver(circuit, pair, pins, axis_x)
        if receiver is None:
            mid_y = round((pins[required[0]][1] + pins[required[2]][1]) / 2.0 / GRID) * GRID
        else:
            mid_y = receiver[2][1]
        gap = 2 * GRID if len(circuit.nets.get(pair.mid_net, ())) > 2 else 0.0
        upper_target = (
            axis_x - upper_mid_off[0],
            mid_y - gap / 2.0 - upper_mid_off[1],
        )
        lower_target = (
            axis_x - lower_mid_off[0],
            mid_y + gap / 2.0 - lower_mid_off[1],
        )
        upper_dx = upper_target[0] - upper_old[0]
        upper_dy = upper_target[1] - upper_old[1]
        lower_dx = lower_target[0] - lower_old[0]
        lower_dy = lower_target[1] - lower_old[1]
        _items, frames = _parse_groups(text, layout)
        replacements: list[tuple[int, int, str]] = []
        for ref, dx, dy, place, target, changed in (
            (
                pair.upper,
                upper_dx,
                upper_dy,
                upper_place,
                upper_target,
                upper_changed,
            ),
            (
                pair.lower,
                lower_dx,
                lower_dy,
                lower_place,
                lower_target,
                lower_changed,
            ),
        ):
            start, end, block = blocks[ref]
            if affected is not None and (dx or dy or changed):
                for net_name, nodes in circuit.nets.items():
                    if net_name in circuit.rails or not any(node[0] == ref for node in nodes):
                        continue
                    affected.add(net_name)
                    if affected_points is not None:
                        for node_ref, node_pin in nodes:
                            if node_ref != ref:
                                continue
                            point = pins.get((node_ref, node_pin))
                            if point is not None:
                                affected_points.add(point)
            updated = _shift_block(block, dx, dy)
            if changed:
                angle, mirror = place[1], place[2]
                updated = _set_symbol_orientation(updated, angle, mirror)
                box = boxes[ref]
                cx = (box[0] + box[2]) / 2.0
                cy = (box[1] + box[3]) / 2.0
                frame = next(
                    (f for f in frames.values() if f.contains((cx, cy))),
                    None,
                )
                side = 1.0 if frame is None or target[0] < (frame.x1 + frame.x2) / 2.0 else -1.0
                updated = _reposition_resistor_properties(updated, target, side)
            replacements.append((start, end, updated))
        upper_pins = [point for (ref, _pin), point in pins.items() if ref == pair.upper]
        lower_pins = [point for (ref, _pin), point in pins.items() if ref == pair.lower]
        replacements.extend(_attached_power_replacements(text, upper_pins, upper_dx, upper_dy))
        replacements.extend(_attached_power_replacements(text, lower_pins, lower_dx, lower_dy))
        text = _apply_replacements(text, replacements)
        new_root = parse(text)
        new_lib = first_child(new_root, "lib_symbols")
        if new_lib is None:
            return text
        new_boxes = dict(body_boxes_for(new_root, new_lib))
        if pair.upper not in new_boxes or pair.lower not in new_boxes:
            continue
        old_body = (
            min(boxes[pair.upper][0], boxes[pair.lower][0]),
            min(boxes[pair.upper][1], boxes[pair.lower][1]),
            max(boxes[pair.upper][2], boxes[pair.lower][2]),
            max(boxes[pair.upper][3], boxes[pair.lower][3]),
        )
        new_body = (
            min(new_boxes[pair.upper][0], new_boxes[pair.lower][0]),
            min(new_boxes[pair.upper][1], new_boxes[pair.lower][1]),
            max(new_boxes[pair.upper][2], new_boxes[pair.lower][2]),
            max(new_boxes[pair.upper][3], new_boxes[pair.lower][3]),
        )
        text = _expand_group_frame(text, old_body, new_body)
    return text


def _divider_tap(
    circuit: CanonicalCircuit,
    pair: _DividerPair,
    pins: Mapping[tuple[str, str], tuple[float, float]],
    group_keys: set[tuple[str, str]],
) -> (
    tuple[
        list[tuple[tuple[float, float], tuple[float, float]]],
        tuple[float, float],
        set[tuple[str, str]],
    ]
    | None
):
    upper_mid = pins.get((pair.upper, pair.upper_mid_pin))
    lower_mid = pins.get((pair.lower, pair.lower_mid_pin))
    if upper_mid is None or lower_mid is None:
        return None
    if not _close(upper_mid[0], lower_mid[0]) or upper_mid[1] >= lower_mid[1]:
        return None
    receiver = _divider_receiver(circuit, pair, pins, upper_mid[0])
    if receiver is None:
        return None
    rec_ref, rec_pin, rec_point = receiver
    tap_keys = {
        (pair.upper, pair.upper_mid_pin),
        (pair.lower, pair.lower_mid_pin),
        (rec_ref, rec_pin),
    }
    if not tap_keys.issubset(group_keys):
        return None
    midpoint = (upper_mid[0], (upper_mid[1] + lower_mid[1]) / 2.0)
    if not _close(midpoint[1], rec_point[1]):
        return None
    if _close(midpoint[0], rec_point[0]):
        return None
    segments = [
        (upper_mid, midpoint),
        (midpoint, lower_mid),
        (midpoint, rec_point),
    ]
    return (
        [
            segment
            for segment in segments
            if not _close(segment[0][0], segment[1][0]) or not _close(segment[0][1], segment[1][1])
        ],
        midpoint,
        tap_keys,
    )


def _junction_element(net: str, point: tuple[float, float]) -> str:
    token = uuid.uuid5(uuid.NAMESPACE_URL, f"harness-placement-junction:{net}:{point}")
    return (
        f"\t(junction (at {_num(point[0])} {_num(point[1])})\n"
        "\t\t(diameter 0)\n"
        "\t\t(color 0 0 0 0)\n"
        f'\t\t(uuid "{token}")\n'
        "\t)\n"
    )


def _wire_element(
    net: str,
    index: int,
    start: tuple[float, float],
    end: tuple[float, float],
) -> str:
    token = uuid.uuid5(uuid.NAMESPACE_URL, f"harness-placement:{net}:{index}:{start}:{end}")
    return (
        "\t(wire\n"
        f"\t\t(pts (xy {_num(start[0])} {_num(start[1])}) (xy {_num(end[0])} {_num(end[1])}))\n"
        "\t\t(stroke (width 0.254) (type default) (color 0 0 0 1))\n"
        f'\t\t(uuid "{token}")\n'
        "\t)\n"
    )


def _label_side(justify: str) -> str:
    return "right" if "right" in justify.split() else "left"


def _label_element(
    net: str,
    point: tuple[float, float],
    index: int,
    justify: str = "left",
) -> str:
    side = _label_side(justify)
    angle = 180 if side == "right" else 0
    token = uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"harness-placement-label:{net}:{index}:{point}:{side}",
    )
    return (
        f'\t(global_label "{net}" (shape passive) '
        f"(at {_num(point[0])} {_num(point[1])} {angle}) (fields_autoplaced yes)\n"
        f"\t\t(effects (font (size 1.27 1.27) (thickness 0.2)) (justify {side}))\n"
        f'\t\t(uuid "{token}")\n'
        f'\t\t(property "Intersheetrefs" "${{INTERSHEET_REFS}}" '
        f"(at {_num(point[0])} {_num(point[1])} 0)\n"
        "\t\t\t(effects (font (size 1.27 1.27)) hide)\n"
        "\t\t)\n"
        "\t)\n"
    )


def _label_point(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
) -> tuple[float, float]:
    horizontal = [seg for seg in segments if _close(seg[0][1], seg[1][1])]
    chosen = max(horizontal or segments, key=lambda seg: abs(seg[1][0] - seg[0][0]))
    (x1, y1), (x2, _y2) = chosen
    target = x1 + 0.25 * (x2 - x1)
    grid_x = round(target / GRID) * GRID
    low, high = min(x1, x2), max(x1, x2)
    if not (low + GRID * 0.5 <= grid_x <= high - GRID * 0.5):
        grid_x = target
    return (grid_x, y1)


def _global_label_box(
    text: str,
    point: tuple[float, float],
    justify: str = "left",
) -> tuple[float, float, float, float]:
    side = _label_side(justify)
    base = _label_box(text, point, 180.0 if side == "right" else 0.0, side, "global_label")
    width = (base[2] - base[0]) * 1.45
    height = GRID * 2.07
    x, y = point
    if side == "right":
        return (x - width, y - height / 2.0, x, y + height / 2.0)
    return (x, y - height / 2.0, x + width, y + height / 2.0)


def _label_box_at(
    text: str,
    point: tuple[float, float],
    justify: str = "left",
) -> tuple[float, float, float, float]:
    return _global_label_box(text, point, justify)


def _existing_label_boxes(text: str) -> list[tuple[float, float, float, float]]:
    boxes: list[tuple[float, float, float, float]] = []
    for match in _LABEL_RE.finditer(text):
        block = match.group(0)
        name = re.search(r'\((?:global_)?label "([^"]+)"', block)
        at = re.search(r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)( -?\d+(?:\.\d+)?)?\)", block)
        if name is None or at is None:
            continue
        kind = "global_label" if "global_label" in block[:20] else "label"
        justify = re.search(r"\(justify ([^)]+)\)", block)
        token = justify.group(1) if justify is not None else ""
        angle = float(at.group(3) or "0") if at.group(3) is not None else 0.0
        point = (float(at.group(1)), float(at.group(2)))
        if kind == "global_label":
            side = "right" if angle in (180.0, 360.0) or "right" in token.split() else "left"
            boxes.append(_global_label_box(name.group(1), point, side))
        else:
            boxes.append(_label_box(name.group(1), point, angle, token, kind))
    return boxes


def _pin_text_zones(
    pins: Mapping[tuple[str, str], tuple[float, float]],
    bodies: Mapping[str, list[tuple[float, float, float, float]]],
) -> list[tuple[float, float, float, float]]:
    zones: list[tuple[float, float, float, float]] = []
    for (ref, _pin), point in pins.items():
        if ref.startswith("#"):
            zones.append((point[0] - 1.0, point[1] - 1.0, point[0] + 1.0, point[1] + 1.0))
            continue
        candidates = bodies.get(ref, [])
        body = (
            min(
                candidates,
                key=lambda box: math.hypot(
                    (box[0] + box[2]) / 2.0 - point[0], (box[1] + box[3]) / 2.0 - point[1]
                ),
            )
            if candidates
            else None
        )
        if body is None:
            zones.append((point[0] - 1.5, point[1] - 1.5, point[0] + 1.5, point[1] + 1.5))
            continue
        if point[0] <= body[0] + 0.01 or point[0] >= body[2] - 0.01:
            left, right = sorted((point[0], body[0] if point[0] <= body[0] + 0.01 else body[2]))
            zones.append((left - 0.2, point[1] - 2.0, right + 0.2, point[1] + 0.4))
        elif point[1] <= body[1] + 0.01 or point[1] >= body[3] - 0.01:
            top, bottom = sorted((point[1], body[1] if point[1] <= body[1] + 0.01 else body[3]))
            zones.append((point[0] - 1.8, top - 0.2, point[0] + 1.8, bottom + 0.2))
        else:
            zones.append((point[0] - 1.5, point[1] - 1.5, point[0] + 1.5, point[1] + 1.5))
    return zones


def _label_placement_clear(
    text: str,
    point: tuple[float, float],
    boxes: list[tuple[float, float, float, float]],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    label_boxes: list[tuple[float, float, float, float]],
    justify: str = "left",
) -> bool:
    box = _label_box_at(text, point, justify)
    if any(_boxes_overlap(box, other) for other in boxes):
        return False
    if any(_segment_enters_box(start, end, box) for start, end in wires):
        return False
    return not any(_boxes_overlap(box, other) for other in label_boxes)


def _point_in_box(point: tuple[float, float], box: tuple[float, float, float, float]) -> bool:
    return box[0] - 1e-6 <= point[0] <= box[2] + 1e-6 and box[1] - 1e-6 <= point[1] <= box[3] + 1e-6


def _outward_directions(
    point: tuple[float, float],
    body: tuple[float, float, float, float] | None,
) -> tuple[tuple[int, int], ...]:
    directions = ((1, 0), (-1, 0), (0, -1), (0, 1))
    if body is None:
        return directions
    x0, y0, x1, y1 = body
    if point[0] >= x1 - 1e-6:
        preferred = (1, 0)
    elif point[0] <= x0 + 1e-6:
        preferred = (-1, 0)
    elif point[1] >= y1 - 1e-6:
        preferred = (0, 1)
    elif point[1] <= y0 + 1e-6:
        preferred = (0, -1)
    else:
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        if abs(point[0] - cx) >= abs(point[1] - cy):
            preferred = (1 if point[0] >= cx else -1, 0)
        else:
            preferred = (0, 1 if point[1] >= cy else -1)
    return (preferred, *(direction for direction in directions if direction != preferred))


def _stub_justifications(
    direction: tuple[int, int],
    body: tuple[float, float, float, float] | None,
) -> tuple[str, ...]:
    dx, _dy = direction
    if dx > 0:
        return ("left", "right")
    if dx < 0:
        return ("right", "left")
    if body is not None:
        cx = (body[0] + body[2]) / 2.0
        return ("left", "right") if cx >= 0 else ("right", "left")
    return ("left", "right")


def _choose_stub(  # noqa: C901
    text: str,
    point: tuple[float, float],
    boxes: list[tuple[float, float, float, float]],
    foreign: list[tuple[float, float]],
    existing: list[tuple[tuple[float, float], tuple[float, float]]],
    label_boxes: list[tuple[float, float, float, float]],
    *,
    body: tuple[float, float, float, float] | None = None,
    branch: bool = False,
) -> (
    tuple[
        tuple[tuple[float, float], tuple[float, float]],
        tuple[float, float],
        str,
    ]
    | None
):
    for length in (2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16):
        for dx, dy in _outward_directions(point, body):
            target = (point[0] + dx * GRID * length, point[1] + dy * GRID * length)
            seg = (point, target)
            if any(
                _segment_hits_box(seg[0], seg[1], box)
                or _segment_enters_box(seg[0], seg[1], box)
                or _point_in_box(target, box)
                for box in (*boxes, *(box for box in label_boxes if not _point_in_box(point, box)))
            ):
                continue
            if any(_on_segment(pin, seg) for pin in foreign):
                continue
            if any(_collinear_overlap(seg, other) for other in existing):
                continue
            if any(_on_segment(target, other) for other in existing):
                continue
            if not branch and any(_on_segment(point, other) for other in existing):
                continue
            if any(
                (cross := _perpendicular_cross(seg, other)) is not None
                and _strict_interior(cross, seg)
                and _strict_interior(cross, other)
                for other in existing
            ):
                continue
            for justify in _stub_justifications((dx, dy), body):
                if _label_placement_clear(
                    text, target, boxes, [*existing, seg], label_boxes, justify
                ):
                    return seg, target, justify
    return None


def _segment_candidate_points(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for start, end in sorted(
        segments,
        key=lambda seg: -(abs(seg[1][0] - seg[0][0]) + abs(seg[1][1] - seg[0][1])),
    ):
        if _close(start[1], end[1]):
            low, high = sorted((start[0], end[0]))
            steps = round((high - low) / GRID)
            middle = [
                (low + index * GRID, start[1])
                for index in range(1, max(1, steps))
                if not _close(low + index * GRID, low) and not _close(low + index * GRID, high)
            ]
            middle.sort(key=lambda point: abs(point[0] - (low + high) / 2.0))
            points.extend((start, end))
            points.extend(middle)
        else:
            low, high = sorted((start[1], end[1]))
            steps = round((high - low) / GRID)
            middle = [
                (start[0], low + index * GRID)
                for index in range(1, max(1, steps))
                if not _close(low + index * GRID, low) and not _close(low + index * GRID, high)
            ]
            middle.sort(key=lambda point: abs(point[1] - (low + high) / 2.0))
            points.extend((start, end))
            points.extend(middle)
    seen: set[tuple[float, float]] = set()
    unique: list[tuple[float, float]] = []
    for point in points:
        key = (round(point[0], 4), round(point[1], 4))
        if key not in seen:
            seen.add(key)
            unique.append(point)
    return unique


def _attach_label_pair(
    net_name: str,
    group: list[tuple[str, str, tuple[float, float]]],
    boxes: list[tuple[float, float, float, float]],
    foreign: list[tuple[float, float]],
    existing: list[tuple[tuple[float, float], tuple[float, float]]],
    label_boxes: list[tuple[float, float, float, float]],
    wire_index: int,
) -> tuple[str, int] | None:
    stubs: list[
        tuple[tuple[tuple[float, float], tuple[float, float]], tuple[float, float], str]
    ] = []
    pair_existing = list(existing)
    pair_labels = list(label_boxes)
    for _ref, _pin, point in group:
        stub = _choose_stub(
            net_name,
            point,
            boxes,
            foreign,
            pair_existing,
            pair_labels,
        )
        if stub is None:
            return None
        seg, target, justify = stub
        stubs.append((seg, target, justify))
        pair_existing.append(seg)
        pair_labels.append(_label_box_at(net_name, target, justify))
    additions = ""
    for seg, target, justify in stubs:
        additions += _wire_element(net_name, wire_index, seg[0], seg[1])
        wire_index += 1
        existing.append(seg)
        additions += _label_element(net_name, target, wire_index, justify)
        wire_index += 1
        label_boxes.append(_label_box_at(net_name, target, justify))
    return additions, wire_index


def _attach_flag(
    net_name: str,
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    boxes: list[tuple[float, float, float, float]],
    foreign: list[tuple[float, float]],
    existing: list[tuple[tuple[float, float], tuple[float, float]]],
    label_boxes: list[tuple[float, float, float, float]],
    wire_index: int,
) -> tuple[str, int] | None:
    for point in _segment_candidate_points(segments):
        stub = _choose_stub(
            net_name,
            point,
            boxes,
            foreign,
            existing,
            label_boxes,
            branch=True,
        )
        if stub is None:
            continue
        seg, target, justify = stub
        additions = _wire_element(net_name, wire_index, seg[0], seg[1])
        wire_index += 1
        existing.append(seg)
        additions += _label_element(net_name, target, wire_index, justify)
        wire_index += 1
        label_boxes.append(_label_box_at(net_name, target, justify))
        return additions, wire_index
    return None


def _expand_group_frame(
    text: str,
    old_body: tuple[float, float, float, float],
    new_body: tuple[float, float, float, float],
) -> str:
    cx = (old_body[0] + old_body[2]) / 2.0
    cy = (old_body[1] + old_body[3]) / 2.0
    for match in _RECT_RE.finditer(text):
        start = match.start() + 1
        end = _block_end(text, start)
        block = text[start:end]
        if "(type dash)" not in block:
            continue
        coords = re.search(
            r"\(rectangle \(start (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\) "
            r"\(end (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)",
            block,
        )
        if not coords:
            continue
        x1, y1, x2, y2 = (float(coords.group(i)) for i in range(1, 5))
        if not (min(x1, x2) <= cx <= max(x1, x2) and min(y1, y2) <= cy <= max(y1, y2)):
            continue
        pad = 8 * GRID
        nx1 = min(x1, new_body[0] - pad)
        ny1 = min(y1, new_body[1] - pad)
        nx2 = max(x2, new_body[2] + pad)
        ny2 = max(y2, new_body[3] + pad)
        updated = re.sub(
            r"\(rectangle \(start -?\d+(?:\.\d+)? -?\d+(?:\.\d+)?\) "
            r"\(end -?\d+(?:\.\d+)? -?\d+(?:\.\d+)?\)",
            f"(rectangle (start {_num(nx1)} {_num(ny1)}) (end {_num(nx2)} {_num(ny2)})",
            block,
            count=1,
        )
        return text[:start] + updated + text[end:]
    return text


def _shared_nets(
    circuit: CanonicalCircuit, part: str, anchor: str
) -> dict[str, tuple[str, str, tuple[str, str]]]:
    shared: dict[str, tuple[str, str, tuple[str, str]]] = {}
    for name, nodes in circuit.nets.items():
        if name in circuit.rails:
            continue
        refs = {ref for ref, _ in nodes}
        if part not in refs or anchor not in refs or part == anchor:
            continue
        part_pin = next((pin for ref, pin in nodes if ref == part), None)
        anchor_pin = next((pin for ref, pin in nodes if ref == anchor), None)
        if part_pin is not None and anchor_pin is not None:
            shared[name] = (part_pin, anchor_pin, (part, part_pin))
    return shared


def _strip_net_labels(text: str, nets: set[str]) -> str:
    def drop(match: re.Match[str]) -> str:
        block = match.group(0)
        name_match = re.search(r'\((?:global_)?label "([^"]+)"', block)
        if name_match and name_match.group(1) in nets:
            return ""
        return block

    return _LABEL_RE.sub(drop, text)


def _drop_motor_stubs(
    text: str,
    label_anchors: list[tuple[float, float]],
    pin_points: list[tuple[float, float]],
) -> str:
    removals: list[tuple[int, int]] = []
    for start, end, _block, left, right in _wire_blocks(text):
        for a, b in ((left, right), (right, left)):
            if any(_close(a[0], pin[0]) and _close(a[1], pin[1]) for pin in pin_points) and any(
                _close(b[0], anchor[0]) and _close(b[1], anchor[1]) for anchor in label_anchors
            ):
                removals.append((start, end))
                break
    for start, end in sorted(removals, reverse=True):
        text = text[:start] + text[end:]
    return text


def _label_anchors(text: str, nets: set[str]) -> list[tuple[float, float]]:
    anchors: list[tuple[float, float]] = []
    for match in _LABEL_RE.finditer(text):
        block = match.group(0)
        name_match = re.search(r'\((?:global_)?label "([^"]+)"', block)
        if not name_match or name_match.group(1) not in nets:
            continue
        at_match = re.search(r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)", block)
        if at_match:
            anchors.append((float(at_match.group(1)), float(at_match.group(2))))
    return anchors


@dataclass
class _Item:
    start: int
    end: int
    kind: str
    node: Node
    block: str
    points: list[tuple[float, float]] = field(default_factory=lambda: list[tuple[float, float]]())
    pins: list[tuple[float, float]] = field(default_factory=lambda: list[tuple[float, float]]())


@dataclass
class _GroupFrame:
    name: str
    rect: _Item
    caption: _Item | None
    x1: float
    y1: float
    x2: float
    y2: float
    items: list[_Item] = field(default_factory=lambda: list[_Item]())

    def contains(self, point: tuple[float, float]) -> bool:
        x, y = point
        return self.x1 - 1e-6 <= x <= self.x2 + 1e-6 and self.y1 - 1e-6 <= y <= self.y2 + 1e-6


def _property(node: Node, name: str) -> str | None:
    for prop in child_lists(node, "property"):
        if scalar(prop, 1) == name:
            return scalar(prop, 2)
    return None


def _node_points(  # noqa: C901
    node: Node,
    pin_positions: Mapping[tuple[str, str], tuple[float, float]],
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    kind = head(node) or ""
    points: list[tuple[float, float]] = []
    pins: list[tuple[float, float]] = []
    if kind == "wire":
        pts = first_child(node, "pts")
        if pts is not None:
            for xy in child_lists(pts, "xy"):
                x, y = scalar(xy, 1), scalar(xy, 2)
                if x is not None and y is not None:
                    points.append((float(x), float(y)))
    elif kind in ("label", "global_label", "junction", "no_connect", "text"):
        at = first_child(node, "at")
        if at is not None and scalar(at, 1) is not None and scalar(at, 2) is not None:
            points.append((float(scalar(at, 1) or 0), float(scalar(at, 2) or 0)))
    elif kind == "symbol":
        at = first_child(node, "at")
        if at is not None and scalar(at, 1) is not None and scalar(at, 2) is not None:
            origin = (float(scalar(at, 1) or 0), float(scalar(at, 2) or 0))
            points.append(origin)
        ref = _property(node, "Reference")
        if ref is not None:
            for pin in child_lists(node, "pin"):
                number = scalar(pin, 1)
                if number is None:
                    continue
                point = pin_positions.get((ref, number))
                if point is not None:
                    points.append(point)
                    pins.append(point)
        if not pins and points:
            pins = [points[0]]
    return points, pins


def _parse_groups(  # noqa: C901
    text: str,
    layout: Mapping[str, object] | None = None,
) -> tuple[list[_Item], dict[str, _GroupFrame]]:
    root = parse(text)
    library = first_child(root, "lib_symbols")
    pin_positions: dict[tuple[str, str], tuple[float, float]] = {}
    if library is not None:
        pin_positions = {
            (ref, pin): point
            for (ref, pin), point in placed_pins(root, library_pins(library)).items()
        }
    items: list[_Item] = []
    for match in _TOP_RE.finditer(text):
        start = match.start() + 1
        end = _block_end(text, start)
        block = text[start:end]
        node = parse(block)
        points, pins = _node_points(node, pin_positions)
        items.append(_Item(start, end, head(node) or "", node, block, points, pins))
    known_groups: set[str] = set()
    caption_to_group: dict[str, str] = {}
    if isinstance(layout, Mapping):
        sheets = layout.get("sheets")
        if isinstance(sheets, dict):
            known_groups = {str(name) for name in cast(dict[object, object], sheets)}
        titles = layout.get("block_titles")
        if isinstance(titles, Mapping):
            caption_to_group = {
                title: group_id
                for group_id, title in cast(Mapping[object, object], titles).items()
                if isinstance(group_id, str) and isinstance(title, str) and group_id in known_groups
            }
    for group_id in known_groups:
        caption_to_group.setdefault(group_id, group_id)
    frames: list[_GroupFrame] = []
    for item in items:
        if item.kind != "rectangle":
            continue
        start = first_child(item.node, "start")
        end = first_child(item.node, "end")
        if start is None or end is None:
            continue
        coords = tuple(scalar(node, index) for node in (start, end) for index in (1, 2))
        if any(value is None for value in coords):
            continue
        x1, y1, x2, y2 = (float(value) for value in coords if value is not None)
        candidates = [
            candidate
            for candidate in items
            if candidate.kind == "text"
            and candidate.points
            and x1 - 1e-6 <= candidate.points[0][0] <= x2 + 1e-6
            and y1 - 1e-6 <= candidate.points[0][1] <= y2 + 1e-6
        ]
        caption: _Item | None = None
        if candidates:
            if caption_to_group:
                named = [c for c in candidates if scalar(c.node, 1) in caption_to_group]
                if named:
                    candidates = named
            caption = min(
                candidates,
                key=lambda c: (
                    abs(c.points[0][0] - (x1 + _TITLE_BASE_DX)),
                    abs(c.points[0][1] - (y1 + _TITLE_BASE_DY)),
                    c.start,
                ),
            )
        raw_name = scalar(caption.node, 1) if caption is not None else None
        name = caption_to_group.get(raw_name, raw_name) if raw_name else ""
        if name:
            frames.append(_GroupFrame(name, item, caption, x1, y1, x2, y2))
    by_name = {frame.name: frame for frame in frames}
    if len(by_name) != len(frames):
        raise SchematicPlacementError("Stage 3: duplicate block frames have the same heading")
    caption_ids = {id(frame.caption) for frame in frames if frame.caption is not None}
    for item in items:
        if item.kind not in _MOVABLE_KINDS or id(item) in caption_ids:
            continue
        for frame in frames:
            if item.points and all(frame.contains(point) for point in item.points):
                frame.items.append(item)
                break
    return items, by_name


def _shift_item(block: str, dx: float, dy: float) -> str:
    def shift_at(match: re.Match[str]) -> str:
        x = float(match.group(1)) + dx
        y = float(match.group(2)) + dy
        angle = match.group(3) or ""
        return f"(at {_num(x)} {_num(y)}{angle})"

    def shift_xy(match: re.Match[str]) -> str:
        x = float(match.group(1)) + dx
        y = float(match.group(2)) + dy
        return f"(xy {_num(x)} {_num(y)})"

    return _XY_RE.sub(shift_xy, _AT_RE.sub(shift_at, block))


def _set_rect(block: str, x1: float, y1: float, x2: float, y2: float) -> str:
    updated = _RECT_COORDS_RE.sub(
        f"(rectangle (start {_num(x1)} {_num(y1)}) (end {_num(x2)} {_num(y2)})",
        block,
        count=1,
    )
    if updated == block:
        raise SchematicPlacementError("Stage 3: block frame rectangle has no start/end coordinates")
    return updated


def _set_text(block: str, content: str, x: float, y: float) -> str:
    if re.match(r'^\(text\s+"(?:[^"\\]|\\.)*"', block) is None:
        raise SchematicPlacementError("Stage 3: block caption has no text value")
    updated = re.sub(
        r'^\(text\s+"(?:[^"\\]|\\.)*"',
        lambda _match: f"(text {quote(content)}",
        block,
        count=1,
    )
    updated = _AT_RE.sub(
        lambda match: f"(at {_num(x)} {_num(y)}{match.group(3) or ''})",
        updated,
        count=1,
    )
    return updated


def _group_bbox(points: list[tuple[float, float]]) -> tuple[float, float, float, float] | None:
    if not points:
        return None
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _apply_replacements(text: str, replacements: list[tuple[int, int, str]]) -> str:
    for start, end, block in sorted(replacements, key=lambda item: item[0], reverse=True):
        text = text[:start] + block + text[end:]
    return text


def _move_unit(  # noqa: C901
    text: str,
    layout: Mapping[str, object],
    unit_key: str,
    target_name: str,
) -> str:
    match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*?)([A-Z])", unit_key)
    if match is None:
        raise SchematicPlacementError(
            f"Stage 3: placement.units key '{unit_key}' must name a reference and unit letter"
        )
    reference = match.group(1)
    unit_number = str(ord(match.group(2)) - ord("A") + 1)
    _items, frames = _parse_groups(text, layout)
    if target_name not in frames:
        raise SchematicPlacementError(
            f"Stage 3: placement.units {unit_key} targets unknown block '{target_name}'"
        )
    symbols: list[tuple[_Item, _GroupFrame]] = [
        (item, frame)
        for frame in frames.values()
        for item in frame.items
        if item.kind == "symbol" and _property(item.node, "Reference") == reference
    ]
    selected_symbols = [
        (item, frame) for item, frame in symbols if child_value(item.node, "unit") == unit_number
    ]
    if len(selected_symbols) != 1:
        raise SchematicPlacementError(
            f"Stage 3: placement.units {unit_key} matches {len(selected_symbols)} symbol units"
        )
    symbol_item, source = selected_symbols[0]
    target = frames[target_name]
    if source is target:
        return text

    def point_key(point: tuple[float, float]) -> tuple[float, float]:
        return (round(point[0], 4), round(point[1], 4))

    selected_ids = {id(symbol_item)}
    nodes = {point_key(point) for point in symbol_item.pins}
    changed = True
    while changed:
        changed = False
        for frame in frames.values():
            for item in frame.items:
                if id(item) in selected_ids:
                    continue
                if item.kind == "wire":
                    if any(point_key(point) in nodes for point in item.points):
                        selected_ids.add(id(item))
                        before = len(nodes)
                        nodes.update(point_key(point) for point in item.points)
                        changed = changed or len(nodes) != before
                elif item.kind in ("label", "global_label", "junction", "no_connect"):
                    if any(point_key(point) in nodes for point in item.points):
                        selected_ids.add(id(item))
                elif item.kind == "symbol" and any(
                    point_key(point) in nodes for point in item.pins
                ):
                    selected_ids.add(id(item))
                    before = len(nodes)
                    nodes.update(point_key(point) for point in item.pins)
                    changed = changed or len(nodes) != before
    selected = [
        item for frame in frames.values() for item in frame.items if id(item) in selected_ids
    ]
    selected_points = [point for item in selected for point in item.points]
    selected_box = _group_bbox(selected_points)
    if selected_box is None:
        raise SchematicPlacementError(f"Stage 3: placement.units {unit_key} has no geometry")
    target_points = [
        point for item in target.items if id(item) not in selected_ids for point in item.points
    ]
    target_box = _group_bbox(target_points)
    new_left = target.x2 + 4 * GRID
    new_top = max(
        target_box[1] if target_box is not None else target.y1 + 8 * GRID, target.y1 + 8 * GRID
    )
    dx = new_left - selected_box[0]
    dy = new_top - selected_box[1]
    replacements: list[tuple[int, int, str]] = [
        (item.start, item.end, _shift_item(item.block, dx, dy)) for item in selected
    ]
    remaining_source_points = [
        point for item in source.items if id(item) not in selected_ids for point in item.points
    ]
    remaining_source = _group_bbox(remaining_source_points)
    if remaining_source is not None:
        source_y2 = max(source.y1 + 8 * GRID, remaining_source[3] + 4 * GRID)
        replacements.append(
            (
                source.rect.start,
                source.rect.end,
                _set_rect(source.rect.block, source.x1, source.y1, source.x2, source_y2),
            )
        )
    target_shifted_points = target_points + [
        (point[0] + dx, point[1] + dy) for item in selected for point in item.points
    ]
    target_box_after = _group_bbox(target_shifted_points)
    if target_box_after is not None:
        target_x2 = max(target.x2, target_box_after[2] + 4 * GRID)
        target_y2 = max(target.y2, target_box_after[3] + 4 * GRID)
        for other in frames.values():
            if other.name == target.name:
                continue
            if (
                target.x1 < other.x2 - 1e-6
                and target_x2 > other.x1 + 1e-6
                and target.y1 < other.y2 - 1e-6
                and target_y2 > other.y1 + 1e-6
            ):
                raise SchematicPlacementError(
                    f"Stage 3: placement.units {unit_key} expands block '{target_name}' "
                    f"into block '{other.name}'"
                )
        replacements.append(
            (
                target.rect.start,
                target.rect.end,
                _set_rect(target.rect.block, target.x1, target.y1, target_x2, target_y2),
            )
        )
    return _apply_replacements(text, replacements)


def _parse_rows(raw: object, groups: Mapping[str, object]) -> list[list[str]]:
    if not isinstance(raw, list) or not raw:
        raise SchematicPlacementError("Stage 3: placement.rows must be a non-empty list of rows")
    rows: list[list[str]] = []
    seen: set[str] = set()
    for raw_row_item in cast(list[object], raw):
        if not isinstance(raw_row_item, list) or not raw_row_item:
            raise SchematicPlacementError(
                "Stage 3: each placement.rows entry must be a non-empty list"
            )
        row: list[str] = []
        for entry in cast(list[object], raw_row_item):
            if not isinstance(entry, str) or not entry:
                raise SchematicPlacementError("Stage 3: placement.rows entries must be block ids")
            if entry not in groups:
                raise SchematicPlacementError(
                    f"Stage 3: placement.rows names unknown block '{entry}'"
                )
            if entry in seen:
                raise SchematicPlacementError(
                    f"Stage 3: placement.rows lists block '{entry}' more than once"
                )
            seen.add(entry)
            row.append(entry)
        rows.append(row)
    missing = sorted(set(groups) - seen)
    if missing:
        raise SchematicPlacementError("Stage 3: placement.rows omits blocks: " + ", ".join(missing))
    return rows


def validate_placement_plan(  # noqa: C901
    layout: Mapping[str, object],
    groups: Mapping[str, object] | None,
    circuit: CanonicalCircuit | None = None,
) -> None:
    titles = layout.get("block_titles")
    if titles is not None:
        if not isinstance(titles, dict):
            raise SchematicPlacementError("Stage 3: block_titles must be a mapping")
        for key, value in cast(dict[object, object], titles).items():
            if not isinstance(key, str) or not isinstance(value, str) or not value:
                raise SchematicPlacementError("Stage 3: block_titles must map block ids to text")
            if groups is not None and key not in groups:
                raise SchematicPlacementError(f"Stage 3: block_titles names unknown block '{key}'")
    placement = layout.get("placement")
    if placement is None:
        return
    if not isinstance(placement, dict):
        raise SchematicPlacementError("Stage 3: placement must be a mapping")
    table = cast(dict[object, object], placement)
    if groups is None:
        groups = {}
    rows = table.get("rows")
    if rows is not None:
        _parse_rows(rows, groups)
    units = table.get("units")
    if units is not None:
        if not isinstance(units, dict):
            raise SchematicPlacementError("Stage 3: placement.units must be a mapping")
        for key, value in cast(dict[object, object], units).items():
            if not isinstance(key, str) or not isinstance(value, str) or not value:
                raise SchematicPlacementError(
                    "Stage 3: placement.units must map units to block ids"
                )
            match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*?)([A-Z])", key)
            if match is None:
                raise SchematicPlacementError(
                    f"Stage 3: placement.units key '{key}' must name a reference and unit letter"
                )
            if value not in groups:
                raise SchematicPlacementError(
                    f"Stage 3: placement.units {key} targets unknown block '{value}'"
                )
            if circuit is not None and match.group(1) not in circuit.parts:
                raise SchematicPlacementError(
                    f"Stage 3: placement.units names unknown part '{match.group(1)}'"
                )


def _apply_rows_and_titles(  # noqa: C901
    text: str, layout: Mapping[str, object]
) -> str:
    sheets = layout.get("sheets")
    groups = cast(dict[str, object], sheets) if isinstance(sheets, dict) else None
    validate_placement_plan(layout, groups)
    titles_raw = layout.get("block_titles")
    titles = (
        {str(key): str(value) for key, value in cast(dict[object, object], titles_raw).items()}
        if isinstance(titles_raw, dict)
        else {}
    )
    placement = layout.get("placement")
    placement_table = cast(dict[object, object], placement) if isinstance(placement, dict) else {}
    rows_raw = placement_table.get("rows")
    rows = _parse_rows(rows_raw, groups or {}) if rows_raw is not None else None
    _items, frames = _parse_groups(text, layout)
    if rows is None:
        replacements: list[tuple[int, int, str]] = []
        for name, frame in frames.items():
            if frame.caption is not None and name in titles:
                point = frame.caption.points[0]
                replacements.append(
                    (
                        frame.caption.start,
                        frame.caption.end,
                        _set_text(frame.caption.block, titles[name], point[0], point[1]),
                    )
                )
        return _apply_replacements(text, replacements)
    for name, frame in frames.items():
        title = titles.get(name)
        if title is not None:
            required_width = len(title) * 0.62 * 3.5 + 2.0 + 4.0
            frame_units = math.ceil((frame.x2 - frame.x1) / GRID - 1e-9)
            title_units = math.ceil(required_width / GRID - 1e-9)
            if title_units > frame_units:
                frame.x2 = frame.x1 + title_units * GRID
    width_available = _SAFE_X2 - _SAFE_X1
    height_available = _SAFE_Y2 - _SAFE_Y1
    row_heights: list[int] = []
    group_units: dict[str, tuple[int, int]] = {}
    for name, frame in frames.items():
        width_units = round((frame.x2 - frame.x1) / GRID)
        height_units = round((frame.y2 - frame.y1) / GRID)
        if (
            abs(frame.x1 / GRID - round(frame.x1 / GRID)) > 1e-6
            or abs(frame.y1 / GRID - round(frame.y1 / GRID)) > 1e-6
        ):
            raise SchematicPlacementError(f"Stage 3: block '{name}' frame is off grid")
        group_units[name] = (width_units, height_units)
    row_heights = [max(group_units[name][1] for name in row) for row in rows]
    max_row_width = max(sum(group_units[name][0] for name in row) for row in rows)
    max_columns = max(len(row) for row in rows)
    used_width = max_row_width + _COLUMN_GAP * (max_columns - 1)
    spare_width = max(0, width_available - used_width)
    col_gap = _COLUMN_GAP + min(
        _COLUMN_GAP_MAX - _COLUMN_GAP,
        spare_width // max(1, max_columns - 1),
    )
    used_height = sum(row_heights) + _ROW_GAP * (len(rows) - 1)
    spare_height = max(0, height_available - used_height)
    row_gap = _ROW_GAP + min(
        _ROW_GAP_MAX - _ROW_GAP,
        spare_height // max(1, len(rows) - 1),
    )
    row_widths = [
        sum(group_units[name][0] for name in row) + col_gap * (len(row) - 1) for row in rows
    ]
    total_width = max(row_widths)
    total_height = sum(row_heights) + row_gap * (len(rows) - 1)
    if total_width > width_available or total_height > height_available:
        raise SchematicPlacementError(
            f"Stage 3: declared block rows do not fit the A3 frame "
            f"({total_width}x{total_height} grid units vs {width_available}x{height_available})"
        )
    y_cursor = _SAFE_Y1 + (height_available - total_height) // 2
    replacements: list[tuple[int, int, str]] = []
    for row, row_width, row_height in zip(rows, row_widths, row_heights, strict=True):
        x_cursor = _SAFE_X1 + (width_available - row_width) // 2
        for name in row:
            frame = frames[name]
            if frame.caption is None:
                raise SchematicPlacementError(f"Stage 3: block '{name}' has no caption text")
            width_units, height_units = group_units[name]
            target_x1 = x_cursor * GRID
            target_y1 = y_cursor * GRID
            target_x2 = (x_cursor + width_units) * GRID
            target_y2 = (y_cursor + height_units) * GRID
            dx = target_x1 - frame.x1
            dy = target_y1 - frame.y1
            title = titles.get(name, name)
            replacements.append(
                (
                    frame.rect.start,
                    frame.rect.end,
                    _set_rect(frame.rect.block, target_x1, target_y1, target_x2, target_y2),
                )
            )
            replacements.append(
                (
                    frame.caption.start,
                    frame.caption.end,
                    _set_text(
                        frame.caption.block,
                        title,
                        target_x1 + _TITLE_BASE_DX,
                        target_y1 + _TITLE_BASE_DY,
                    ),
                )
            )
            for item in frame.items:
                replacements.append((item.start, item.end, _shift_item(item.block, dx, dy)))
            x_cursor += width_units + col_gap
        y_cursor += row_height + row_gap
    return _apply_replacements(text, replacements)


def _rewrite_power_glyphs(text: str) -> str:
    lib_start = text.find("(lib_symbols")
    if lib_start < 0:
        return text
    lib_end = _block_end(text, lib_start)
    segment = text[lib_start:lib_end]
    replacements: list[tuple[int, int, str]] = []
    for match in re.finditer(r'(?m)^\t\t\(symbol "([^"]+)"', segment):
        name = match.group(1)
        start = match.start() + match.group(0).index("(")
        end = _block_end(segment, start)
        block = segment[start:end]
        if "(power)" not in block:
            continue
        sub = re.search(r'\(symbol "([^"]+)_0_1"', block)
        if sub is None:
            continue
        sub_start = start + sub.start()
        sub_end = _block_end(segment, sub_start)
        short = name.rsplit(":", 1)[-1]
        ground = short.upper().endswith("GND")
        if short.endswith("PWR_FLAG"):
            body = f'\t\t\t\t(symbol "{short}_0_1")\n'
        elif ground and short.upper() == "AGND":
            body = (
                f'\t\t\t	(symbol "{short}_0_1"\n'
                "\t\t\t\t\t(polyline (pts (xy 0 0) (xy 0 -1.27)) "
                "(stroke (width 0.254) (type default)) (fill (type none)))\n"
                "\t\t\t\t\t(polyline (pts (xy -1.27 -1.27) (xy 0 -2.54) (xy 1.27 -1.27) "
                "(xy -1.27 -1.27)) (stroke (width 0.254) (type default)) (fill (type outline)))\n"
                "\t\t\t\t)\n"
            )
        elif ground:
            body = (
                f'\t\t\t\t(symbol "{short}_0_1"\n'
                "\t\t\t\t\t(polyline (pts (xy 0 0) (xy 0 -1.27)) "
                "(stroke (width 0.254) (type default)) (fill (type none)))\n"
                "\t\t\t\t\t(polyline (pts (xy -1.27 -1.27) (xy 1.27 -1.27)) "
                "(stroke (width 0.254) (type default)) (fill (type none)))\n"
                "\t\t\t\t\t(polyline (pts (xy -0.762 -1.905) (xy 0.762 -1.905)) "
                "(stroke (width 0.254) (type default)) (fill (type none)))\n"
                "\t\t\t\t\t(polyline (pts (xy -0.254 -2.54) (xy 0.254 -2.54)) "
                "(stroke (width 0.254) (type default)) (fill (type none)))\n"
                "\t\t\t\t)\n"
            )
        else:
            body = (
                f'\t\t\t\t(symbol "{short}_0_1"\n'
                "\t\t\t\t\t(polyline (pts (xy 0 0) (xy 0 2.54)) "
                "(stroke (width 0.254) (type default)) (fill (type none)))\n"
                "\t\t\t\t\t(polyline (pts (xy -1.27 2.54) (xy 1.27 2.54)) "
                "(stroke (width 0.254) (type default)) (fill (type none)))\n"
                "\t\t\t\t)\n"
            )
        replacements.append((sub_start, sub_end, body))
    for start, end, body in sorted(replacements, reverse=True):
        segment = segment[:start] + body + segment[end:]
    segment = re.sub(
        r"(?m)^(\t\t\t\(power\)\n)(?=\t\t\t\(pin_names)",
        r"\1\t\t\t(pin_numbers hide)\n",
        segment,
    )
    return text[:lib_start] + segment + text[lib_end:]


def _normalize_power_values(text: str) -> str:  # noqa: C901
    lib_start = text.find("(lib_symbols")
    if lib_start < 0:
        return text
    lib_end = _block_end(text, lib_start)
    segment = text[lib_start:lib_end]
    offsets: dict[str, tuple[float, float]] = {}
    for match in re.finditer(r'(?m)^\t\t\(symbol "([^"]+)"', segment):
        start = match.start() + match.group(0).index("(")
        end = _block_end(segment, start)
        block = segment[start:end]
        if "(power)" not in block:
            continue
        prop = re.search(
            r'\(property "Value" "(?:[^"\\]|\\.)*" \(at '
            r"(-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)",
            block,
        )
        if prop is not None:
            offsets[match.group(1)] = (float(prop.group(1)), float(prop.group(2)))
    if not offsets:
        return text
    replacements: list[tuple[int, int, str]] = []
    for start, end, block in _symbol_blocks(text).values():
        lib_id = re.search(r'\(lib_id "([^"]+)"\)', block)
        at = re.search(
            r"\n\t\t\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)(?: (-?\d+))?\)",
            block,
        )
        if lib_id is None or at is None or lib_id.group(1) not in offsets:
            continue
        if at.group(3) not in (None, "0"):
            continue
        value = re.search(
            r'\(property "Value" "(?:[^"\\]|\\.)*" \(at '
            r"(-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)([^)]*)\)",
            block,
        )
        if value is None:
            continue
        prop_start = value.start()
        prop_end = _block_end(block, prop_start)
        if " hide)" in block[prop_start:prop_end] or " hide " in block[prop_start:prop_end]:
            continue
        lx, ly = offsets[lib_id.group(1)]
        x = float(at.group(1)) + lx
        y = float(at.group(2)) - ly
        updated = (
            block[: value.start()]
            + value.group(0).split("(at ", 1)[0]
            + f"(at {_num(x)} {_num(y)}{value.group(3)})"
            + block[value.end() :]
        )
        replacements.append((start, end, updated))
    for start, end, block in sorted(replacements, reverse=True):
        text = text[:start] + block + text[end:]
    return text


def _property_style(text: str, owner: str, point: tuple[float, float]) -> tuple[float, str] | None:
    reference = owner.rsplit("#", 1)[0]
    unit = owner.rsplit("#", 1)[1] if "#" in owner else "1"
    for _start, _end, block in _symbol_blocks(text).values():
        ref = re.search(r'\(property "Reference" "([^"]+)"', block)
        if ref is None or ref.group(1) != reference:
            continue
        unit_match = re.search(r"\n\t\t\(unit (\d+)\)", block)
        if unit_match and unit_match.group(1) != unit:
            continue
        for prop in re.finditer(r'\(property "(?:Reference|Value)"', block):
            prop_start = prop.start()
            prop_end = _block_end(block, prop_start)
            prop_block = block[prop_start:prop_end]
            at = re.search(
                r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)(?: (-?\d+(?:\.\d+)?))?\)",
                prop_block,
            )
            if at is None:
                continue
            if (
                abs(float(at.group(1)) - point[0]) > 1e-6
                or abs(float(at.group(2)) - point[1]) > 1e-6
            ):
                continue
            justify = re.search(r"\(justify ([^)]*)\)", prop_block)
            return (float(at.group(3) or 0), justify.group(1) if justify else "center")
    return None


def _move_property(
    text: str,
    owner: str,
    old: tuple[float, float],
    new: tuple[float, float],
) -> str | None:
    reference = owner.rsplit("#", 1)[0]
    unit = owner.rsplit("#", 1)[1] if "#" in owner else "1"
    found: tuple[int, int, str] | None = None
    for start, end, block in _symbol_blocks(text).values():
        ref = re.search(r'\(property "Reference" "([^"]+)"', block)
        if ref is None or ref.group(1) != reference:
            continue
        unit_match = re.search(r"\n\t\t\(unit (\d+)\)", block)
        if unit_match and unit_match.group(1) != unit:
            continue
        for prop in re.finditer(r'\(property "(?:Reference|Value)"', block):
            prop_start = prop.start()
            prop_end = _block_end(block, prop_start)
            prop_block = block[prop_start:prop_end]
            at = re.search(
                r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)(?: (-?\d+(?:\.\d+)?))?\)",
                prop_block,
            )
            if at is None:
                continue
            if abs(float(at.group(1)) - old[0]) > 1e-6 or abs(float(at.group(2)) - old[1]) > 1e-6:
                continue
            replaced = prop_block
            replaced = (
                prop_block[: at.start()]
                + f"(at {_num(new[0])} {_num(new[1])}{' ' + at.group(3) if at.group(3) else ''})"
                + prop_block[at.end() :]
            )
            found = (start, end, block[:prop_start] + replaced + block[prop_end:])
            break
        if found is not None:
            break
    if found is None:
        return None
    start, end, block = found
    return text[:start] + block + text[end:]


def _wire_segment_touches_point(
    point: tuple[float, float],
    skip: int,
    pin_points: list[tuple[float, float]],
    segments: list[tuple[float, float, float, float]],
) -> bool:
    if any(_close(point[0], p[0]) and _close(point[1], p[1]) for p in pin_points):
        return True
    return any(
        index != skip and _on_segment(point, ((sx, sy), (ex, ey)))
        for index, (sx, sy, ex, ey) in enumerate(segments)
    )


def _wires_connect(left: _WireBlock, right: _WireBlock) -> bool:
    cs, ce = left[3], left[4]
    s, e = right[3], right[4]
    return any(_on_segment(p, (s, e)) or _on_segment(q, (cs, ce)) for p in (cs, ce) for q in (s, e))


def _wire_component(index: int, wires: list[_WireBlock]) -> set[int]:
    component = {index}
    changed = True
    while changed:
        changed = False
        for candidate_index, candidate in enumerate(wires):
            if candidate_index in component:
                continue
            if any(_wires_connect(wires[comp_index], candidate) for comp_index in component):
                component.add(candidate_index)
                changed = True
    return component


def _component_reaches_rail(
    component: set[int],
    wires: list[_WireBlock],
    rail_points: set[tuple[float, float]],
) -> bool:
    return any(
        _close(point[0], rp[0]) and _close(point[1], rp[1])
        for rp in rail_points
        for comp_index in component
        for point in (wires[comp_index][3], wires[comp_index][4])
    )


def _branch_blocked(
    dangling: tuple[float, float],
    other: tuple[float, float],
    index: int,
    left: tuple[float, float],
    right: tuple[float, float],
    wires: list[_WireBlock],
    segments: list[tuple[float, float, float, float]],
    pin_points: list[tuple[float, float]],
    rail_points: set[tuple[float, float]],
) -> bool:
    if _wire_segment_touches_point(dangling, index, pin_points, segments):
        return True
    other_pin = any(_close(other[0], p[0]) and _close(other[1], p[1]) for p in pin_points)
    other_wire = any(
        other_index != index and _on_segment(other, ((sx, sy), (ex, ey)))
        for other_index, (sx, sy, ex, ey) in enumerate(segments)
    )
    if other_pin and not other_wire:
        return True
    if any(
        _on_segment(pin_point, (left, right))
        and not (_close(pin_point[0], other[0]) and _close(pin_point[1], other[1]))
        for pin_point in pin_points
    ):
        return True
    return not _component_reaches_rail(_wire_component(index, wires), wires, rail_points)


def _prune_dangling_rail_branches(text: str, circuit: CanonicalCircuit) -> str:
    for _ in range(60):
        root = parse(text)
        lib = first_child(root, "lib_symbols")
        if lib is None:
            return text
        pins = placed_pins(root, library_pins(lib))
        point_by_pin = {(ref, pin): point for (ref, pin), point in pins.items()}
        rail_pin_nodes = {node for net in circuit.rails for node in circuit.nets.get(net, ())}
        rail_points = {point_by_pin[node] for node in rail_pin_nodes if node in point_by_pin}
        wires = _wire_blocks(text)
        segments = [(s[0], s[1], e[0], e[1]) for _a, _b, _c, s, e in wires]
        pin_points = list(point_by_pin.values())
        removed = False
        for index, (start, end, _block, left, right) in enumerate(wires):
            if any(
                not _branch_blocked(
                    dangling,
                    other,
                    index,
                    left,
                    right,
                    wires,
                    segments,
                    pin_points,
                    rail_points,
                )
                for dangling, other in ((left, right), (right, left))
            ):
                text = text[:start] + text[end:]
                removed = True
                break
        if not removed:
            break
    return text


def _rail_node_is_orphan(
    point: tuple[float, float],
    node: tuple[str, str],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    used_pins: list[tuple[float, float]],
) -> bool:
    if node[0].startswith("#"):
        return False
    if any(_on_segment(point, segment) for segment in wires):
        return False
    return not any(
        _close(point[0], other[0]) and _close(point[1], other[1])
        for other in used_pins
        if other != point
    )


def _power_template(
    ref: str,
    block: str,
    rails: set[str],
    pins: dict[tuple[str, str], tuple[float, float]],
) -> tuple[str, str, str, tuple[float, float], str] | None:
    if not ref.startswith("#PWR"):
        return None
    value = re.search(r'\(property "Value" "([^"]+)"', block)
    lib_id = re.search(r'\(lib_id "([^"]+)"\)', block)
    at = re.search(
        r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)(?: (-?\d+))?\)",
        block,
    )
    if value is None or lib_id is None or at is None:
        return None
    net = value.group(1)
    if net not in rails:
        return None
    angle = at.group(3) or "0"
    if angle != "0":
        return None
    template_pin = pins.get((ref, "1"))
    if template_pin is None:
        return None
    origin = (float(at.group(1)), float(at.group(2)))
    delta = (template_pin[0] - origin[0], template_pin[1] - origin[1])
    return (net, ref, block, delta, lib_id.group(1))


def _build_power_addition(
    template: tuple[str, str, tuple[float, float], str],
    point: tuple[float, float],
    next_ref: int,
    net: str,
    node: tuple[str, str],
) -> str | None:
    old_ref, block, delta, _lib_id = template
    origin = (point[0] - delta[0], point[1] - delta[1])
    at = re.search(
        r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)(?: (-?\d+))?\)",
        block,
    )
    if at is None:
        return None
    template_origin = (float(at.group(1)), float(at.group(2)))
    shifted = _shift_block(block, origin[0] - template_origin[0], origin[1] - template_origin[1])
    new_ref = f"#PWR{next_ref:02d}"
    shifted = shifted.replace(f'"{old_ref}"', f'"{new_ref}"')
    seed = 0

    def replace_uuid(_match: re.Match[str]) -> str:
        nonlocal seed
        token = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"harness-placement-power:{net}:{node[0]}:{node[1]}:{seed}",
        )
        seed += 1
        return f'(uuid "{token}")'

    shifted = re.sub(r'\(uuid "[^"]+"\)', replace_uuid, shifted)
    return "\t" + shifted + "\n"


def _find_orphan_rail_nodes(
    pins: dict[tuple[str, str], tuple[float, float]],
    rails: set[str],
    circuit: CanonicalCircuit,
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    used_pins: list[tuple[float, float]],
) -> list[tuple[str, tuple[str, str], tuple[float, float]]]:
    orphans: list[tuple[str, tuple[str, str], tuple[float, float]]] = []
    for net in sorted(rails):
        for node in sorted(circuit.nets.get(net, ())):
            point = pins.get(node)
            if point is not None and _rail_node_is_orphan(point, node, wires, used_pins):
                orphans.append((net, node, point))
    return orphans


def _rail_power_templates(
    blocks: dict[str, tuple[int, int, str]],
    rails: set[str],
    pins: dict[tuple[str, str], tuple[float, float]],
) -> dict[str, tuple[str, str, tuple[float, float], str]]:
    templates: dict[str, tuple[str, str, tuple[float, float], str]] = {}
    for ref, (_start, _end, block) in sorted(blocks.items()):
        template = _power_template(ref, block, rails, pins)
        if template is None:
            continue
        net, old_ref, block_text, delta, lib_id_text = template
        if net not in templates:
            templates[net] = (old_ref, block_text, delta, lib_id_text)
    return templates


def _attach_orphan_rail_power(text: str, circuit: CanonicalCircuit) -> str:
    root = parse(text)
    lib = first_child(root, "lib_symbols")
    if lib is None:
        return text
    pins = {(ref, pin): point for (ref, pin), point in placed_pins(root, library_pins(lib)).items()}
    rails = set(circuit.rails)
    wires = [((s[0], s[1]), (e[0], e[1])) for _a, _b, _c, s, e in _wire_blocks(text)]
    used = {node for net in rails for node in circuit.nets.get(net, ())}
    used_pins = [point for node, point in pins.items() if node in used]
    orphans = _find_orphan_rail_nodes(pins, rails, circuit, wires, used_pins)
    if not orphans:
        return text
    blocks = _symbol_blocks(text)
    templates = _rail_power_templates(blocks, rails, pins)
    next_ref = 1 + max(
        [int(match.group(1)) for ref in blocks if (match := re.fullmatch(r"#PWR(\d+)", ref))] or [0]
    )
    additions: list[str] = []
    for net, node, point in orphans:
        template = templates.get(net)
        if template is None:
            continue
        addition = _build_power_addition(template, point, next_ref, net, node)
        if addition is None:
            continue
        additions.append(addition)
        next_ref += 1
    if not additions:
        return text
    closing = text.rfind(")")
    return text[:closing] + "".join(additions) + text[closing:]


def _other_property_items(item: _TextItem, items: list[_TextItem]) -> list[_TextItem]:
    return [
        other
        for other in items
        if not (
            other.owner == item.owner
            and other.text == item.text
            and abs(other.point[0] - item.point[0]) < 1e-6
            and abs(other.point[1] - item.point[1]) < 1e-6
        )
    ]


def _property_collides(
    item: _TextItem,
    others: list[_TextItem],
    bodies: list[tuple[str, tuple[float, float, float, float]]],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    labels: list[tuple[float, float, float, float]],
) -> bool:
    if any(_boxes_overlap(item.box, other.box) for other in others):
        return True
    if any(_boxes_overlap(item.box, box) for key, box in bodies if key != item.owner):
        return True
    if any(_segment_enters_box(left, right, item.box) for left, right in wires):
        return True
    return any(_boxes_overlap(item.box, box) for box in labels)


def _candidate_offsets() -> list[tuple[int, int]]:
    candidates: list[tuple[int, int]] = []
    for radius in range(1, 9):
        ring = [
            (dx, dy)
            for dx in range(-radius, radius + 1)
            for dy in range(-radius, radius + 1)
            if max(abs(dx), abs(dy)) == radius
        ]
        candidates.extend(sorted(ring, key=lambda v: (abs(v[0]) + abs(v[1]), v[0], v[1])))
    return candidates


def _candidate_position_clear(
    item: _TextItem,
    point: tuple[float, float],
    angle: float,
    justify: str,
    others: list[_TextItem],
    bodies: list[tuple[str, tuple[float, float, float, float]]],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    labels: list[tuple[float, float, float, float]],
) -> bool:
    box = _label_box(item.text, point, angle, justify, "label")
    if any(_boxes_overlap(box, other.box) for other in others):
        return False
    if any(_boxes_overlap(box, other) for key, other in bodies if key != item.owner):
        return False
    if any(_segment_enters_box(left, right, box) for left, right in wires):
        return False
    return not any(_boxes_overlap(box, other) for other in labels)


def _move_colliding_property(
    text: str,
    item: _TextItem,
    others: list[_TextItem],
    bodies: list[tuple[str, tuple[float, float, float, float]]],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    labels: list[tuple[float, float, float, float]],
) -> str | None:
    style = _property_style(text, item.owner, item.point)
    if style is None:
        return None
    angle, justify = style
    for dx, dy in _candidate_offsets():
        point = (item.point[0] + dx * GRID, item.point[1] + dy * GRID)
        if not _candidate_position_clear(
            item, point, angle, justify, others, bodies, wires, labels
        ):
            continue
        updated = _move_property(text, item.owner, item.point, point)
        if updated is not None:
            return updated
    return None


def _resolve_property_collisions(text: str) -> str:
    for _ in range(80):
        root = parse(text)
        lib = first_child(root, "lib_symbols")
        if lib is None:
            return text
        items = _text_items(root, lib)
        properties = _property_text_items(root)
        wires = [((left, right)) for _, _, _, left, right in _wire_blocks(text)]
        labels = _existing_label_boxes(text)
        bodies = [
            (key, box)
            for key, box in _symbol_body_boxes(root, lib).items()
            if not _instance_ref(key).startswith("#")
        ]
        moved = False
        for item in properties:
            others = _other_property_items(item, items)
            if not _property_collides(item, others, bodies, wires, labels):
                continue
            updated = _move_colliding_property(text, item, others, bodies, wires, labels)
            if updated is not None:
                text = updated
                moved = True
                break
        if not moved:
            break
    return text


def _remove_non_rail_power(text: str, circuit: CanonicalCircuit) -> str:
    rails = set(circuit.rails)
    removals: list[tuple[int, int]] = []
    origin_points: list[tuple[float, float]] = []
    for ref, (start, end, block) in _symbol_blocks(text).items():
        if not ref.startswith("#PWR"):
            continue
        value = re.search(r'\(property "Value" "([^"]+)"', block)
        if value is None or value.group(1) in rails:
            continue
        removals.append((start - 1, end + 1))
        at = re.search(r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)", block)
        if at:
            origin_points.append((float(at.group(1)), float(at.group(2))))
    if not removals:
        return text
    for start, end, _block, left, right in _wire_blocks(text):
        if any(
            _close(point[0], origin[0]) and _close(point[1], origin[1])
            for point in (left, right)
            for origin in origin_points
        ):
            removals.append((start, end))
    for start, end in sorted(removals, reverse=True):
        text = text[:start] + text[end:]
    return text


def _segment_hits_box(
    start: tuple[float, float],
    end: tuple[float, float],
    box: tuple[float, float, float, float],
) -> bool:
    x1, y1 = start
    x2, y2 = end
    bx1, by1, bx2, by2 = box
    if _close(y1, y2):
        return by1 + 1e-6 < y1 < by2 - 1e-6 and max(min(x1, x2), bx1) < min(max(x1, x2), bx2) - 1e-6
    if _close(x1, x2):
        return bx1 + 1e-6 < x1 < bx2 - 1e-6 and max(min(y1, y2), by1) < min(max(y1, y2), by2) - 1e-6
    return True


def _route_path(  # noqa: C901
    start: tuple[float, float],
    end: tuple[float, float],
    boxes: list[tuple[float, float, float, float]],
    foreign_pins: list[tuple[float, float]],
    existing: list[tuple[tuple[float, float], tuple[float, float]]],
) -> list[tuple[tuple[float, float], tuple[float, float]]] | None:
    def ok(segments: list[tuple[tuple[float, float], tuple[float, float]]]) -> bool:
        for seg in segments:
            a, b = seg
            if _close(a[0], b[0]) and _close(a[1], b[1]):
                return False
            if any(_segment_hits_box(a, b, box) for box in boxes):
                return False
            if any(_on_segment(pin, seg) for pin in foreign_pins):
                return False
            for other in existing:
                if _collinear_overlap(seg, other):
                    return False
                cross = _perpendicular_cross(seg, other)
                if (
                    cross is not None
                    and _on_segment(cross, seg)
                    and _on_segment(cross, other)
                    and not (_strict_interior(cross, seg) and _strict_interior(cross, other))
                ):
                    return False
                if _on_segment(other[0], seg) and not _on_segment(other[0], other):
                    return False
                if _on_segment(other[1], seg) and not _on_segment(other[1], other):
                    return False
        return True

    candidates: list[list[tuple[tuple[float, float], tuple[float, float]]]] = []
    (sx, sy), (ex, ey) = start, end
    if _close(sy, ey) or _close(sx, ex):
        candidates.append([(start, end)])
    else:
        candidates.append([(start, (ex, sy)), ((ex, sy), end)])
        candidates.append([(start, (sx, ey)), ((sx, ey), end)])
        x_lanes = sorted({value + offset * GRID for value in (sx, ex) for offset in range(-12, 13)})
        y_lanes = sorted({value + offset * GRID for value in (sy, ey) for offset in range(-12, 13)})
        candidates.extend([(start, (x, sy)), ((x, sy), (x, ey)), ((x, ey), end)] for x in x_lanes)
        candidates.extend([(start, (sx, y)), ((sx, y), (ex, y)), ((ex, y), end)] for y in y_lanes)
    valid = [segments for segments in candidates if ok(segments)]
    if not valid:
        x_lanes = sorted({value + offset * GRID for value in (sx, ex) for offset in range(-12, 13)})
        y_lanes = sorted({value + offset * GRID for value in (sy, ey) for offset in range(-12, 13)})
        for x in x_lanes:
            for y in y_lanes:
                candidates.append(
                    [(start, (sx, y)), ((sx, y), (x, y)), ((x, y), (x, ey)), ((x, ey), end)]
                )
                candidates.append(
                    [(start, (x, sy)), ((x, sy), (x, y)), ((x, y), (ex, y)), ((ex, y), end)]
                )
        valid = [segments for segments in candidates if ok(segments)]
    if not valid:
        return None
    return min(
        valid,
        key=lambda segs: (
            len(segs) - 1,
            sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in segs),
        ),
    )


def _clear_signal_graphics(  # noqa: C901
    text: str,
    circuit: CanonicalCircuit,
    nets: set[str] | None = None,
    points: set[tuple[float, float]] | None = None,
) -> str:
    signal_nets = {name for name in circuit.nets if name not in circuit.rails}
    targets = signal_nets if nets is None else signal_nets & nets
    if not targets:
        return text
    root = parse(text)
    lib = first_child(root, "lib_symbols")
    pins: dict[tuple[str, str], tuple[float, float]] = {}
    if lib is not None:
        pins = {
            (ref, pin): point for (ref, pin), point in placed_pins(root, library_pins(lib)).items()
        }
    coords: set[tuple[float, float]] = set()
    if points is not None:
        coords.update((round(point[0], 4), round(point[1], 4)) for point in points)
    for net in targets:
        for node in circuit.nets[net]:
            point = pins.get(node)
            if point is not None:
                coords.add((round(point[0], 4), round(point[1], 4)))
    label_spans: list[tuple[int, int]] = []
    for match in _LABEL_RE.finditer(text):
        block = match.group(0)
        name = re.search(r'\((?:global_)?label "([^"]+)"', block)
        if name is None or name.group(1) not in targets:
            continue
        at = re.search(r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)", block)
        if at is not None:
            coords.add((round(float(at.group(1)), 4), round(float(at.group(2)), 4)))
        label_spans.append((match.start(), match.end()))
    wire_blocks = _wire_blocks(text)
    removed_wires: list[tuple[int, int]] = []
    removed_segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    removed_ids: set[int] = set()
    changed = True
    while changed:
        changed = False
        for index, (start, end, _block, left, right) in enumerate(wire_blocks):
            if index in removed_ids:
                continue
            left_key = (round(left[0], 4), round(left[1], 4))
            right_key = (round(right[0], 4), round(right[1], 4))
            if (
                left_key not in coords
                and right_key not in coords
                and not any(_on_segment(point, (left, right)) for point in coords)
            ):
                continue
            removed_ids.add(index)
            removed_wires.append((start, end))
            removed_segments.append((left, right))
            coords.add(left_key)
            coords.add(right_key)
            changed = True
    junction_spans: list[tuple[int, int]] = []
    for match in re.finditer(r"(?m)^\t\(junction \(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)", text):
        point = (
            round(float(match.group(1)), 4),
            round(float(match.group(2)), 4),
        )
        if point in coords or any(_on_segment(point, segment) for segment in removed_segments):
            start = match.start() + 1
            junction_spans.append((start - 1, _block_end(text, start) + 1))
    spans = label_spans + removed_wires + junction_spans
    for start, end in sorted(spans, reverse=True):
        text = text[:start] + text[end:]
    return text


def _rewire_signal_nets(  # noqa: C901
    text: str,
    layout: Mapping[str, object],
    circuit: CanonicalCircuit,
    nets: set[str] | None = None,
    points: set[tuple[float, float]] | None = None,
) -> str:
    signal_nets = {name for name in circuit.nets if name not in circuit.rails}
    target_nets = signal_nets if nets is None else signal_nets & nets
    if not target_nets:
        return text
    text = _clear_signal_graphics(text, circuit, target_nets, points)
    root = parse(text)
    lib = first_child(root, "lib_symbols")
    if lib is None:
        return text
    pins = {(ref, pin): point for (ref, pin), point in placed_pins(root, library_pins(lib)).items()}
    body_by_ref: dict[str, list[tuple[float, float, float, float]]] = {}
    for ref, box in body_boxes_for(root, lib):
        body_by_ref.setdefault(ref, []).append(box)
    boxes = [box for group in body_by_ref.values() for box in group]
    _items, frames = _parse_groups(text, layout)
    frame_list = list(frames.values())
    existing: list[tuple[tuple[float, float], tuple[float, float]]] = [
        ((s[0], s[1]), (e[0], e[1])) for _a, _b, _c, s, e in _wire_blocks(text)
    ]
    label_boxes = [*_existing_label_boxes(text), *_pin_text_zones(pins, body_by_ref)]
    all_pins = [(ref, pin, point) for (ref, pin), point in pins.items()]
    pairs_by_mid: dict[str, list[_DividerPair]] = {}
    for pair in _divider_pairs(circuit):
        pairs_by_mid.setdefault(pair.mid_net, []).append(pair)
    additions = ""
    wire_index = 0
    for net_name in sorted(target_nets):
        if net_name in circuit.rails:
            continue
        net_nodes = circuit.nets[net_name]
        net_points: list[tuple[str, str, tuple[float, float]]] = []
        for node in net_nodes:
            point = pins.get(node)
            if point is not None and not node[0].startswith("#"):
                net_points.append((node[0], node[1], point))
        if not net_points:
            continue
        groups: dict[str, list[tuple[str, str, tuple[float, float]]]] = {}
        for ref, pin, point in net_points:
            hit = next((f.name for f in frame_list if f.contains(point)), "outside")
            groups.setdefault(hit, []).append((ref, pin, point))
        for _frame_name, group in sorted(groups.items()):
            foreign = [
                point
                for ref, pin, point in all_pins
                if f"{ref}.{pin}" not in {f"{r}.{p}" for r, p, _ in group}
                and not ref.startswith("#")
            ]
            segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
            base_segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
            tap_mid: tuple[float, float] | None = None
            connected: list[tuple[float, float]] = []
            remaining: list[tuple[float, float]] = []
            group_keys = {(ref, pin) for ref, pin, _point in group}
            tap = None
            for pair in pairs_by_mid.get(net_name, ()):
                candidate = _divider_tap(circuit, pair, pins, group_keys)
                if candidate is None:
                    continue
                tap_segments, _mid, _keys = candidate
                if any(
                    _segment_hits_box(start, end, box)
                    for start, end in tap_segments
                    for box in boxes
                ):
                    continue
                if any(_segment_conflicts(segment, existing, foreign) for segment in tap_segments):
                    continue
                tap = candidate
                break
            ordered_group = sorted(group, key=lambda item: (item[2][0], item[2][1]))
            if tap is not None:
                base_segments, tap_mid, tap_keys = tap
                connected = [item[2] for item in ordered_group if (item[0], item[1]) in tap_keys]
                remaining = [
                    item[2] for item in ordered_group if (item[0], item[1]) not in tap_keys
                ]
                for start, end in base_segments:
                    existing.append((start, end))
            elif len(ordered_group) == 1:
                ref, _pin, pin_point = ordered_group[0]
                pin_x, pin_y = pin_point
                body_boxes = body_by_ref.get(ref)
                nearest_body = (
                    min(
                        body_boxes,
                        key=lambda box: math.hypot(
                            (box[0] + box[2]) / 2.0 - pin_x,
                            (box[1] + box[3]) / 2.0 - pin_y,
                        ),
                    )
                    if body_boxes
                    else None
                )
                stub = _choose_stub(
                    net_name,
                    pin_point,
                    boxes,
                    foreign,
                    existing,
                    label_boxes,
                    body=nearest_body,
                )
                if stub is None:
                    continue
                seg, target, justify = stub
                additions += _wire_element(net_name, wire_index, seg[0], seg[1])
                wire_index += 1
                existing.append(seg)
                additions += _label_element(net_name, target, wire_index, justify)
                wire_index += 1
                label_boxes.append(_label_box_at(net_name, target, justify))
                continue
            else:
                connected = [ordered_group[0][2]]
                remaining = [item[2] for item in ordered_group[1:]]
            while remaining:
                best: (
                    tuple[
                        tuple[float, float],
                        list[tuple[tuple[float, float], tuple[float, float]]],
                    ]
                    | None
                ) = None
                for target in remaining:
                    for source in connected:
                        route = _route_path(source, target, boxes, foreign, existing)
                        if route is None:
                            continue
                        cost = (
                            len(route) - 1,
                            sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in route),
                        )
                        if best is None or cost < best[0]:
                            best = (cost, route)
                if best is None:
                    target = remaining.pop(0)
                    source = connected[0]
                    if _close(source[0], target[0]) or _close(source[1], target[1]):
                        fallback = [(source, target)]
                    else:
                        first = [
                            (source, (target[0], source[1])),
                            ((target[0], source[1]), target),
                        ]
                        second = [
                            (source, (source[0], target[1])),
                            ((source[0], target[1]), target),
                        ]
                        fallback = (
                            first
                            if sum(
                                1
                                for seg in first
                                if any(_segment_hits_box(seg[0], seg[1], box) for box in boxes)
                            )
                            <= sum(
                                1
                                for seg in second
                                if any(_segment_hits_box(seg[0], seg[1], box) for box in boxes)
                            )
                            else second
                        )
                    best = ((99.0, 0.0), fallback)
                    connected.append(target)
                else:
                    route = best[1]
                    target = route[-1][1]
                    if target not in connected:
                        connected.append(target)
                    remaining = [p for p in remaining if p != target]
                segments.extend(best[1])
            straight_pair = (
                tap is None
                and len(ordered_group) == 2
                and not base_segments
                and len(segments) == 1
                and (
                    _close(ordered_group[0][2][0], ordered_group[1][2][0])
                    or _close(ordered_group[0][2][1], ordered_group[1][2][1])
                )
            )
            if straight_pair:
                attached_pair = _attach_label_pair(
                    net_name,
                    ordered_group,
                    boxes,
                    foreign,
                    existing,
                    label_boxes,
                    wire_index,
                )
                if attached_pair is not None:
                    addition, wire_index = attached_pair
                    additions += addition
                    continue
            for start, end in base_segments:
                additions += _wire_element(net_name, wire_index, start, end)
                wire_index += 1
            for start, end in segments:
                additions += _wire_element(net_name, wire_index, start, end)
                existing.append((start, end))
                wire_index += 1
            if tap_mid is not None:
                additions += _junction_element(net_name, tap_mid)
            all_segments = base_segments + segments
            if all_segments:
                attached = _attach_flag(
                    net_name,
                    all_segments,
                    boxes,
                    foreign,
                    existing,
                    label_boxes,
                    wire_index,
                )
                if attached is not None:
                    addition, wire_index = attached
                    additions += addition
    closing = text.rfind(")")
    return text[:closing] + additions + text[closing:]


def _add_missing_junctions(text: str) -> str:
    from harness.gates.schematic_geometry import _junction_nodes

    root = parse(text)
    lib = first_child(root, "lib_symbols")
    if lib is None:
        return text
    pins = placed_pins(root, library_pins(lib))
    wires = [((s[0], s[1]), (e[0], e[1])) for _a, _b, _c, s, e in _wire_blocks(text)]
    existing = [
        (float(match.group(1)), float(match.group(2)))
        for match in re.finditer(
            r"(?m)^\t\(junction \(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)", text
        )
    ]
    additions = ""
    for node in _junction_nodes(wires, pins):
        if any(_close(node[0], point[0]) and _close(node[1], point[1]) for point in existing):
            continue
        additions += _junction_element("auto", node)
    if not additions:
        return text
    closing = text.rfind(")")
    return text[:closing] + additions + text[closing:]


def _split_wires_at_junctions(text: str) -> str:
    junctions = list(
        dict.fromkeys(
            (round(float(match.group(1)), 4), round(float(match.group(2)), 4))
            for match in re.finditer(r"\(junction \(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)", text)
        )
    )
    if not junctions:
        return text
    replacements: list[tuple[int, int, str]] = []
    for start_index, end_index, block, start, end in _wire_blocks(text):
        cuts = [point for point in junctions if _strict_interior(point, (start, end))]
        if not cuts:
            continue
        if _close(start[1], end[1]):
            cuts.sort(key=lambda point: point[0], reverse=end[0] < start[0])
        else:
            cuts.sort(key=lambda point: point[1], reverse=end[1] < start[1])
        points = [start, *cuts, end]
        token_match = re.search(r'\(uuid "([^"]+)"\)', block)
        original = token_match.group(1) if token_match is not None else ""
        pieces: list[str] = []
        for index, (left, right) in enumerate(pairwise(points)):
            piece = re.sub(
                r"\(pts \(xy (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\) "
                r"\(xy (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)\)",
                f"(pts (xy {_num(left[0])} {_num(left[1])}) "
                f"(xy {_num(right[0])} {_num(right[1])}))",
                block,
                count=1,
            )
            if index:
                token = str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"harness-placement-split:{original}:{index}",
                    )
                )
                piece = re.sub(r'\(uuid "[^"]+"\)', f'(uuid "{token}")', piece, count=1)
            pieces.append(piece)
        replacements.append((start_index, end_index, "".join(pieces)))
    for start_index, end_index, replacement in sorted(replacements, reverse=True):
        text = text[:start_index] + replacement + text[end_index:]
    return text


def _space_decoupling_rails(  # noqa: C901
    text: str,
    layout: Mapping[str, object],
    circuit: CanonicalCircuit,
) -> str:
    _items, frames = _parse_groups(text, layout)
    targets = [frame for name, frame in frames.items() if name in {"decoupling", "power"}]
    if not targets:
        return text
    root = parse(text)
    lib = first_child(root, "lib_symbols")
    if lib is None:
        return text
    pins = {(ref, pin): point for (ref, pin), point in placed_pins(root, library_pins(lib)).items()}
    pin_net: dict[tuple[str, str], str] = {}
    for net, nodes in circuit.nets.items():
        for node in nodes:
            pin_net[node] = net
    rails = set(circuit.rails)
    replacements: list[tuple[int, int, str]] = []
    for frame in targets:
        refs = [
            ref
            for item in frame.items
            if item.kind == "symbol" and (ref := _property(item.node, "Reference")) is not None
        ]
        groups: dict[str, list[str]] = {}
        for ref in refs:
            if ref.startswith("#"):
                continue
            nets = {
                pin_net[(ref, pin)]
                for (r, pin) in pins
                if r == ref and (ref, pin) in pin_net and pin_net[(ref, pin)] in rails
            }
            supply = [net for net in nets if "GND" not in net.upper()]
            chosen = supply if len(supply) == 1 else list(nets) if len(nets) == 1 else []
            if len(chosen) == 1:
                groups.setdefault(chosen[0], []).append(ref)
        if len(groups) < 2:
            continue

        def point_key(point: tuple[float, float]) -> tuple[float, float]:
            return (round(point[0], 4), round(point[1], 4))

        def cluster(seeds: set[str], frame: _GroupFrame = frame) -> set[int]:  # noqa: C901
            selected: set[int] = set()
            nodes: set[tuple[float, float]] = set()
            for item in frame.items:
                if item.kind == "symbol" and _property(item.node, "Reference") in seeds:
                    selected.add(id(item))
                    nodes.update(point_key(point) for point in item.pins)
            changed = True
            while changed:
                changed = False
                for item in frame.items:
                    if id(item) in selected or item.kind not in _MOVABLE_KINDS:
                        continue
                    if item.kind == "wire":
                        if any(point_key(point) in nodes for point in item.points):
                            selected.add(id(item))
                            before = len(nodes)
                            nodes.update(point_key(point) for point in item.points)
                            changed = changed or len(nodes) != before
                    elif item.kind in ("label", "global_label", "junction", "no_connect"):
                        if any(point_key(point) in nodes for point in item.points):
                            selected.add(id(item))
                    elif item.kind == "symbol" and any(
                        point_key(point) in nodes for point in item.pins
                    ):
                        selected.add(id(item))
                        before = len(nodes)
                        nodes.update(point_key(point) for point in item.pins)
                        changed = changed or len(nodes) != before
            return selected

        entries: list[tuple[set[int], list[tuple[float, float]]]] = []
        for refs_group in groups.values():
            ids = cluster(set(refs_group))
            points = [point for item in frame.items if id(item) in ids for point in item.points]
            if points:
                entries.append((ids, points))
        entries.sort(key=lambda entry: min(point[1] for point in entry[1]))
        shift_total = 0.0
        prev_bottom: float | None = None
        for ids, points in entries:
            top = min(point[1] for point in points)
            group_bottom = max(point[1] for point in points)
            dy = 0.0
            if prev_bottom is not None and top + shift_total < prev_bottom + 10 * GRID:
                dy = prev_bottom + 10 * GRID - (top + shift_total)
            if dy > 0.0:
                replacements.extend(
                    (item.start, item.end, _shift_item(item.block, 0.0, dy))
                    for item in frame.items
                    if id(item) in ids
                )
            shift_total += dy
            prev_bottom = group_bottom + shift_total
        if shift_total > 0.0:
            new_y2 = frame.y2 + shift_total
            replacements.append(
                (
                    frame.rect.start,
                    frame.rect.end,
                    _set_rect(frame.rect.block, frame.x1, frame.y1, frame.x2, new_y2),
                )
            )
    return _apply_replacements(text, replacements)


def _apply_right_of_hints(  # noqa: C901
    kicad_text: str,
    layout: Mapping[str, object],
    circuit: CanonicalCircuit,
    affected: set[str] | None = None,
    affected_points: set[tuple[float, float]] | None = None,
) -> str:
    placement_raw = layout.get("placement")
    if not isinstance(placement_raw, dict):
        return kicad_text
    placement = cast(dict[object, object], placement_raw)
    right_raw = placement.get("right_of")
    left_raw = placement.get("left_of")
    right_of = (
        {
            str(key): str(value)
            for key, value in cast(dict[object, object], right_raw).items()
            if isinstance(key, str) and isinstance(value, str)
        }
        if isinstance(right_raw, dict)
        else {}
    )
    left_of = (
        {
            str(key): str(value)
            for key, value in cast(dict[object, object], left_raw).items()
            if isinstance(key, str) and isinstance(value, str)
        }
        if isinstance(left_raw, dict)
        else {}
    )
    gaps_raw = placement.get("gaps")
    gaps = (
        {
            str(key): int(value)
            for key, value in cast(dict[object, object], gaps_raw).items()
            if isinstance(key, str) and isinstance(value, int)
        }
        if isinstance(gaps_raw, dict)
        else {}
    )
    hints = [(part, anchor, "right") for part, anchor in sorted(right_of.items())]
    hints.extend((part, anchor, "left") for part, anchor in sorted(left_of.items()))
    if not hints:
        return kicad_text
    ordered_hints: list[tuple[str, str, str]] = []
    pending = list(hints)
    while pending:
        progressed = False
        for hint in list(pending):
            part, anchor, _side = hint
            if any(other_part == anchor for other_part, _a, _s in pending):
                continue
            ordered_hints.append(hint)
            pending.remove(hint)
            progressed = True
        if not progressed:
            ordered_hints.extend(pending)
            break

    root = parse(kicad_text)
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        return kicad_text
    lib_pins = library_pins(lib_symbols)
    pins_by_ref: dict[str, dict[str, tuple[float, float]]] = {}
    for (ref, pin), point in placed_pins(root, lib_pins).items():
        pins_by_ref.setdefault(ref, {})[pin] = point
    boxes = dict(body_boxes_for(root, lib_symbols))

    for part, anchor, side in ordered_hints:
        if (
            part not in pins_by_ref
            or anchor not in pins_by_ref
            or part not in boxes
            or anchor not in boxes
        ):
            continue
        shared = _shared_nets(circuit, part, anchor)
        if not shared:
            continue
        blocks = _symbol_blocks(kicad_text)
        if part not in blocks or anchor not in blocks:
            continue
        p_start, p_end, p_block = blocks[part]
        a_box = boxes[anchor]
        p_box = boxes[part]
        gap = gaps.get(part, 6)
        if side == "right":
            new_left = a_box[2] + gap * GRID
        else:
            new_left = a_box[0] - gap * GRID - (p_box[2] - p_box[0])
        new_left = round(new_left / GRID) * GRID
        dx = round((new_left - p_box[0]) / GRID) * GRID
        y_diffs = [
            pins_by_ref[anchor][anchor_pin][1] - pins_by_ref[part][part_pin][1]
            for part_pin, anchor_pin, _ in shared.values()
        ]
        base_dy = round(statistics.median(y_diffs) / GRID) * GRID
        candidates = sorted({base_dy - GRID, base_dy, base_dy + GRID})

        label_anchors = _label_anchors(kicad_text, set(shared))
        existing_wires = [
            ((start[0], start[1]), (end[0], end[1]))
            for _s, _e, _b, start, end in _wire_blocks(kicad_text)
            if not any(
                _close(point[0], anchor[0]) and _close(point[1], anchor[1])
                for point in (start, end)
                for anchor in label_anchors
            )
        ]
        part_pin_points = list(pins_by_ref[part].values())
        anchor_pin_points = list(pins_by_ref[anchor].values())
        all_pins = [point for pins in pins_by_ref.values() for point in pins.values()]

        best: (
            tuple[
                tuple[float, float, float],
                float,
                list[tuple[tuple[float, float], tuple[float, float]]],
                list[tuple[str, tuple[float, float], tuple[float, float]]],
                list[tuple[str, list[tuple[tuple[float, float], tuple[float, float]]]]],
            ]
            | None
        ) = None
        for dy in candidates:
            routes: list[tuple[tuple[float, float], tuple[float, float]]] = []
            new_wires: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
            net_routes: list[tuple[str, list[tuple[tuple[float, float], tuple[float, float]]]]] = []
            bends = 0
            crossings = 0
            ok = True
            for net_name in sorted(shared):
                part_pin, anchor_pin, _ = shared[net_name]
                start = (
                    pins_by_ref[anchor][anchor_pin][0],
                    pins_by_ref[anchor][anchor_pin][1],
                )
                end = (
                    pins_by_ref[part][part_pin][0] + dx,
                    pins_by_ref[part][part_pin][1] + dy,
                )
                same_net_points = {
                    pins_by_ref[ref][pin]
                    for node in circuit.nets.get(net_name, ())
                    for ref, pin in (node,)
                    if ref in pins_by_ref and pin in pins_by_ref[ref]
                }
                foreign = [
                    pin
                    for pin in all_pins
                    if pin
                    not in (
                        pins_by_ref[anchor][anchor_pin],
                        pins_by_ref[part][part_pin],
                    )
                    and pin not in same_net_points
                ]
                route = _route(start, end, existing_wires + routes, foreign)
                if route is None:
                    ok = False
                    break
                bends += len(route) - 1
                net_routes.append((net_name, route))
                for segment in route:
                    for other in existing_wires:
                        cross = _perpendicular_cross(segment, other)
                        if (
                            cross
                            and _strict_interior(cross, segment)
                            and _strict_interior(cross, other)
                        ):
                            crossings += 1
                    routes.append(segment)
                    new_wires.append((net_name, segment[0], segment[1]))
            if not ok:
                continue
            length = sum(abs(seg[0][0] - seg[1][0]) + abs(seg[0][1] - seg[1][1]) for seg in routes)
            score = (float(bends), float(crossings), length)
            if best is None or score < best[0]:
                best = (score, dy, routes, new_wires, net_routes)
        if best is None:
            dy = min(candidates, key=lambda value: abs(value - base_dy))
            best = ((99.0, 0.0, 0.0), dy, [], [], [])
        _score, dy, _routes, new_wires, net_routes = best
        if affected is not None and (dx or dy):
            for net_name, nodes in circuit.nets.items():
                if net_name in circuit.rails or not any(node[0] == part for node in nodes):
                    continue
                affected.add(net_name)
                if affected_points is not None:
                    for node_ref, node_pin in nodes:
                        if node_ref != part:
                            continue
                        point = pins_by_ref[part].get(node_pin)
                        if point is not None:
                            affected_points.add(point)
        shifted = _shift_block(p_block, dx, dy)
        power_replacements = _attached_power_replacements(
            kicad_text, list(pins_by_ref[part].values()), dx, dy
        )
        replacements = [(p_start, p_end, shifted), *power_replacements]
        kicad_text = _apply_replacements(kicad_text, replacements)
        new_body = (p_box[0] + dx, p_box[1] + dy, p_box[2] + dx, p_box[3] + dy)
        kicad_text = _expand_group_frame(kicad_text, p_box, new_body)
        pins_by_ref[part] = {
            pin: (point[0] + dx, point[1] + dy) for pin, point in pins_by_ref[part].items()
        }
        boxes[part] = (p_box[0] + dx, p_box[1] + dy, p_box[2] + dx, p_box[3] + dy)
        kicad_text = _drop_motor_stubs(
            kicad_text, label_anchors, anchor_pin_points + part_pin_points
        )
        kicad_text = _strip_net_labels(kicad_text, set(shared))
        additions = "".join(
            _wire_element(net_name, index, start, end)
            for index, (net_name, start, end) in enumerate(new_wires)
        )
        additions += "".join(
            _label_element(net_name, _label_point(route), index)
            for index, (net_name, route) in enumerate(net_routes)
        )
        closing = kicad_text.rfind(")")
        kicad_text = kicad_text[:closing] + additions + kicad_text[closing:]
    return kicad_text


def apply_placement_hints(
    kicad_text: str,
    layout: Mapping[str, object],
    circuit: CanonicalCircuit,
) -> str:
    sheets = layout.get("sheets")
    groups = cast(dict[str, object], sheets) if isinstance(sheets, dict) else None
    validate_placement_plan(layout, groups, circuit)
    kicad_text = _apply_rows_and_titles(kicad_text, layout)
    placement = layout.get("placement")
    placement_table = cast(dict[object, object], placement) if isinstance(placement, dict) else {}
    units = placement_table.get("units")
    if isinstance(units, dict):
        for unit_key, target in sorted(cast(dict[object, object], units).items()):
            if isinstance(unit_key, str) and isinstance(target, str):
                kicad_text = _move_unit(kicad_text, layout, unit_key, target)
    affected: set[str] = set()
    affected_points: set[tuple[float, float]] = set()
    kicad_text = _apply_right_of_hints(kicad_text, layout, circuit, affected, affected_points)
    kicad_text = _stack_dividers(kicad_text, layout, circuit, affected, affected_points)
    kicad_text = _normalize_power_values(kicad_text)
    kicad_text = _rewrite_power_glyphs(kicad_text)
    kicad_text = _remove_non_rail_power(kicad_text, circuit)
    kicad_text = _resolve_property_collisions(kicad_text)
    if affected:
        kicad_text = _rewire_signal_nets(kicad_text, layout, circuit, affected, affected_points)
        kicad_text = _add_missing_junctions(kicad_text)
        kicad_text = _split_wires_at_junctions(kicad_text)
    kicad_text = _apply_rows_and_titles(kicad_text, layout)
    kicad_text = _space_decoupling_rails(kicad_text, layout, circuit)
    kicad_text = _prune_dangling_rail_branches(kicad_text, circuit)
    kicad_text = _attach_orphan_rail_power(kicad_text, circuit)
    kicad_text = _resolve_property_collisions(kicad_text)
    return kicad_text
