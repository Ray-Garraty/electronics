from __future__ import annotations

import re
import statistics
import uuid
from collections.abc import Mapping
from typing import cast

from harness.gates.circuit import CanonicalCircuit
from harness.gates.connectivity import library_pins, placed_pins
from harness.gates.schematic import body_boxes_for
from harness.gates.sexpr import first_child, parse

GRID = 1.27
_AT_RE = re.compile(r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)( -?\d+)?\)")
_WIRE_RE = re.compile(r"(?m)^\t\(wire\n.*?\n\t\)\n", re.DOTALL)
_LABEL_RE = re.compile(r"(?m)^\t\((?:global_)?label\b.*?\n\t\)\n", re.DOTALL)
_SYMBOL_RE = re.compile(r"(?m)^\t\(symbol\n")
_RECT_RE = re.compile(r"(?m)^\t\(rectangle\b")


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


def _label_element(net: str, point: tuple[float, float], index: int) -> str:
    token = uuid.uuid5(uuid.NAMESPACE_URL, f"harness-placement-label:{net}:{index}:{point}")
    return (
        f'\t(label "{net}" (at {_num(point[0])} {_num(point[1])} 0)\n'
        "\t\t(effects (font (size 1.27 1.27)) (justify left bottom))\n"
        f'\t\t(uuid "{token}")\n'
        "\t)\n"
    )


def _label_point(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
) -> tuple[float, float]:
    horizontal = [seg for seg in segments if _close(seg[0][1], seg[1][1])]
    chosen = max(horizontal or segments, key=lambda seg: abs(seg[1][0] - seg[0][0]))
    (x1, y1), (x2, _y2) = chosen
    target = x1 + 0.75 * (x2 - x1)
    grid_x = round(target / GRID) * GRID
    low, high = min(x1, x2), max(x1, x2)
    if not (low + GRID * 0.5 <= grid_x <= high - GRID * 0.5):
        grid_x = target
    return (grid_x, y1)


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
        refs = {ref for ref, _ in nodes}
        if refs != {part, anchor}:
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


def apply_placement_hints(  # noqa: C901
    kicad_text: str,
    layout: Mapping[str, object],
    circuit: CanonicalCircuit,
) -> str:
    placement_raw = layout.get("placement")
    if not isinstance(placement_raw, dict):
        return kicad_text
    placement = cast(dict[object, object], placement_raw)
    right_raw = placement.get("right_of")
    if not isinstance(right_raw, dict) or not right_raw:
        return kicad_text
    right_of = {
        str(key): str(value)
        for key, value in cast(dict[object, object], right_raw).items()
        if isinstance(key, str) and isinstance(value, str)
    }
    if not right_of:
        return kicad_text

    root = parse(kicad_text)
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        return kicad_text
    lib_pins = library_pins(lib_symbols)
    pins_by_ref: dict[str, dict[str, tuple[float, float]]] = {}
    for (ref, pin), point in placed_pins(root, lib_pins).items():
        pins_by_ref.setdefault(ref, {})[pin] = point
    boxes = dict(body_boxes_for(root, lib_symbols))

    for part, anchor in sorted(right_of.items()):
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
        new_left = a_box[2] + 14 * GRID
        dx = new_left - p_box[0]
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
                foreign = [
                    pin
                    for pin in all_pins
                    if pin
                    not in (
                        pins_by_ref[anchor][anchor_pin],
                        pins_by_ref[part][part_pin],
                    )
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
            continue
        _score, dy, _routes, new_wires, net_routes = best
        shifted = _shift_block(p_block, dx, dy)
        kicad_text = kicad_text[:p_start] + shifted + kicad_text[p_end:]
        new_body = (p_box[0] + dx, p_box[1] + dy, p_box[2] + dx, p_box[3] + dy)
        kicad_text = _expand_group_frame(kicad_text, p_box, new_body)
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
