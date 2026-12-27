"""DG5: export a resolved diagen ``Drawing`` as a KiCad schematic.

The exporter consumes the same drawing and layout the renderer will use. It
copies the board's embedded KiCad ``lib_symbols`` snapshots verbatim, places
one instance per imported symbol, emits the routed wires and junctions, adds
power symbols for rail nets, no-connect marks for unused pins and one local
label per signal net so the exported netlist keeps the canonical names.
"""

from __future__ import annotations

import itertools
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol, cast

from diagen.engine import build_once, score  # pyright: ignore[reportUnknownVariableType]  # DG7: vendored diagen is untyped
from diagen.geom import Drawing
from diagen.layout import Layout, Node
from diagen.netlist import Circuit
from diagen.symbols import Pin

from harness.gates.connectivity import on_segment, transform_point
from harness.gates.netlist import Netlist
from harness.gates.schematic_geometry import junction_points
from harness.gates.sexpr import quote
from harness.stages.diagen_adapter import (
    GRID_MM,
    DiagenAdapterError,
    ImportedSymbol,
    SymbolTable,
)
from harness.stages.schematic_layout import (
    AlignedDeterministicLayout,
    DeterministicLayout,
    SchematicLayoutError,
)

_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://pcb-harness.invalid/diagen-kicad")
_ANGLE_ORDER = (0, 90, 180, 270)
_MIRRORS: tuple[str | None, ...] = (None, "x", "y")


class DiagenExportError(Exception):
    """The resolved drawing cannot be exported as a valid KiCad schematic."""


@dataclass(frozen=True)
class KiCadExport:
    text: str
    symbols: int
    wires: int
    junctions: int
    no_connects: int


class _PlacedTransform(Protocol):
    def pt(self, p: tuple[float, float]) -> tuple[float, float]: ...


class _PlacedInst(Protocol):
    def moved(self, dx: float, dy: float) -> _PlacedTransform: ...


class _Railable(Protocol):
    def rail_kind(self, net: str) -> str | None: ...


def _rail_kind(circuit: _Railable, net: str) -> str | None:
    return circuit.rail_kind(net)


def _uuid(*parts: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, ":".join(parts)))


def _mm(value: float) -> str:
    text = f"{value * GRID_MM:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _match_paren(source: str, start: int) -> int:
    """Return the index just past the closing paren that balances ``start``."""
    depth = 0
    quoted = False
    escaped = False
    for index in range(start, len(source)):
        character = source[index]
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return index + 1
    return -1


def _lib_symbols_block(source: str) -> str:
    start = source.find("(lib_symbols")
    if start < 0:
        raise DiagenExportError("source schematic has no lib_symbols block")
    end = _match_paren(source, start)
    if end < 0:
        raise DiagenExportError("source schematic has an unterminated lib_symbols block")
    indent = start - (source.rfind("\n", 0, start) + 1)
    lines = source[start:end].split("\n")
    normalised = [lines[0]]
    for line in lines[1:]:
        remove = min(len(line) - len(line.lstrip(" ")), indent)
        normalised.append(line[remove:])
    return "\n".join(normalised)


def _lib_symbol_names(block: str) -> set[str]:
    names: set[str] = set()
    for match in block.split('(symbol "')[1:]:
        name = match.split('"', 1)[0]
        if name:
            names.add(name)
    return names


def _pin_point(
    entry: ImportedSymbol, pin: Pin, inst: _PlacedInst, node: Node
) -> tuple[float, float]:
    placed = inst.moved(node.x, node.y)
    return placed.pt((pin.x, pin.y))


def _orientation(
    entry: ImportedSymbol, desired: dict[str, tuple[float, float]]
) -> tuple[float, float, int, str | None]:
    first = next(iter(entry.symbol.pins))
    pin = entry.symbol.pins[first]
    local = (pin.x, -pin.y)
    for mirror in _MIRRORS:
        for angle in _ANGLE_ORDER:
            dx, dy = transform_point(local[0], local[1], angle, mirror)
            px = desired[first][0] - dx
            py = desired[first][1] - dy
            matched = True
            for canonical, candidate in entry.symbol.pins.items():
                ox, oy = transform_point(candidate.x, -candidate.y, angle, mirror)
                expected = desired[canonical]
                if abs(px + ox - expected[0]) > 1e-6 or abs(py + oy - expected[1]) > 1e-6:
                    matched = False
                    break
            if matched:
                return (px, py, angle, mirror)
    raise DiagenExportError(
        f"{entry.reference}: cannot derive a KiCad orientation for {entry.lib_id}"
    )


def _segments(
    drawing: Drawing,
    stub_splits: Mapping[str, Iterable[tuple[int, int]]] | None = None,
) -> dict[str, list[tuple[tuple[int, int], tuple[int, int]]]]:
    """Split merged runs where another wire of the same net meets their interior.

    The router joins branches to an existing run in its middle; KiCad needs a
    shared endpoint (and a junction) there, so split each run at every other
    run's endpoint that lands inside it. Label stubs attached to a run interior
    also need the run split at their base, or KiCad loses the run's continuity
    at the junction.
    """
    result: dict[str, list[tuple[tuple[int, int], tuple[int, int]]]] = {}
    junction_points = {(round(x), round(y)) for x, y in drawing.junctions}
    for net in sorted(drawing.wires):
        raw = [tuple((round(p[0]), round(p[1])) for p in seg) for seg in drawing.wires[net]]
        points = {point for seg in raw for point in seg} | junction_points
        points |= set(stub_splits.get(net, ()) if stub_splits else ())
        split: list[tuple[tuple[int, int], tuple[int, int]]] = []
        for seg in raw:
            if len(seg) != 2:
                raise DiagenExportError(f"net '{net}': wire is not a straight segment")
            start, end = seg
            if start[1] == end[1]:
                inner = sorted(
                    point
                    for point in points
                    if point[1] == start[1]
                    and min(start[0], end[0]) < point[0] < max(start[0], end[0])
                )
            elif start[0] == end[0]:
                inner = sorted(
                    point
                    for point in points
                    if point[0] == start[0]
                    and min(start[1], end[1]) < point[1] < max(start[1], end[1])
                )
            else:
                inner = []
            chain = [start, *inner, end]
            for left, right in itertools.pairwise(chain):
                split.append((left, right))
        result[net] = split
    return result


def _wire_texts(
    drawing: Drawing,
    stub_splits: Mapping[str, Iterable[tuple[int, int]]] | None = None,
) -> list[str]:
    lines: list[str] = []
    for net, segments in _segments(drawing, stub_splits).items():
        for index, (start, end) in enumerate(segments):
            (x0, y0), (x1, y1) = start, end
            identity = f"wire:{net}:{index}:{x0},{y0}:{x1},{y1}"
            lines.append(
                "\n".join(
                    [
                        "  (wire",
                        "    (pts",
                        f"      (xy {_mm(x0)} {_mm(y0)})",
                        f"      (xy {_mm(x1)} {_mm(y1)}))",
                        "    (stroke",
                        "      (width 0)",
                        "      (type default))",
                        f"    (uuid {_uuid(identity)}))",
                    ]
                )
            )
    return lines


def _stub_wire_texts(
    stubs: list[tuple[tuple[float, float], tuple[float, float]]],
) -> list[str]:
    lines: list[str] = []
    for index, (start, end) in enumerate(stubs):
        identity = f"stub:{index}:{start[0]},{start[1]}:{end[0]},{end[1]}"
        lines.append(
            "\n".join(
                [
                    "  (wire",
                    "    (pts",
                    f"      (xy {_mm(start[0] / GRID_MM)} {_mm(start[1] / GRID_MM)})",
                    f"      (xy {_mm(end[0] / GRID_MM)} {_mm(end[1] / GRID_MM)}))",
                    "    (stroke",
                    "      (width 0)",
                    "      (type default))",
                    f"    (uuid {_uuid(identity)}))",
                ]
            )
        )
    return lines


def _junction_texts_at(points: Iterable[tuple[float, float]]) -> list[str]:
    lines: list[str] = []
    unique = sorted({(round(x, 4), round(y, 4)) for x, y in points})
    for index, (x, y) in enumerate(unique):
        identity = f"junction:{index}:{x},{y}"
        lines.append(
            "\n".join(
                [
                    "  (junction",
                    f"    (at {_mm(x / GRID_MM)} {_mm(y / GRID_MM)})",
                    "    (diameter 0)",
                    "    (color 0 0 0 0)",
                    f"    (uuid {_uuid(identity)}))",
                ]
            )
        )
    return lines


def _fits_property(
    text: str,
    anchor: tuple[float, float],
    justify: str,
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    bodies: list[tuple[float, float, float, float]],
) -> bool:
    box = _label_box(text, anchor, justify)
    if any(_box_has_wire_start(box, start, end) for start, end in wires):
        return False
    return not any(_boxes_overlap(box, body) for body in bodies)


def _box_has_wire_start(
    box: tuple[float, float, float, float],
    start: tuple[float, float],
    end: tuple[float, float],
) -> bool:
    return _segment_enters_box(start, end, box)


def _property_placement(
    text: str,
    anchor: tuple[float, float],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    bodies: list[tuple[float, float, float, float]],
) -> tuple[tuple[float, float], str]:
    step = GRID_MM * 2
    for offset in (0.0, -step, step, -2 * step, 2 * step):
        candidate = (anchor[0], anchor[1] + offset)
        for justify in ("left", "right"):
            if _fits_property(text, candidate, justify, wires, bodies):
                return candidate, justify
    return anchor, "left"


def _symbol_text(
    entry: ImportedSymbol,
    inst: _PlacedInst,
    node: Node,
    project: str,
    path: str,
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    other_bodies: list[tuple[float, float, float, float]],
) -> str:
    desired = {
        canonical: _pin_point(entry, pin, inst, node)
        for canonical, pin in entry.symbol.pins.items()
    }
    px, py, angle, mirror = _orientation(entry, desired)
    identity = f"symbol:{entry.component_id}"
    values = {
        "Reference": entry.reference,
        "Value": entry.value,
        "Footprint": entry.footprint,
        "Datasheet": entry.datasheet,
    }
    lines = [
        "  (symbol",
        f"    (lib_id {quote(entry.lib_id)})",
        f"    (at {_mm(px)} {_mm(py)} {angle})",
    ]
    if mirror is not None:
        lines.append(f"    (mirror {mirror})")
    lines += [
        f"    (unit {entry.unit})",
        "    (exclude_from_sim no)",
        "    (in_bom yes)",
        "    (on_board yes)",
        "    (dnp no)",
        f"    (uuid {_uuid(identity)})",
    ]
    for name in ("Reference", "Value", "Footprint", "Datasheet"):
        hidden = name in ("Footprint", "Datasheet")
        if hidden:
            origin, justify = (px, py), None
        else:
            chosen, justify = _property_placement(
                values[name],
                (px * GRID_MM, py * GRID_MM),
                wires,
                other_bodies,
            )
            origin = (chosen[0] / GRID_MM, chosen[1] / GRID_MM)
        effects = [
            "      (effects",
            *(["        (hide yes)"] if hidden else []),
            *([f"        (justify {justify})"] if justify else []),
            "        (font",
            "          (size 1.27 1.27))))",
        ]
        lines += [
            f"    (property {quote(name)} {quote(values[name])}",
            f"      (at {_mm(origin[0])} {_mm(origin[1])} 0)",
            *effects,
        ]
    numbers = sorted({pin.number for pin in entry.pins.values()})
    for number in numbers:
        lines.append(f"    (pin {quote(number)}")
        lines.append(f"      (uuid {_uuid(identity, f'pin:{number}')}))")
    lines += [
        "    (instances",
        f"      (project {quote(project)}",
        f"        (path {quote(path)}",
        f"          (reference {quote(entry.reference)})",
        f"          (unit {entry.unit})))))",
    ]
    return "\n".join(lines)


def _power_text(
    net: str,
    lib_id: str,
    point: tuple[float, float],
    reference: str,
    project: str,
    path: str,
    kind: str,
) -> str:
    x, y = point
    identity = f"{kind}:{reference}:{net}"
    return "\n".join(
        [
            "  (symbol",
            f"    (lib_id {quote(lib_id)})",
            f"    (at {_mm(x)} {_mm(y)} 0)",
            "    (unit 1)",
            "    (exclude_from_sim yes)",
            "    (in_bom no)",
            "    (on_board yes)",
            "    (dnp no)",
            f"    (uuid {_uuid(identity)})",
            f'    (property "Reference" {quote(reference)}',
            f"      (at {_mm(x)} {_mm(y)} 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            f'    (property "Value" {quote(net)}',
            f"      (at {_mm(x)} {_mm(y)} 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            '    (property "Footprint" ""',
            f"      (at {_mm(x)} {_mm(y)} 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            '    (property "Datasheet" ""',
            f"      (at {_mm(x)} {_mm(y)} 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            '    (pin "1"',
            f"      (uuid {_uuid(identity, 'pin:1')}))",
            "    (instances",
            f"      (project {quote(project)}",
            f"        (path {quote(path)}",
            f"          (reference {quote(reference)})",
            "          (unit 1)))))",
        ]
    )


def _power_symbol_def(lib_id: str, kind: str | None = None) -> str:
    """A minimal standard power symbol for a board snapshot that lacks one.

    The placed instances already reference KiCad's ``power:<net>`` convention;
    this only supplies geometry when the committed ``lib_symbols`` predates
    that symbol. Pin type carries the ERC semantics (power_in, or power_out for
    ``PWR_FLAG``). A PWR_FLAG drives ERC through its power_out pin and does not
    name a global net, so it is not marked ``(power)``.
    """
    net = lib_id.split(":", 1)[-1]
    flag = net == "PWR_FLAG"
    reference = "#FLG" if flag else "#PWR"
    pin_type = "power_out" if flag else "power_in"
    if kind is None:
        lowered = net.lower()
        kind = (
            "gnd"
            if lowered in {"0", "gnd", "ground", "vss", "agnd", "dgnd", "com"} or "gnd" in lowered
            else "neg"
            if lowered.startswith("-") or lowered in {"vee", "v-"}
            else "pos"
        )
    origin_y = 1.27 if kind == "pos" else -1.27
    value_y = 3.81 if kind == "pos" else -3.81
    lines = [f'  (symbol "{lib_id}"']
    if not flag:
        lines.append("    (power)")
    lines += [
        "    (pin_numbers hide)",
        "    (pin_names (offset 0))",
        "    (exclude_from_sim no)",
        "    (in_bom no)",
        "    (on_board yes)",
        f'    (property "Reference" "{reference}"',
        "      (at 0 -6.35 0)",
        "      (effects (font (size 1.27 1.27)) (hide yes)))",
        f'    (property "Value" "{net}"',
        f"      (at 0 {value_y:g} 0)",
        "      (effects (font (size 1.27 1.27))))",
        '    (property "Footprint" ""',
        "      (at 0 0 0)",
        "      (effects (font (size 1.27 1.27)) (hide yes)))",
        '    (property "Datasheet" ""',
        "      (at 0 0 0)",
        "      (effects (font (size 1.27 1.27)) (hide yes)))",
        f'    (symbol "{net}_0_1"',
        "      (polyline",
        f"        (pts (xy 0 0) (xy 0 {origin_y:g}))",
        "        (stroke (width 0) (type default))",
        "        (fill (type none)))",
        "      (polyline",
        f"        (pts (xy -1.27 {origin_y:g}) (xy 1.27 {origin_y:g}))",
        "        (stroke (width 0) (type default))",
        "        (fill (type none))))",
        f'    (symbol "{net}_1_1"',
        f"      (pin {pin_type} line",
        "        (at 0 0 0)",
        "        (length 0)",
        f'        (name "{net}" (effects (font (size 1.27 1.27))))',
        '        (number "1" (effects (font (size 1.27 1.27)))))))',
    ]
    return "\n".join(lines)


def _augment_lib_symbols(
    lib_symbols: str, names: set[str], rail_kinds: Mapping[str, str]
) -> tuple[str, set[str]]:
    additions: list[str] = []
    wanted = {"local:PWR_FLAG", *(f"power:{net}" for net in sorted(rail_kinds))}
    for lib_id in sorted(wanted):
        if lib_id not in names:
            kind = rail_kinds.get(lib_id.split(":", 1)[-1]) if lib_id.startswith("power:") else None
            additions.append(_power_symbol_def(lib_id, kind))
            names.add(lib_id)
    if not additions:
        return lib_symbols, names
    body = lib_symbols[:-1].rstrip()
    return body + "\n" + "\n".join(additions) + ")", names


_LABEL_CHAR_WIDTH = 0.8
_LABEL_ABOVE = 1.10
_LABEL_BELOW = 0.71


def _body_box(
    entry: ImportedSymbol, inst: _PlacedInst, node: Node
) -> tuple[float, float, float, float]:
    # The collision boxes must live in the same frame as the exported symbols
    # (KiCad Y-down, node translation applied). ``inst.moved`` is the router's
    # frame and differs from the export by the page offset and a Y flip, so a
    # label placed "clear" there could still sit on a body in the .kicad_sch.
    # Re-derive the placement exactly as the exporter does.
    desired = {
        canonical: _pin_point(entry, pin, inst, node)
        for canonical, pin in entry.symbol.pins.items()
    }
    px, py, angle, mirror = _orientation(entry, desired)
    body = entry.symbol.body
    corners = [
        (
            px + transform_point(lx, -ly, angle, mirror)[0],
            py + transform_point(lx, -ly, angle, mirror)[1],
        )
        for lx, ly in (
            (body[0], body[1]),
            (body[0], body[3]),
            (body[2], body[1]),
            (body[2], body[3]),
        )
    ]
    return (
        min(point[0] for point in corners) * GRID_MM,
        min(point[1] for point in corners) * GRID_MM,
        max(point[0] for point in corners) * GRID_MM,
        max(point[1] for point in corners) * GRID_MM,
    )


def _placed_body_boxes(
    table: SymbolTable, layout: Layout
) -> list[tuple[float, float, float, float]]:
    boxes: list[tuple[float, float, float, float]] = []
    for entry in table.symbols.values():
        inst = cast(_PlacedInst, layout.insts[entry.component_id])
        node = layout.node_of[entry.component_id]
        boxes.append(_body_box(entry, inst, node))
    return boxes


def _placed_pin_points(table: SymbolTable, layout: Layout) -> list[tuple[float, float]]:
    """Connection points so a label stub never passes through a pin."""
    points: list[tuple[float, float]] = []
    for entry in table.symbols.values():
        inst = cast(_PlacedInst, layout.insts[entry.component_id])
        node = layout.node_of[entry.component_id]
        for pin in entry.symbol.pins.values():
            x, y = _pin_point(entry, pin, inst, node)
            points.append((x * GRID_MM, y * GRID_MM))
    return points


def _point_on_segment(
    point: tuple[float, float],
    segment: tuple[tuple[float, float], tuple[float, float]],
) -> bool:
    (px, py), ((ax, ay), (bx, by)) = point, segment
    if abs(ax - bx) <= 1e-6:
        return abs(px - ax) <= 1e-6 and min(ay, by) - 1e-6 <= py <= max(ay, by) + 1e-6
    if abs(ay - by) <= 1e-6:
        return abs(py - ay) <= 1e-6 and min(ax, bx) - 1e-6 <= px <= max(ax, bx) + 1e-6
    return False


def _text_boxes(drawing: Drawing) -> list[tuple[float, float, float, float]]:
    from diagen.geom import Text, text_box

    boxes: list[tuple[float, float, float, float]] = []
    for prim in drawing.prims:
        if not isinstance(prim, Text):
            continue
        box = text_box(prim)
        boxes.append(
            (
                box[0] * GRID_MM,
                box[1] * GRID_MM,
                box[2] * GRID_MM,
                box[3] * GRID_MM,
            )
        )
    return boxes


def _boxes_overlap(
    left: tuple[float, float, float, float],
    right: tuple[float, float, float, float],
) -> bool:
    return left[0] < right[2] and right[0] < left[2] and left[1] < right[3] and right[1] < left[3]


def _segment_enters_box(
    start: tuple[float, float],
    end: tuple[float, float],
    box: tuple[float, float, float, float],
) -> bool:
    x_min, y_min, x_max, y_max = box
    epsilon = 0.001
    x_min += epsilon
    y_min += epsilon
    x_max -= epsilon
    y_max -= epsilon
    (sx, sy), (ex, ey) = start, end
    if sy == ey:
        return y_min < sy < y_max and max(min(sx, ex), x_min) < min(max(sx, ex), x_max)
    if sx == ex:
        return x_min < sx < x_max and max(min(sy, ey), y_min) < min(max(sy, ey), y_max)
    return False


def _label_box(
    net: str, point: tuple[float, float], justify: str
) -> tuple[float, float, float, float]:
    width = max(GRID_MM, len(net) * GRID_MM * _LABEL_CHAR_WIDTH)
    x, y = point
    low, high = y - _LABEL_ABOVE, y + _LABEL_BELOW
    if justify == "right":
        return (x - width, low, x, high)
    return (x, low, x + width, high)


def _label_conflicts(
    box: tuple[float, float, float, float],
    anchor: tuple[float, float],
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    obstacles: list[tuple[float, float, float, float]],
    page: tuple[float, float],
    own: tuple[tuple[tuple[float, float], tuple[float, float]], ...] = (),
) -> bool:
    if box[0] < 0 or box[1] < 0 or box[2] > page[0] or box[3] > page[1]:
        return True
    if any(_boxes_overlap(box, obstacle) for obstacle in obstacles):
        return True
    for segment in segments:
        start, end = segment
        if start == anchor or end == anchor:
            continue
        if segment not in own and _point_on_segment(anchor, segment):
            return True
        if _segment_enters_box(start, end, box):
            return True
    return False


def _label_anchors(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
) -> list[tuple[tuple[float, float], int]]:
    anchors: list[tuple[tuple[float, float], int]] = []
    for index, (start, end) in enumerate(segments):
        anchors.append((start, index))
        anchors.append((end, index))
        if start[0] == end[0]:
            low, high = sorted((start[1], end[1]))
            steps = round((high - low) / GRID_MM)
            anchors.extend(
                ((start[0], round(low + step * GRID_MM, 3)), index) for step in range(1, steps)
            )
        elif start[1] == end[1]:
            low, high = sorted((start[0], end[0]))
            steps = round((high - low) / GRID_MM)
            anchors.extend(
                ((round(low + step * GRID_MM, 3), start[1]), index) for step in range(1, steps)
            )
    return anchors


def _segment_crosses(
    first: tuple[tuple[float, float], tuple[float, float]],
    second: tuple[tuple[float, float], tuple[float, float]],
) -> bool:
    (ax, ay), (bx, by) = first
    (cx, cy), (dx, dy) = second
    if ay == by and cy == dy:
        return ay == cy and max(min(ax, bx), min(cx, dx)) < min(max(ax, bx), max(cx, dx))
    if ax == bx and cx == dx:
        return ax == cx and max(min(ay, by), min(cy, dy)) < min(max(ay, by), max(cy, dy))
    if ay == by and cx == dx:
        return min(ax, bx) < cx < max(ax, bx) and min(cy, dy) < ay < max(cy, dy)
    if ax == bx and cy == dy:
        return min(ay, by) < cy < max(ay, by) and min(cx, dx) < ax < max(cx, dx)
    return False


def _stub_conflicts(
    stub: tuple[tuple[float, float], tuple[float, float]],
    obstacles: list[tuple[float, float, float, float]],
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    page: tuple[float, float],
    pin_points: list[tuple[float, float]],
) -> bool:
    (sx, sy), (ex, ey) = stub
    if min(sx, ex) < 0 or min(sy, ey) < 0 or max(sx, ex) > page[0] or max(sy, ey) > page[1]:
        return True
    if any(_segment_enters_box(stub[0], stub[1], obstacle) for obstacle in obstacles):
        return True
    if any(point != stub[0] and _point_on_segment(point, stub) for point in pin_points):
        return True
    for other in segments:
        if other == stub:
            continue
        if _segment_crosses(stub, other):
            return True
        if _point_on_segment(stub[1], other):
            return True
        if any(
            point != stub[0] and _point_on_segment(point, stub) for point in (other[0], other[1])
        ):
            return True
    return False


def _direct_labels(
    net: str,
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    all_segments: list[tuple[tuple[float, float], tuple[float, float]]],
    obstacles: list[tuple[float, float, float, float]],
    page: tuple[float, float],
    placed_boxes: list[tuple[float, float, float, float]],
) -> list[tuple[tuple[float, float], str]]:
    chosen: list[tuple[tuple[float, float], str]] = []
    for anchor, segment_index in _label_anchors(segments):
        if len(chosen) == 2:
            break
        if any(point == anchor for point, _ in chosen):
            continue
        start, end = segments[segment_index]
        if anchor not in (start, end):
            justify_order = ("left", "right")
        else:
            away = "right" if anchor == end else "left"
            justify_order = (away, "left" if away == "right" else "right")
        for justify in justify_order:
            box = _label_box(net, anchor, justify)
            if _label_conflicts(
                box, anchor, all_segments, obstacles + placed_boxes, page, tuple(segments)
            ):
                continue
            chosen.append((anchor, justify))
            placed_boxes.append(box)
            break
    return chosen


def _stub_labels(
    net: str,
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    all_segments: list[tuple[tuple[float, float], tuple[float, float]]],
    obstacles: list[tuple[float, float, float, float]],
    page: tuple[float, float],
    placed_boxes: list[tuple[float, float, float, float]],
    chosen: list[tuple[tuple[float, float], str]],
    pin_points: list[tuple[float, float]],
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    stubs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for base, segment_index in _label_anchors(segments):
        if len(chosen) == 2:
            break
        if any(point == base for point, _ in chosen):
            continue
        start, end = segments[segment_index]
        directions = ((1, 0), (-1, 0)) if start[0] == end[0] else ((0, 1), (0, -1))
        for length in (2.54, 3.81, 5.08):
            placed = _stub_attempt(
                net,
                base,
                directions,
                length,
                all_segments,
                obstacles,
                page,
                placed_boxes,
                chosen,
                pin_points,
                segments,
            )
            if placed is not None:
                stubs.append(placed)
                all_segments.append(placed)
            if len(chosen) == 2:
                break
        if len(chosen) == 2:
            break
    return stubs


def _stub_attempt(
    net: str,
    base: tuple[float, float],
    directions: tuple[tuple[int, int], ...],
    length: float,
    all_segments: list[tuple[tuple[float, float], tuple[float, float]]],
    obstacles: list[tuple[float, float, float, float]],
    page: tuple[float, float],
    placed_boxes: list[tuple[float, float, float, float]],
    chosen: list[tuple[tuple[float, float], str]],
    pin_points: list[tuple[float, float]],
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
) -> tuple[tuple[float, float], tuple[float, float]] | None:
    for dx, dy in directions:
        stub_end = (round(base[0] + dx * length, 3), round(base[1] + dy * length, 3))
        stub = (base, stub_end)
        if _stub_conflicts(stub, obstacles + placed_boxes, all_segments, page, pin_points):
            continue
        if dx > 0:
            justifies: tuple[str, ...] = ("left",)
        elif dx < 0:
            justifies = ("right",)
        else:
            justifies = ("left", "right")
        for justify in justifies:
            box = _label_box(net, stub_end, justify)
            if _label_conflicts(
                box,
                stub_end,
                [stub, *all_segments],
                obstacles + placed_boxes,
                page,
                (stub, *segments),
            ):
                continue
            chosen.append((stub_end, justify))
            placed_boxes.append(box)
            return stub
    return None


def _place_net_labels(
    net: str,
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    all_segments: list[tuple[tuple[float, float], tuple[float, float]]],
    obstacles: list[tuple[float, float, float, float]],
    page: tuple[float, float],
    placed_boxes: list[tuple[float, float, float, float]],
    pin_points: list[tuple[float, float]],
) -> tuple[
    list[tuple[tuple[float, float], str]],
    list[tuple[tuple[float, float], tuple[float, float]]],
]:
    chosen = _direct_labels(net, segments, all_segments, obstacles, page, placed_boxes)
    stubs = _stub_labels(
        net, segments, all_segments, obstacles, page, placed_boxes, chosen, pin_points
    )
    if not chosen:
        raise DiagenExportError(f"net '{net}': cannot place a collision-free label")
    return chosen, stubs


def _label_texts(
    circuit: Circuit, drawing: Drawing, table: SymbolTable, layout: Layout
) -> tuple[
    list[str],
    list[tuple[tuple[float, float], tuple[float, float]]],
    dict[str, list[tuple[int, int]]],
]:
    """Place two collision-free labels per fully wired signal net.

    A label sits on a wire endpoint (or on a free stub) and extends away from
    the run, so it names the net without crossing a wire, a symbol body or
    another label.
    """
    segments_mm: dict[str, list[tuple[tuple[float, float], tuple[float, float]]]] = {}
    all_segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for net, segments in drawing.wires.items():
        converted = [
            (
                (segment[0][0] * GRID_MM, segment[0][1] * GRID_MM),
                (segment[1][0] * GRID_MM, segment[1][1] * GRID_MM),
            )
            for segment in segments
            if len(segment) == 2
        ]
        segments_mm[net] = converted
        all_segments.extend(converted)

    obstacles = _placed_body_boxes(table, layout) + _text_boxes(drawing)
    pin_points = _placed_pin_points(table, layout)
    page = (420.0, 297.0)
    lines: list[str] = []
    stub_segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    stub_splits: dict[str, list[tuple[int, int]]] = {}
    placed_boxes: list[tuple[float, float, float, float]] = []
    for net in sorted(drawing.wires):
        if _rail_kind(circuit, net) is not None:
            continue
        chosen, stubs = _place_net_labels(
            net, segments_mm[net], all_segments, obstacles, page, placed_boxes, pin_points
        )
        stub_segments.extend(stubs)
        stub_splits[net] = [
            (round(start[0] / GRID_MM), round(start[1] / GRID_MM)) for start, _ in stubs
        ]
        for (x, y), justify in chosen:
            identity = f"label:{net}:{round(x, 3)},{round(y, 3)}:{justify}"
            lines.append(
                "\n".join(
                    [
                        f"  (label {quote(net)}",
                        f"    (at {_mm(x / GRID_MM)} {_mm(y / GRID_MM)} 0)",
                        f"    (effects (font (size 1.27 1.27)) (justify {justify}))",
                        f"    (uuid {_uuid(identity)}))",
                    ]
                )
            )
    return lines, stub_segments, stub_splits


def _no_connect_texts(circuit: Circuit, layout: Layout, table: SymbolTable) -> list[str]:
    lines: list[str] = []
    for component_id, canonical in sorted(circuit.no_connects):
        entry = table.symbols.get(component_id)
        if entry is None or canonical not in entry.symbol.pins:
            continue
        pin = entry.symbol.pins[canonical]
        x, y = _pin_point(entry, pin, layout.insts[component_id], layout.node_of[component_id])
        lines.append(
            "\n".join(
                [
                    "  (no_connect",
                    f"    (at {_mm(x)} {_mm(y)})",
                    f"    (uuid {_uuid('no_connect', component_id, canonical)}))",
                ]
            )
        )
    return lines


def _check_wiring(circuit: Circuit, drawing: Drawing, layout: Layout, table: SymbolTable) -> None:
    for component in circuit.components:
        entry = table.symbols[component.id]
        for canonical, net in component.pins.items():
            if _rail_kind(circuit, net) is not None:
                continue
            pin = entry.symbol.pins[canonical]
            point = _pin_point(entry, pin, layout.insts[component.id], layout.node_of[component.id])
            grid = point
            wires = drawing.wires.get(net, [])
            if not any(
                on_segment(
                    grid,
                    (segment[0][0], segment[0][1]),
                    (segment[1][0], segment[1][1]),
                )
                for segment in wires
                if len(segment) == 2
            ):
                raise DiagenExportError(
                    f"{component.id}.{canonical} ({net}) is not on a routed wire"
                )


def _flag_anchor(
    row: float,
    occupied: set[tuple[int, int]],
    used: set[tuple[int, int]],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    bodies: dict[str, tuple[float, float, float, float]],
    page: tuple[float, float],
) -> tuple[float, float]:
    """A free grid point for a power symbol plus its PWR_FLAG.

    The pair must share a coordinate so the flag drives the rail, but it must
    not share a component pin: three coincident pins would demand a junction
    dot at a point with no branching wire. Arguments and the result are in
    diagen grid units; the page and body boxes are in millimetres.
    """
    y = int(row)
    while y * GRID_MM < page[1] - 4 * GRID_MM:
        x = 10
        while x * GRID_MM < page[0] - 10 * GRID_MM:
            key = (x, y)
            mm = (x * GRID_MM, y * GRID_MM)
            clear = key not in occupied and key not in used
            if (
                clear
                and not any(on_segment(mm, start, end) for start, end in wires)
                and not any(
                    box[0] <= mm[0] <= box[2] and box[1] <= mm[1] <= box[3]
                    for box in bodies.values()
                )
            ):
                return (float(x), float(y))
            x += 10
        y += 10
    raise DiagenExportError("no free grid point for power flag anchors on A3")


def _flag_power_texts(
    rail_first: dict[str, tuple[float, float]],
    flag: str,
    project: str,
    path: str,
    occupied: set[tuple[int, int]],
    bodies: dict[str, tuple[float, float, float, float]],
    wires: list[tuple[tuple[float, float], tuple[float, float]]],
    start_index: int,
) -> tuple[list[str], int]:
    content_bottom = max(
        [*(box[3] for box in bodies.values()), *(max(s[1], e[1]) for s, e in wires), 0.0]
    )
    row = int(content_bottom / GRID_MM) + 10
    used: set[tuple[int, int]] = set()
    texts: list[str] = []
    index = start_index
    for flag_index, net in enumerate(sorted(rail_first), 1):
        anchor = _flag_anchor(row, occupied, used, wires, bodies, page=(420.0, 297.0))
        used.add((round(anchor[0]), round(anchor[1])))
        index += 1
        texts.append(
            _power_text(net, f"power:{net}", anchor, f"#PWR{index:03d}", project, path, "power")
        )
        texts.append(
            _power_text("PWR_FLAG", flag, anchor, f"#FLG{flag_index}", project, path, "flag")
        )
    return texts, index


def export_kicad(
    circuit: Circuit,
    table: SymbolTable,
    drawing: Drawing,
    layout: Layout,
    netlist: Netlist,
    project: str,
    source_schematic: str,
    title: str,
) -> KiCadExport:
    """Export the resolved drawing; fail closed if a signal pin is unwired."""
    _check_wiring(circuit, drawing, layout, table)
    root_uuid = _uuid(project, "root")
    path = f"/{root_uuid}"
    lib_symbols = _lib_symbols_block(source_schematic)
    names = _lib_symbol_names(lib_symbols)
    rail_kinds = {
        net: kind
        for component in circuit.components
        for net in component.pins.values()
        if (kind := _rail_kind(circuit, net)) is not None
    }
    lib_symbols, names = _augment_lib_symbols(lib_symbols, names, rail_kinds)
    flag = (
        "local:PWR_FLAG"
        if "local:PWR_FLAG" in names
        else next(
            (
                name
                for name in sorted(names)
                if name.endswith("PWR_FLAG") and not name.startswith("power:")
            ),
            None,
        )
        or next((name for name in sorted(names) if name.endswith("PWR_FLAG")), None)
    )
    if flag is None:
        raise DiagenExportError("PWR_FLAG symbol is unavailable")

    labels, stub_segments, stub_splits = _label_texts(circuit, drawing, table, layout)
    wire_segments = [
        (
            (segment[0][0] * GRID_MM, segment[0][1] * GRID_MM),
            (segment[1][0] * GRID_MM, segment[1][1] * GRID_MM),
        )
        for segments in drawing.wires.values()
        for segment in segments
        if len(segment) == 2
    ]
    wire_segments.extend(stub_segments)
    body_boxes = {
        entry.component_id: _body_box(
            entry,
            cast(_PlacedInst, layout.insts[entry.component_id]),
            layout.node_of[entry.component_id],
        )
        for entry in table.symbols.values()
    }

    symbols: list[str] = []
    for component in circuit.components:
        entry = table.symbols[component.id]
        other_bodies = [box for key, box in body_boxes.items() if key != component.id]
        symbols.append(
            _symbol_text(
                entry,
                layout.insts[component.id],
                layout.node_of[component.id],
                project,
                path,
                wire_segments,
                other_bodies,
            )
        )

    rail_first: dict[str, tuple[float, float]] = {}
    power: list[str] = []
    power_index = 0
    for component in circuit.components:
        entry = table.symbols[component.id]
        for canonical, net in component.pins.items():
            if _rail_kind(circuit, net) is None:
                continue
            lib_id = f"power:{net}"
            if lib_id not in names:
                raise DiagenExportError(f"source schematic has no {lib_id} power symbol")
            pin = entry.symbol.pins[canonical]
            point = _pin_point(entry, pin, layout.insts[component.id], layout.node_of[component.id])
            rail_first.setdefault(net, point)
            power_index += 1
            power.append(
                _power_text(
                    net,
                    lib_id,
                    point,
                    f"#PWR{power_index:03d}",
                    project,
                    path,
                    "power",
                )
            )
    occupied = {
        (round(point[0]), round(point[1]))
        for entry in table.symbols.values()
        for point in (
            _pin_point(
                entry,
                pin,
                layout.insts[entry.component_id],
                layout.node_of[entry.component_id],
            )
            for pin in entry.symbol.pins.values()
        )
    }
    flag_texts, power_index = _flag_power_texts(
        rail_first,
        flag,
        project,
        path,
        occupied,
        body_boxes,
        wire_segments,
        power_index,
    )
    power.extend(flag_texts)

    no_connects = _no_connect_texts(circuit, layout, table)
    wires = _wire_texts(drawing, stub_splits) + _stub_wire_texts(stub_segments)

    header = [
        "(kicad_sch",
        "  (version 20250114)",
        '  (generator "diagen")',
        '  (generator_version "0.1.0")',
        f"  (uuid {root_uuid})",
        '  (paper "A3")',
        "  (title_block",
        f"    (title {quote(title)})",
        '    (company "")',
        '    (comment 1 "Generated from a diagen drawing")',
        '    (comment 2 "")',
        '    (comment 3 "")',
        '    (comment 4 ""))',
        "  " + lib_symbols.replace("\n", "\n  "),
    ]
    content = no_connects + wires + labels + power + symbols

    def assemble(junctions: list[str]) -> str:
        return "\n".join(header + junctions + content + [")"]) + "\n"

    required = junction_points(assemble([]))
    junctions = _junction_texts_at(required)
    return KiCadExport(
        text=assemble(junctions),
        symbols=len(symbols) + len(power),
        wires=len(wires),
        junctions=len(junctions),
        no_connects=len(no_connects),
    )


class _Report(Protocol):
    ok: bool
    warnings: list[str]
    unrouted: list[str]

    def text(self) -> str: ...


def resolve_drawing(circuit: Circuit) -> tuple[Drawing, _Report, Layout]:
    """Place and route once with the deterministic layout that fits and routes.

    Both candidates are one constructive placement and one route with no trial
    search (ADR 0008); a candidate that cannot fit the A3 frame fails before
    routing. When more than one candidate routes, the one with the lower
    readability score (fewer warnings, wires, crossings and bends, smaller
    area) wins, with the class name as a deterministic tie-break.
    """
    failures: list[_Report] = []
    candidates: list[tuple[int, float, str, Drawing, _Report, Layout]] = []
    for layout_cls in (AlignedDeterministicLayout, DeterministicLayout):
        try:
            drawing, report, layout = cast(
                tuple[Drawing, _Report, Layout],
                build_once(circuit, {"_rounds": 6, "_cleanup": True}, layout_cls),
            )
        except SchematicLayoutError:
            continue
        if report.ok:
            candidates.append(
                (
                    len(report.warnings),
                    cast(float, score(report)),
                    layout_cls.__name__,
                    drawing,
                    report,
                    layout,
                )
            )
        else:
            failures.append(report)
    if candidates:
        _, _, _, drawing, report, layout = min(candidates, key=lambda item: item[:3])
        return drawing, report, layout
    if failures:
        report = min(failures, key=lambda item: len(item.unrouted))
        raise DiagenAdapterError("diagen report is not OK: " + report.text())
    raise DiagenAdapterError("diagen: no deterministic placement fits the A3 frame")


__all__ = ["DiagenExportError", "KiCadExport", "export_kicad", "resolve_drawing"]
