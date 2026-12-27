from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from xml.sax.saxutils import escape

from diagen import geom as dgeom

from harness.render.schematic import (
    _COLOUR_HEAD,
    _COLOUR_PIN,
    _COLOUR_WIRE,
    _DOT_RADIUS_MM,
    _HEADING_FONT_MM,
    _HEADING_WIDTH,
    _NET_FONT_MM,
    _PIN_FONT_MM,
    _PIN_NAME_FONT_MM,
    _POWER_FONT_MM,
    _REGION_HEADING_CLEAR_MM,
    _REGION_HEADING_INSET_MM,
    _REGION_PAD_BOTTOM_MM,
    _REGION_PAD_TOP_MM,
    _REGION_PAD_X_MM,
    _STROKE_MM,
    _TEXT_ASCENT,
    _TEXT_DESCENT,
    _TEXT_MARGIN_MM,
    BODY_FONT_MM,
    FRAME_INNER_MM,
    GRID_MM,
    PAGE_HEIGHT_MM,
    PAGE_WIDTH_MM,
    TITLE_FONT_MM,
    TextBox,
    Wire,
    _dedupe,
    _description,
    _drop_zero_length,
    _frame_content_bounds,
    _inside,
    _mm,
    _notes_lines,
    _overlaps,
    _overlaps_any,
    _pin_number_visible,
    _place_clear_text,
    _region_frame_element,
    _sheet_frame,
    _SheetScale,
    _sidecar_components,
    _sidecar_sets,
    _text_box_mm,
    _text_element,
    _text_width_mm,
    _value_replacements,
    _wire_hits_box,
    validate_readable_svg,
)


@dataclass(frozen=True)
class SemanticPin:
    """One placed pin: reference, netlist number and resolved grid point."""

    ref: str
    pin: str
    number: str
    kind: str
    point: tuple[float, float]
    name: str = ""
    part: str = ""


@dataclass(frozen=True)
class SemanticPort:
    """A net boundary marker (a rail symbol in the resolved drawing)."""

    net: str
    kind: str
    point: tuple[float, float]


def _wire_keys(drawing: dgeom.Drawing) -> set[frozenset[tuple[int, int]]]:
    keys: set[frozenset[tuple[int, int]]] = set()
    for segments in drawing.wires.values():
        for segment in segments:
            if len(segment) != 2:
                continue
            keys.add(
                frozenset(
                    {
                        (round(segment[0][0]), round(segment[0][1])),
                        (round(segment[1][0]), round(segment[1][1])),
                    }
                )
            )
    return keys


def _junction_keys(drawing: dgeom.Drawing) -> set[tuple[int, int]]:
    return {(round(x), round(y)) for x, y in drawing.junctions}


def _graphic_element(
    prim: object,
    scale: _SheetScale,
    wire_keys: set[frozenset[tuple[int, int]]],
    junction_keys: set[tuple[int, int]],
) -> str | None:
    if isinstance(prim, dgeom.Line):
        if len(prim.pts) == 2:
            key = frozenset(
                {
                    (round(prim.pts[0][0]), round(prim.pts[0][1])),
                    (round(prim.pts[1][0]), round(prim.pts[1][1])),
                }
            )
            if key in wire_keys:
                return None
        points = " ".join(f"{_mm(scale(point)[0])},{_mm(scale(point)[1])}" for point in prim.pts)
        return (
            f'<polyline class="sym" points="{points}" fill="none" '
            f'stroke="#000000" stroke-width="{_STROKE_MM:g}"/>'
        )
    if isinstance(prim, dgeom.Poly):
        points = " ".join(f"{_mm(scale(point)[0])},{_mm(scale(point)[1])}" for point in prim.pts)
        fill = "#000000" if prim.fill == "black" else "#FFFFFF" if prim.fill == "white" else "none"
        return (
            f'<polygon class="sym" points="{points}" fill="{fill}" '
            f'stroke="#000000" stroke-width="{_STROKE_MM:g}"/>'
        )
    if isinstance(prim, dgeom.Circle):
        if (round(prim.c[0]), round(prim.c[1])) in junction_keys and prim.r < 0.2:
            return None
        cx, cy = scale(prim.c)
        fill = "#000000" if prim.fill == "black" else "#FFFFFF" if prim.fill == "white" else "none"
        return (
            f'<circle class="sym" cx="{_mm(cx)}" cy="{_mm(cy)}" '
            f'r="{_mm(prim.r * GRID_MM)}" fill="{fill}" '
            f'stroke="#000000" stroke-width="{_STROKE_MM:g}"/>'
        )
    if isinstance(prim, dgeom.Path):
        start = scale(prim.start)
        path = f"M{_mm(start[0])} {_mm(start[1])}"
        for handle_a, handle_b, end in prim.segs:
            a, b, e = scale(handle_a), scale(handle_b), scale(end)
            path += f" C{_mm(a[0])} {_mm(a[1])} {_mm(b[0])} {_mm(b[1])} {_mm(e[0])} {_mm(e[1])}"
        if prim.closed:
            path += " Z"
        fill = "#000000" if prim.fill == "black" else "#FFFFFF" if prim.fill == "white" else "none"
        return f'<path class="sym" d="{path}" fill="{fill}" stroke="#000000" stroke-width="{_STROKE_MM:g}"/>'
    return None


def _diagen_text_size(prim: dgeom.Text, rails: frozenset[str]) -> float:
    if prim.s in rails:
        return _POWER_FONT_MM
    return TITLE_FONT_MM if prim.size >= 2 else BODY_FONT_MM


def _diagen_text_element(
    prim: dgeom.Text,
    scale: _SheetScale,
    references: frozenset[str],
    values: frozenset[str],
    rails: frozenset[str],
    pos: tuple[float, float] | None = None,
    content: str | None = None,
) -> str:
    x, y = scale(prim.pos) if pos is None else pos
    content = escape(prim.s if content is None else content)
    anchor = "start" if "w" in prim.anchor else "end" if "e" in prim.anchor else "middle"
    size = _diagen_text_size(prim, rails)
    if prim.s in references:
        kind = "reference"
    elif prim.s in values:
        kind = "value"
    elif prim.s in rails:
        kind = "power"
    else:
        kind = "text"
    weight = ' font-weight="bold"' if kind == "reference" else ""
    return (
        f'<text class="{kind}" x="{_mm(x)}" y="{_mm(y)}" '
        f'font-size="{size:g}" text-anchor="{anchor}"{weight} '
        f'fill="#000000" stroke="none">{content}</text>'
    )


def _drawing_bbox(
    drawing: dgeom.Drawing,
    pins: Iterable[SemanticPin],
    bodies: Iterable[tuple[str, tuple[float, float, float, float]]],
    ports: Iterable[SemanticPort],
) -> tuple[float, float, float, float]:
    boxes: list[tuple[float, float, float, float]] = [
        dgeom.prim_box(prim) for prim in drawing.prims
    ]
    boxes += [(pin.point[0], pin.point[1], pin.point[0], pin.point[1]) for pin in pins]
    boxes += [body for _, body in bodies]
    boxes += [(port.point[0], port.point[1], port.point[0], port.point[1]) for port in ports]
    return dgeom.union(boxes) or drawing.bbox


def _wire_lines(drawing: dgeom.Drawing, scale: _SheetScale) -> list[str]:
    lines: list[str] = []
    for net in sorted(drawing.wires):
        for segment in drawing.wires[net]:
            if len(segment) != 2:
                continue
            start, end = scale(segment[0]), scale(segment[1])
            lines.append(
                f'<line class="wire" data-net="{escape(net)}" '
                f'x1="{_mm(start[0])}" y1="{_mm(start[1])}" '
                f'x2="{_mm(end[0])}" y2="{_mm(end[1])}" '
                f'stroke="{_COLOUR_WIRE}" stroke-width="{_STROKE_MM:g}"/>'
            )
    return lines


def _primitive_lines(
    drawing: dgeom.Drawing,
    scale: _SheetScale,
    references: frozenset[str],
    values: frozenset[str],
    rails: frozenset[str],
    wire_keys: set[frozenset[tuple[int, int]]],
    junction_keys: set[tuple[int, int]],
    wires: list[Wire],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
    replacements: Mapping[str, str] | None = None,
) -> tuple[list[str], set[str], dict[str, tuple[tuple[float, float], str]]]:
    lines: list[str] = []
    drawn_values: set[str] = set()
    reference_spots: dict[str, tuple[tuple[float, float], str]] = {}
    replacement_table = replacements or {}
    for prim in drawing.prims:
        if isinstance(prim, dgeom.Text):
            if prim.s in values:
                drawn_values.add(prim.s)
            if prim.s in references:
                reference_spots.setdefault(prim.s, (prim.pos, prim.anchor))
            x, y = scale(prim.pos)
            text_anchor = (
                "start" if "w" in prim.anchor else "end" if "e" in prim.anchor else "middle"
            )
            text_size = _diagen_text_size(prim, rails)
            bold = prim.s in references
            shown = replacement_table.get(prim.s, prim.s)
            x, y = _place_clear_text(
                x,
                y,
                text_size,
                text_anchor,
                shown,
                wires,
                [*static_boxes, *placed],
                bold=bold,
                bounds=bounds,
            )
            placed.append(_text_box_mm(x, y, text_size, text_anchor, shown, bold=bold))
            lines.append(
                _diagen_text_element(prim, scale, references, values, rails, (x, y), shown)
            )
            continue
        graphic = _graphic_element(prim, scale, wire_keys, junction_keys)
        if graphic is not None:
            lines.append(graphic)
    return lines, drawn_values, reference_spots


def _value_lines(
    sidecar: Mapping[str, object],
    scale: _SheetScale,
    reference_spots: Mapping[str, tuple[tuple[float, float], str]],
    drawn_values: set[str],
    wires: list[Wire],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
    value_map: Mapping[str, str] | None = None,
) -> list[str]:
    lines: list[str] = []
    for ref, value in _sidecar_components(sidecar):
        if value in drawn_values or ref not in reference_spots:
            continue
        spot, anchor = reference_spots[ref]
        x, y = scale(spot)
        text_anchor = "start" if "w" in anchor else "end" if "e" in anchor else "middle"
        displayed = (value_map or {}).get(ref, value)
        text_y = y + BODY_FONT_MM * 1.45
        x, text_y = _place_clear_text(
            x,
            text_y,
            BODY_FONT_MM,
            text_anchor,
            displayed,
            wires,
            [*static_boxes, *placed],
            bounds=bounds,
        )
        placed.append(_text_box_mm(x, text_y, BODY_FONT_MM, text_anchor, displayed))
        lines.append(_text_element("value", x, text_y, BODY_FONT_MM, text_anchor, displayed))
    return lines


def _junction_lines(drawing: dgeom.Drawing, scale: _SheetScale) -> list[str]:
    lines: list[str] = []
    for junction in drawing.junctions:
        cx, cy = scale(junction)
        lines.append(
            f'<circle class="dot" cx="{_mm(cx)}" cy="{_mm(cy)}" '
            f'r="{_DOT_RADIUS_MM:g}" fill="{_COLOUR_WIRE}" stroke="none"/>'
        )
    return lines


def _body_ref(key: str) -> str:
    """Reference shown on a body rect: strip the multi-unit ``.N`` suffix."""
    return re.sub(r"\.\d+$", "", key)


def _body_lines(
    bodies: Iterable[tuple[str, tuple[float, float, float, float]]], scale: _SheetScale
) -> list[str]:
    lines: list[str] = []
    for ref, body in bodies:
        x0, y0 = scale((body[0], body[1]))
        x1, y1 = scale((body[2], body[3]))
        lines.append(
            f'<rect class="body" data-ref="{escape(_body_ref(ref))}" x="{_mm(x0)}" '
            f'y="{_mm(y0)}" width="{_mm(x1 - x0)}" '
            f'height="{_mm(y1 - y0)}" fill="none" stroke="none"/>'
        )
    return lines


_PIN_VCENTRE = 0.32
_PIN_NAME_INSET_MM = 0.9


def _drawable_pin_name(pin: SemanticPin, counts: dict[str, int]) -> bool:
    name = pin.name.strip()
    if not name or name == "~" or name == pin.number or name.lower().startswith("pin_"):
        return False
    if pin.kind == "connector":
        return counts.get(pin.ref, 0) >= 3
    return pin.kind in {"ic", "transistor", "thyristor"}


def _pin_name_candidates(
    pin: SemanticPin,
    cx: float,
    cy: float,
    body: TextBox | None,
    *,
    outside_first: bool = False,
) -> Iterable[tuple[float, float, str]]:
    """Pin name sits inside the body, or outside a body too narrow to hold it.

    A transistor or thyristor glyph has no rectangular body box around which the
    name can sit; its names belong beside the leads outside the glyph (reference
    style), never over the internal drawing (schematic_generation.md §3, §10).
    """
    size = _PIN_NAME_FONT_MM
    baseline = _PIN_VCENTRE * size
    if body is None:
        yield cx, cy + baseline, "middle"
        return
    width = _text_width_mm(pin.name, size)
    body_w = body[2] - body[0]
    inside: list[tuple[float, float, str]] = []
    # Shrink the inset on a small body so two opposing names on one row keep a
    # visible gap instead of overlapping at the centre.
    max_inset = (body_w - 2 * width) / 2.0 - _TEXT_MARGIN_MM
    if max_inset >= 0.3:
        inset = min(_PIN_NAME_INSET_MM, max_inset)
        if cx < body[0] - 1e-6:
            inside.append((body[0] + inset, cy + baseline, "start"))
        elif cx > body[2] + 1e-6:
            inside.append((body[2] - inset, cy + baseline, "end"))
        else:
            top = cy <= (body[1] + body[3]) / 2
            if top:
                inside.append((cx, body[1] + inset + _TEXT_ASCENT * size, "middle"))
            else:
                inside.append((cx, body[3] - inset - _TEXT_DESCENT * size, "middle"))
    outside = 0.5
    beside_lead = cy - 0.4 * size
    outside_candidates: list[tuple[float, float, str]] = []
    if cx < body[0] - 1e-6:
        outside_candidates.append((body[0] - outside, beside_lead, "end"))
        outside_candidates.append((body[0] - outside, cy + baseline, "end"))
        outside_candidates.append((body[2] + outside, cy + baseline, "start"))
    elif cx > body[2] + 1e-6:
        outside_candidates.append((body[2] + outside, beside_lead, "start"))
        outside_candidates.append((body[2] + outside, cy + baseline, "start"))
        outside_candidates.append((body[0] - outside, cy + baseline, "end"))
    else:
        top = cy <= (body[1] + body[3]) / 2
        side = 0.35 * size
        if top:
            y = body[1] - outside - _TEXT_DESCENT * size
        else:
            y = body[3] + outside + _TEXT_ASCENT * size
        outside_candidates.extend(
            [(cx + side, y, "start"), (cx - side, y, "end"), (cx, y, "middle")]
        )
    ordered = [*outside_candidates, *inside] if outside_first else [*inside, *outside_candidates]
    yield from ordered


def _pin_number_candidates(
    cx: float, cy: float, body: TextBox | None
) -> Iterable[tuple[float, float, str]]:
    """Pin number sits on the lead outside the body, beside the stub."""
    size = _PIN_FONT_MM
    if body is None:
        yield cx, cy - 0.45 * size, "middle"
        return
    if cx < body[0] - 1e-6 or cx > body[2] + 1e-6:
        edge = body[0] if cx < body[0] else body[2]
        yield (cx + edge) / 2, cy - 0.45 * size, "middle"
    elif cy < body[1] - 1e-6 or cy > body[3] + 1e-6:
        edge = body[1] if cy < body[1] else body[3]
        yield cx + 0.4 * size, (cy + edge) / 2 + _PIN_VCENTRE * size, "start"
    else:
        yield cx, cy - 0.45 * size, "middle"


def _nearest_body(
    body_boxes: Mapping[str, list[TextBox]], ref: str, point: tuple[float, float]
) -> TextBox | None:
    candidates = body_boxes.get(ref)
    if not candidates:
        return None
    x, y = point

    def distance(box: TextBox) -> float:
        dx = max(box[0] - x, 0.0, x - box[2])
        dy = max(box[1] - y, 0.0, y - box[3])
        return dx * dx + dy * dy

    return min(candidates, key=distance)


def _pin_name_line(
    pin: SemanticPin,
    cx: float,
    cy: float,
    body: TextBox | None,
    wires: list[Wire],
    placed: list[TextBox],
    bounds: TextBox,
    pin_counts: dict[str, int],
) -> str | None:
    show_name = (pin.kind == "opamp" and pin.name in {"+", "-"}) or (
        pin.kind in {"ic", "connector", "transistor", "thyristor"}
        and _drawable_pin_name(pin, pin_counts)
    )
    if not show_name:
        return None
    outside_first = pin.kind in {"transistor", "thyristor"}
    for sx, sy, anchor in _pin_name_candidates(pin, cx, cy, body, outside_first=outside_first):
        box = _text_box_mm(sx, sy, _PIN_NAME_FONT_MM, anchor, pin.name)
        if not _inside(box, bounds):
            continue
        if _overlaps_any(box, placed, margin=0.1):
            continue
        if any(_wire_hits_box(wire, box) for wire in wires):
            continue
        placed.append(box)
        return _text_element("pin-name", sx, sy, _PIN_NAME_FONT_MM, anchor, pin.name)
    return None


def _pin_number_line(
    pin: SemanticPin,
    cx: float,
    cy: float,
    body: TextBox | None,
    wires: list[Wire],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
) -> str | None:
    if not _pin_number_visible(pin.kind):
        return None
    obstacles = [*static_boxes, *placed]
    for sx, sy, anchor in _pin_number_candidates(cx, cy, body):
        px, py = _place_clear_text(
            sx,
            sy,
            _PIN_FONT_MM,
            anchor,
            pin.number,
            wires,
            obstacles,
            bounds=bounds,
            max_rings=8,
        )
        box = _text_box_mm(px, py, _PIN_FONT_MM, anchor, pin.number)
        if body is not None and _overlaps(box, body):
            continue
        if _overlaps_any(box, placed, margin=0.1):
            continue
        if any(_wire_hits_box(wire, box) for wire in wires):
            continue
        placed.append(box)
        return _text_element(
            "pin-number",
            px,
            py,
            _PIN_FONT_MM,
            anchor,
            pin.number,
            fill=_COLOUR_PIN,
        )
    return None


def _pin_lines(
    pins: Iterable[SemanticPin],
    bodies: Iterable[tuple[str, tuple[float, float, float, float]]],
    scale: _SheetScale,
    wires: list[Wire],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
) -> list[str]:
    body_boxes: dict[str, list[TextBox]] = {}
    for ref, body in bodies:
        x0, y0 = scale((body[0], body[1]))
        x1, y1 = scale((body[2], body[3]))
        body_boxes.setdefault(ref, []).append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
    pin_list = list(pins)
    pin_counts: dict[str, int] = {}
    for pin in pin_list:
        pin_counts[pin.ref] = pin_counts.get(pin.ref, 0) + 1
    lines: list[str] = []
    for pin in pin_list:
        cx, cy = scale(pin.point)
        lines.append(
            f'<circle class="pin" data-ref="{escape(pin.ref)}" '
            f'data-pin="{escape(pin.pin)}" cx="{_mm(cx)}" cy="{_mm(cy)}" '
            'r="0" fill="none" stroke="none"/>'
        )
        body = _nearest_body(body_boxes, pin.part or pin.ref, (cx, cy))
        name = _pin_name_line(pin, cx, cy, body, wires, placed, bounds, pin_counts)
        if name is not None:
            lines.append(name)
        number = _pin_number_line(pin, cx, cy, body, wires, placed, static_boxes, bounds)
        if number is not None:
            lines.append(number)
    return lines


def _port_lines(ports: Iterable[SemanticPort], scale: _SheetScale) -> list[str]:
    lines: list[str] = []
    for port in ports:
        cx, cy = scale(port.point)
        lines.append(
            f'<circle class="port" data-net="{escape(port.net)}" '
            f'data-kind="{escape(port.kind)}" cx="{_mm(cx)}" cy="{_mm(cy)}" '
            'r="0" fill="none" stroke="none"/>'
        )
    return lines


_LABEL_POINT_TOL_MM = 0.05


def _net_label_bases(
    segment: tuple[tuple[float, float], tuple[float, float]],
) -> list[tuple[float, float]]:
    (x1, y1), (x2, y2) = segment
    if abs(y1 - y2) < 1e-6:
        offset = _NET_FONT_MM * 0.5
        return [((x1 + x2) / 2, y1 - offset), (x1, y1 - offset), (x2, y2 - offset)]
    if abs(x1 - x2) < 1e-6:
        offset = _NET_FONT_MM * 0.45
        return [
            ((x1 + x2) / 2 + offset, (y1 + y2) / 2),
            (x1 + offset, y1),
            (x2 + offset, y2),
        ]
    return []


def _connector_label_bases(
    segment: tuple[tuple[float, float], tuple[float, float]],
    connector_points: Iterable[tuple[float, float]],
) -> list[tuple[float, float, str]]:
    """Label positions hugging the wire end at a connector pin (§5-§6)."""
    (x1, y1), (x2, y2) = segment
    bases: list[tuple[float, float, str]] = []
    for cx, cy in connector_points:
        for px, py, qx, qy in ((x1, y1, x2, y2), (x2, y2, x1, y1)):
            if abs(px - cx) > _LABEL_POINT_TOL_MM or abs(py - cy) > _LABEL_POINT_TOL_MM:
                continue
            if abs(py - qy) < 1e-6 and abs(px - qx) > 1e-6:
                going_left = qx < px
                anchor = "end" if going_left else "start"
                above = py - _NET_FONT_MM * 0.355
                below = py + _NET_FONT_MM * 0.9
                for distance in (0.5, 2.54, 5.08, 7.62):
                    x = px - distance if going_left else px + distance
                    bases.append((x, above, anchor))
                    bases.append((x, below, anchor))
                x = px + 0.25 if going_left else px - 0.25
                bases.append((x, above, anchor))
                bases.append((x, below, anchor))
            elif abs(px - qx) < 1e-6 and abs(py - qy) > 1e-6:
                below_pin = qy > py
                for distance in (0.64, 3.18, 5.72, 8.26):
                    y = py + distance if below_pin else py - distance
                    bases.append((px - 0.8, y, "end"))
                    bases.append((px + 0.8, y, "start"))
    return bases


def _horizontal_near_bases(
    x1: float,
    y1: float,
    x2: float,
    cx: float,
    cy: float,
    max_distance_mm: float,
) -> list[tuple[float, float, str]]:
    lo, hi = sorted((x1, x2))
    qx = min(max(cx, lo), hi)
    if math.hypot(qx - cx, y1 - cy) > max_distance_mm:
        return []
    if abs(qx - lo) < 1e-6:
        offsets = (0.0, 2.54, 5.08)
    elif abs(qx - hi) < 1e-6:
        offsets = (0.0, -2.54, -5.08)
    else:
        offsets = (0.0, 2.54, -2.54, 5.08, -5.08)
    above = y1 - _NET_FONT_MM * 0.355
    below = y1 + _NET_FONT_MM * 0.9
    bases: list[tuple[float, float, str]] = []
    for delta in offsets:
        x = min(max(qx + delta, lo), hi)
        for anchor in ("start", "end"):
            bases.append((x, above, anchor))
            bases.append((x, below, anchor))
    return bases


def _vertical_near_bases(
    x1: float,
    y1: float,
    y2: float,
    cx: float,
    cy: float,
    max_distance_mm: float,
) -> list[tuple[float, float, str]]:
    lo, hi = sorted((y1, y2))
    qy = min(max(cy, lo), hi)
    if math.hypot(x1 - cx, qy - cy) > max_distance_mm:
        return []
    if abs(qy - lo) < 1e-6:
        deltas = (0.0, 1.27, 2.54, 3.81, 5.08)
    elif abs(qy - hi) < 1e-6:
        deltas = (0.0, -1.27, -2.54, -3.81, -5.08)
    else:
        deltas = (0.0, 1.27, -1.27, 2.54, -2.54, 3.81, -3.81)
    bases: list[tuple[float, float, str]] = []
    for delta in deltas:
        y = min(max(qy + delta, lo), hi)
        bases.append((x1 - 0.25, y, "end"))
        bases.append((x1 + 0.25, y, "start"))
    return bases


def _connector_near_bases(
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    connector_points: Iterable[tuple[float, float]],
    max_distance_mm: float = 12.7,
) -> list[tuple[float, float, str]]:
    """Extra label spots beside wire runs that pass close to a connector pin (§6)."""
    bases: list[tuple[float, float, str]] = []
    for cx, cy in connector_points:
        for (x1, y1), (x2, y2) in segments:
            if abs(y1 - y2) < 1e-6:
                bases.extend(_horizontal_near_bases(x1, y1, x2, cx, cy, max_distance_mm))
            elif abs(x1 - x2) < 1e-6:
                bases.extend(_vertical_near_bases(x1, y1, y2, cx, cy, max_distance_mm))
    return bases


def _try_net_label(
    net: str,
    bases: list[tuple[float, float, str]],
    wires: list[Wire],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
    *,
    max_rings: int = 12,
) -> tuple[float, float, str] | None:
    for bx, by, anchor in bases:
        px, py = _place_clear_text(
            bx,
            by,
            _NET_FONT_MM,
            anchor,
            net,
            wires,
            [*static_boxes, *placed],
            bounds=bounds,
            max_rings=max_rings,
        )
        box = _text_box_mm(px, py, _NET_FONT_MM, anchor, net)
        if not _inside(box, bounds):
            continue
        if _overlaps_any(box, [*static_boxes, *placed]):
            continue
        if any(_wire_hits_box(wire, box) for wire in wires):
            continue
        placed.append(box)
        return px, py, anchor
    return None


def _choose_net_label(
    net: str,
    segments: list[tuple[tuple[float, float], tuple[float, float]]],
    connector_points: list[tuple[float, float]],
    wires: list[Wire],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
) -> tuple[float, float, str] | None:
    if connector_points:
        near_bases: list[tuple[float, float, str]] = []
        for segment in segments:
            near_bases.extend(_connector_label_bases(segment, connector_points))
        near_bases.extend(_connector_near_bases(segments, connector_points))
        chosen = _try_net_label(net, near_bases, wires, placed, static_boxes, bounds, max_rings=0)
        if chosen is not None:
            return chosen
        chosen = _try_net_label(net, near_bases, wires, placed, static_boxes, bounds, max_rings=6)
        if chosen is not None:
            return chosen
    for segment in segments:
        bases = [(bx, by, "start") for bx, by in _net_label_bases(segment)]
        chosen = _try_net_label(net, bases, wires, placed, static_boxes, bounds)
        if chosen is not None:
            return chosen
    return None


def _net_label_lines(
    drawing: dgeom.Drawing,
    scale: _SheetScale,
    rail_nets: set[str],
    wires: list[Wire],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
    connector_nets: Mapping[str, list[tuple[float, float]]] | None = None,
) -> list[str]:
    """Name every fully routed signal net once, off its wire and collision-free.

    A net reaching a connector pin is labelled next to that pin so the
    connector's function is readable without tracing the whole wire (§6).
    """
    lines: list[str] = []
    connector_map = connector_nets or {}
    for net in sorted(drawing.wires):
        if net in rail_nets or net.lower().startswith("unconnected-"):
            continue
        segments = [
            (scale(segment[0]), scale(segment[1]))
            for segment in drawing.wires[net]
            if len(segment) == 2
        ]
        if not segments:
            continue
        segments.sort(
            key=lambda seg: -((seg[1][0] - seg[0][0]) ** 2 + (seg[1][1] - seg[0][1]) ** 2)
        )
        chosen = _choose_net_label(
            net,
            segments,
            connector_map.get(net, []),
            wires,
            placed,
            static_boxes,
            bounds,
        )
        if chosen is None:
            continue
        px, py, anchor = chosen
        lines.append(
            _text_element(
                "net",
                px,
                py,
                _NET_FONT_MM,
                anchor,
                net,
                fill=_COLOUR_WIRE,
                italic=True,
            )
        )
    return lines


def _rail_label_lines(
    ports: Iterable[SemanticPort],
    scale: _SheetScale,
    wires: list[Wire],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
) -> list[str]:
    """Name every ground glyph with its net so AGND and DGND stay distinct."""
    lines: list[str] = []
    for port in ports:
        if port.kind != "gnd":
            continue
        base_x, base_y = scale(port.point)
        base_y += 2.8 + _TEXT_ASCENT * _POWER_FONT_MM + 0.3
        x, y = _place_clear_text(
            base_x,
            base_y,
            _POWER_FONT_MM,
            "middle",
            port.net,
            wires,
            [*static_boxes, *placed],
            bounds=bounds,
        )
        placed.append(_text_box_mm(x, y, _POWER_FONT_MM, "middle", port.net))
        lines.append(_text_element("power", x, y, _POWER_FONT_MM, "middle", port.net))
    return lines


def _heading_box(x: float, y: float, heading: str) -> TextBox:
    return _text_box_mm(x, y, _HEADING_FONT_MM, "start", heading, factor=_HEADING_WIDTH)


def _region_bounds(
    refs: Iterable[str],
    body_map: Mapping[str, tuple[float, float, float, float]],
    pin_points: Mapping[str, list[tuple[float, float]]],
    scale: _SheetScale,
) -> TextBox | None:
    xs: list[float] = []
    ys: list[float] = []
    for ref in refs:
        box = body_map.get(ref)
        if box is not None:
            xs.extend((box[0], box[2]))
            ys.extend((box[1], box[3]))
        for point in pin_points.get(ref, []):
            xs.append(point[0])
            ys.append(point[1])
    if not xs:
        return None
    left, top = scale((min(xs), min(ys)))
    right, bottom = scale((max(xs), max(ys)))
    return left, top, right, bottom


def _region_extent(
    refs: Iterable[str],
    body_map: Mapping[str, tuple[float, float, float, float]],
    pin_points: Mapping[str, list[tuple[float, float]]],
    scale: _SheetScale,
) -> tuple[float, float, float] | None:
    bounds = _region_bounds(refs, body_map, pin_points, scale)
    if bounds is None:
        return None
    left, top, right, _bottom = bounds
    return left, right, top


def _choose_heading(
    left: float,
    base: float,
    heading: str,
    wires: list[Wire],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
) -> tuple[float, float, TextBox] | None:
    boxes = [*static_boxes, *placed]
    px, py = _place_clear_text(
        left,
        base,
        _HEADING_FONT_MM,
        "start",
        heading,
        wires,
        boxes,
        bold=True,
        factor=_HEADING_WIDTH,
        bounds=bounds,
        max_rings=10,
    )
    box = _heading_box(px, py, heading)
    if not _inside(box, bounds):
        return None
    if _overlaps_any(box, boxes):
        return None
    if any(_wire_hits_box(wire, box) for wire in wires):
        return None
    return px, py, box


def _region_heading_lines(
    regions: Iterable[tuple[str, Iterable[str]]],
    bodies: list[tuple[str, tuple[float, float, float, float]]],
    pins: list[SemanticPin],
    scale: _SheetScale,
    wires: list[Wire],
    placed: list[TextBox],
    static_boxes: list[TextBox],
    bounds: TextBox,
    titles: Mapping[str, str] | None = None,
) -> tuple[list[str], dict[str, TextBox]]:
    """Title each functional block from the layout's region membership."""
    body_map = dict(bodies)
    pin_points: dict[str, list[tuple[float, float]]] = {}
    for pin in pins:
        pin_points.setdefault(pin.part or pin.ref, []).append(pin.point)
    lines: list[str] = []
    anchors: dict[str, TextBox] = {}
    for region, refs in regions:
        extent = _region_extent(refs, body_map, pin_points, scale)
        if extent is None:
            continue
        left, right, top = extent
        # Include labels drawn over this region's own band (just above its
        # topmost part), not labels from a region stacked above it.
        band = _HEADING_FONT_MM * 4
        region_tops = [
            box[1] for box in placed if box[2] > left and box[0] < right and box[3] >= top - band
        ]
        base = min([top, *region_tops]) - _HEADING_FONT_MM * 1.1
        heading = (titles or {}).get(region) or region.replace("_", " ").upper()
        head_left = left - _REGION_PAD_X_MM + _REGION_HEADING_INSET_MM
        chosen = _choose_heading(head_left, base, heading, wires, placed, static_boxes, bounds)
        if chosen is None:
            continue
        px, py, box = chosen
        placed.append(box)
        anchors[region] = box
        lines.append(
            _text_element(
                "head",
                px,
                py,
                _HEADING_FONT_MM,
                "start",
                heading,
                fill=_COLOUR_HEAD,
                bold=True,
            )
        )
    return lines, anchors


def _region_frame_lines(
    regions: Iterable[tuple[str, Iterable[str]]],
    bodies: list[tuple[str, tuple[float, float, float, float]]],
    pins: list[SemanticPin],
    scale: _SheetScale,
    anchors: Mapping[str, TextBox],
    bounds: TextBox,
) -> list[str]:
    """Enclose each titled block in a dashed region frame (spec §6)."""
    body_map = dict(bodies)
    pin_points: dict[str, list[tuple[float, float]]] = {}
    for pin in pins:
        pin_points.setdefault(pin.part or pin.ref, []).append(pin.point)
    lines: list[str] = []
    for region, refs in regions:
        box = _region_bounds(refs, body_map, pin_points, scale)
        if box is None:
            continue
        left, top, right, bottom = box
        x0 = left - _REGION_PAD_X_MM
        x1 = right + _REGION_PAD_X_MM
        y0 = top - _REGION_PAD_TOP_MM
        y1 = bottom + _REGION_PAD_BOTTOM_MM
        anchor = anchors.get(region)
        if anchor is not None:
            y0 = min(y0, anchor[1] - _REGION_HEADING_CLEAR_MM)
            x0 = min(x0, anchor[0] - _REGION_HEADING_INSET_MM)
            x1 = max(x1, anchor[2] + _REGION_HEADING_INSET_MM)
        x0 = max(x0, bounds[0])
        y0 = max(y0, bounds[1])
        x1 = min(x1, bounds[2])
        y1 = min(y1, bounds[3])
        if x1 - x0 < 2.0 or y1 - y0 < 2.0:
            continue
        lines.append(_region_frame_element(x0, y0, x1, y1))
    return lines


def _static_obstacle_boxes(
    drawing: dgeom.Drawing,
    scale: _SheetScale,
    bodies: Iterable[tuple[str, tuple[float, float, float, float]]],
    pins: Iterable[SemanticPin],
) -> list[TextBox]:
    """Fixed obstacles a free label must keep clear of: parts, leads, pins, frame."""
    boxes: list[TextBox] = []
    for prim in drawing.prims:
        if isinstance(prim, dgeom.Text):
            continue
        x0, y0, x1, y1 = dgeom.prim_box(prim)
        left, top = scale((min(x0, x1), min(y0, y1)))
        right, bottom = scale((max(x0, x1), max(y0, y1)))
        boxes.append((left - 0.1, top - 0.1, right + 0.1, bottom + 0.1))
    for _ref, body in bodies:
        left, top = scale((body[0], body[1]))
        right, bottom = scale((body[2], body[3]))
        boxes.append(
            (
                min(left, right) - 0.1,
                min(top, bottom) - 0.1,
                max(left, right) + 0.1,
                max(top, bottom) + 0.1,
            )
        )
    for pin in pins:
        cx, cy = scale(pin.point)
        boxes.append((cx - 0.35, cy - 0.35, cx + 0.35, cy + 0.35))
    boxes.append(
        (
            230.0,
            257.0,
            PAGE_WIDTH_MM - FRAME_INNER_MM / 2,
            PAGE_HEIGHT_MM - FRAME_INNER_MM / 2,
        )
    )
    return boxes


def render_diagen_svg(
    drawing: dgeom.Drawing,
    sidecar: Mapping[str, object],
    title: str,
    *,
    pins: Iterable[SemanticPin] = (),
    bodies: Iterable[tuple[str, tuple[float, float, float, float]]] = (),
    ports: Iterable[SemanticPort] = (),
    regions: Iterable[tuple[str, Iterable[str]]] = (),
    region_titles: Mapping[str, str] | None = None,
    notes: Iterable[str] = (),
    value_map: Mapping[str, str] | None = None,
    focus: tuple[float, float] | None = None,
) -> str:
    """Render one resolved diagen ``Drawing`` as the approved readable SVG.

    The drawing supplies every coordinate; this function only adds the fixed A3
    frame, the project typography and the semantic layer, then validates the
    result with the shared readable-SVG contract. ``focus`` is the drawing
    point (the dominant hub centre) mapped to the sheet centre.
    """
    pin_list = list(pins)
    body_list = list(bodies)
    port_list = list(ports)
    region_list = list(regions)
    note_list = list(notes)
    drawing_box = _drawing_bbox(drawing, pin_list, body_list, port_list)
    scale = _SheetScale(drawing_box, focus=focus)
    references, values, rails = _sidecar_sets(sidecar)
    wire_segments = [
        (scale(segment[0]), scale(segment[1]))
        for segments in drawing.wires.values()
        for segment in segments
        if len(segment) == 2
    ]
    bounds = _frame_content_bounds()
    static_boxes = _static_obstacle_boxes(drawing, scale, body_list, pin_list)
    replacements = _value_replacements(sidecar, value_map)
    placed: list[TextBox] = []
    pin_lines = _pin_lines(pin_list, body_list, scale, wire_segments, placed, static_boxes, bounds)
    primitive_lines, drawn_values, reference_spots = _primitive_lines(
        drawing,
        scale,
        references,
        values,
        rails,
        _wire_keys(drawing),
        _junction_keys(drawing),
        wire_segments,
        placed,
        static_boxes,
        bounds,
        replacements=replacements,
    )
    value_lines = _value_lines(
        sidecar,
        scale,
        reference_spots,
        drawn_values,
        wire_segments,
        placed,
        static_boxes,
        bounds,
        value_map=value_map,
    )
    rail_nets = {port.net for port in port_list if port.kind != "net"}
    heading_lines, heading_anchors = _region_heading_lines(
        region_list,
        body_list,
        pin_list,
        scale,
        wire_segments,
        placed,
        static_boxes,
        bounds,
        titles=region_titles,
    )
    frame_lines = _region_frame_lines(
        region_list,
        body_list,
        pin_list,
        scale,
        heading_anchors,
        bounds,
    )
    connector_keys = {
        (round(pin.point[0], 3), round(pin.point[1], 3))
        for pin in pin_list
        if pin.kind == "connector"
    }
    connector_nets: dict[str, list[tuple[float, float]]] = {}
    for port in port_list:
        if port.kind != "net":
            continue
        key = (round(port.point[0], 3), round(port.point[1], 3))
        if key in connector_keys:
            point = scale(port.point)
            connector_nets.setdefault(port.net, []).append(point)
    net_lines = _net_label_lines(
        drawing,
        scale,
        rail_nets,
        wire_segments,
        placed,
        static_boxes,
        bounds,
        connector_nets,
    )
    rail_label_lines = _rail_label_lines(
        port_list,
        scale,
        wire_segments,
        placed,
        static_boxes,
        bounds,
    )
    note_lines = _notes_lines(note_list, placed, static_boxes, bounds)

    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" '
        f'width="{PAGE_WIDTH_MM:g}mm" height="{PAGE_HEIGHT_MM:g}mm" '
        f'viewBox="0 0 {PAGE_WIDTH_MM:g} {PAGE_HEIGHT_MM:g}" '
        'font-family="sans-serif">',
        f"<title>{escape(title)}</title>",
        f"<desc>{escape(_description(sidecar, title))}</desc>",
    ]
    lines += _sheet_frame(title)
    lines += frame_lines
    drawing_lines = [
        *_wire_lines(drawing, scale),
        *primitive_lines,
        *value_lines,
        *net_lines,
        *rail_label_lines,
        *_junction_lines(drawing, scale),
        *_body_lines(body_list, scale),
        *pin_lines,
        *_port_lines(port_list, scale),
        *heading_lines,
        *note_lines,
    ]
    lines.extend(drawing_lines)
    metadata = escape(json.dumps(sidecar, sort_keys=True, separators=(",", ":")))
    lines.append(f"<metadata>{metadata}</metadata>")
    lines.append("</svg>")
    svg = _dedupe(_drop_zero_length("\n".join(lines)))
    drawn_texts = {prim.s for prim in drawing.prims if isinstance(prim, dgeom.Text)}
    unlabelled = rails - drawn_texts
    validate_readable_svg(
        svg,
        sidecar,
        title,
        junctions=[scale(point) for point in drawing.junctions],
        value_map=value_map,
        hidden_texts=unlabelled,
        require_semantics=True,
    )
    return svg


__all__ = [
    "SemanticPin",
    "SemanticPort",
    "render_diagen_svg",
]
