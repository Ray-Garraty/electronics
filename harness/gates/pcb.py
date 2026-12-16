from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from harness.common.paths import BOARD_PATH
from harness.common.typing_extract import parsed_number
from harness.gates.netlist import normalize_net_name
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


class PcbError(Exception):
    """The committed PCB cannot be parsed or is missing a required field."""


@dataclass(frozen=True)
class Point:
    x: float
    y: float


@dataclass(frozen=True)
class Pad:
    number: str
    net: str
    position: Point
    size: tuple[float, float]
    through_hole: bool


@dataclass(frozen=True)
class Footprint:
    reference: str
    lib_id: str
    position: Point
    pads: tuple[Pad, ...]
    value: str = ""
    bbox: tuple[float, float, float, float] | None = None


@dataclass(frozen=True)
class Segment:
    start: Point
    end: Point
    width: float
    layer: str
    net: str


@dataclass(frozen=True)
class Via:
    position: Point
    diameter: float
    net: str


@dataclass(frozen=True)
class Zone:
    net: str
    layer: str
    polygon: tuple[Point, ...]


@dataclass(frozen=True)
class Pcb:
    footprints: tuple[Footprint, ...]
    segments: tuple[Segment, ...]
    vias: tuple[Via, ...]
    zones: tuple[Zone, ...]
    outline: tuple[Segment, ...]

    def footprint(self, reference: str) -> Footprint | None:
        for footprint in self.footprints:
            if footprint.reference == reference:
                return footprint
        return None

    def net_pads(self) -> dict[str, set[tuple[str, str]]]:
        nets: dict[str, set[tuple[str, str]]] = {}
        for footprint in self.footprints:
            for pad in footprint.pads:
                if not pad.net:
                    continue
                nets.setdefault(pad.net, set()).add((footprint.reference, pad.number))
        return nets


def _required_number(value: str | None, label: str) -> float:
    if value is None:
        raise PcbError(f"design/board.kicad_pcb is missing {label}")
    parsed = parsed_number(value)
    if parsed is None:
        raise PcbError(f"design/board.kicad_pcb has a non-numeric {label}")
    return parsed


def _xy(node: Node, label: str) -> Point:
    return Point(
        _required_number(scalar(node, 1), f"{label} x"),
        _required_number(scalar(node, 2), f"{label} y"),
    )


def _child_xy(node: Node, name: str, label: str) -> Point:
    child = first_child(node, name)
    if child is None:
        raise PcbError(f"design/board.kicad_pcb is missing {label}.{name}")
    return _xy(child, f"{label}.{name}")


def _net_names(root: Node) -> dict[str, str]:
    names: dict[str, str] = {}
    for net in child_lists(root, "net"):
        code = scalar(net, 1)
        name = scalar(net, 2)
        if code is None:
            raise PcbError("design/board.kicad_pcb has a net without a code")
        names[code] = normalize_net_name(name) if name else ""
    return names


def _net(node: Node, names: Mapping[str, str], label: str) -> str:
    net = first_child(node, "net")
    if net is None:
        return ""
    code = scalar(net, 1)
    if code is None:
        raise PcbError(f"design/board.kicad_pcb has {label} without a net code")
    if code not in names:
        raise PcbError(f"design/board.kicad_pcb has {label} with undeclared net code {code}")
    return names[code]


def _rotate(local: Point, degrees: float) -> Point:
    if degrees == 0:
        return local
    radians = math.radians(-degrees)
    cosine = math.cos(radians)
    sine = math.sin(radians)
    return Point(
        local.x * cosine - local.y * sine,
        local.x * sine + local.y * cosine,
    )


def _at(node: Node, label: str) -> tuple[Point, float]:
    at = first_child(node, "at")
    if at is None:
        raise PcbError(f"design/board.kicad_pcb is missing {label}.at")
    point = _xy(at, f"{label}.at")
    raw_angle = scalar(at, 3)
    angle = _required_number(raw_angle, f"{label}.at angle") if raw_angle is not None else 0.0
    return point, angle


def _size(node: Node, label: str) -> tuple[float, float]:
    size = first_child(node, "size")
    if size is None:
        raise PcbError(f"design/board.kicad_pcb is missing {label}.size")
    return (
        _required_number(scalar(size, 1), f"{label}.size width"),
        _required_number(scalar(size, 2), f"{label}.size height"),
    )


def _property(footprint: Node, name: str) -> str:
    for prop in child_lists(footprint, "property"):
        if scalar(prop, 1) == name:
            value = scalar(prop, 2)
            return value if value is not None else ""
    return ""


def _reference(footprint: Node) -> str:
    return _property(footprint, "Reference")


def _pad(node: Node, origin: Point, angle: float, names: Mapping[str, str]) -> Pad:
    number = scalar(node, 1)
    if number is None:
        raise PcbError("design/board.kicad_pcb has a pad without a number")
    local, _pad_angle = _at(node, f"pad {number}")
    rotated = _rotate(local, angle)
    kind = scalar(node, 2) or ""
    return Pad(
        number=number,
        net=_net(node, names, f"pad {number}"),
        position=Point(origin.x + rotated.x, origin.y + rotated.y),
        size=_size(node, f"pad {number}"),
        through_hole=kind == "thru_hole",
    )


def _footprint_bbox(
    node: Node, origin: Point, angle: float, pads: tuple[Pad, ...]
) -> tuple[float, float, float, float] | None:
    points: list[Point] = []
    for kind in ("fp_rect", "fp_line"):
        for graphic in child_lists(node, kind):
            layer = child_value(graphic, "layer") or ""
            if not layer.endswith("CrtYd"):
                continue
            start = first_child(graphic, "start")
            end = first_child(graphic, "end")
            if start is None or end is None:
                continue
            box_start = _xy(start, f"{kind}.start")
            box_end = _xy(end, f"{kind}.end")
            corners = (
                (box_start.x, box_start.y),
                (box_end.x, box_start.y),
                (box_start.x, box_end.y),
                (box_end.x, box_end.y),
            )
            for corner in corners:
                rotated = _rotate(Point(corner[0], corner[1]), angle)
                points.append(Point(origin.x + rotated.x, origin.y + rotated.y))
    if not points:
        for pad in pads:
            points.extend(
                (
                    Point(pad.position.x - pad.size[0] / 2, pad.position.y - pad.size[1] / 2),
                    Point(pad.position.x + pad.size[0] / 2, pad.position.y - pad.size[1] / 2),
                    Point(pad.position.x - pad.size[0] / 2, pad.position.y + pad.size[1] / 2),
                    Point(pad.position.x + pad.size[0] / 2, pad.position.y + pad.size[1] / 2),
                )
            )
    if not points:
        return None
    xs = [point.x for point in points]
    ys = [point.y for point in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _footprints(root: Node, names: Mapping[str, str]) -> tuple[Footprint, ...]:
    footprints: list[Footprint] = []
    for node in child_lists(root, "footprint"):
        lib_id = scalar(node, 1)
        if lib_id is None:
            raise PcbError("design/board.kicad_pcb has a footprint without a library id")
        origin, angle = _at(node, f"footprint {lib_id}")
        pads = tuple(_pad(pad, origin, angle, names) for pad in child_lists(node, "pad"))
        footprints.append(
            Footprint(
                reference=_reference(node),
                lib_id=lib_id,
                position=origin,
                pads=pads,
                value=_property(node, "Value"),
                bbox=_footprint_bbox(node, origin, angle, pads),
            )
        )
    return tuple(footprints)


def _segments(root: Node, names: Mapping[str, str]) -> tuple[Segment, ...]:
    segments: list[Segment] = []
    for node in child_lists(root, "segment"):
        net = _net(node, names, "segment")
        width = first_child(node, "width")
        layer = child_value(node, "layer") or ""
        segments.append(
            Segment(
                start=_child_xy(node, "start", "segment"),
                end=_child_xy(node, "end", "segment"),
                width=_required_number(
                    scalar(width, 1) if width is not None else None, "segment.width"
                ),
                layer=layer,
                net=net,
            )
        )
    return tuple(segments)


def _vias(root: Node, names: Mapping[str, str]) -> tuple[Via, ...]:
    vias: list[Via] = []
    for node in child_lists(root, "via"):
        size = first_child(node, "size")
        vias.append(
            Via(
                position=_child_xy(node, "at", "via"),
                diameter=_required_number(
                    scalar(size, 1) if size is not None else None, "via.size"
                ),
                net=_net(node, names, "via"),
            )
        )
    return tuple(vias)


def _points(pts: Node) -> tuple[Point, ...]:
    if head(pts) != "pts":
        return ()
    return tuple(_xy(point, "pts.xy") for point in child_lists(pts, "xy"))


def _zone(node: Node, names: Mapping[str, str]) -> tuple[Zone, ...]:
    net = _net(node, names, "zone")
    layer = child_value(node, "layer") or ""
    polygons: list[tuple[Point, ...]] = []
    for filled in child_lists(node, "filled_polygon"):
        points = first_child(filled, "pts")
        if points is not None:
            parsed = _points(points)
            if parsed:
                polygons.append(parsed)
    if not polygons:
        polygon = first_child(node, "polygon")
        points = first_child(polygon, "pts") if polygon is not None else None
        if points is not None:
            parsed = _points(points)
            if parsed:
                polygons.append(parsed)
    return tuple(Zone(net=net, layer=layer, polygon=polygon) for polygon in polygons)


def _zones(root: Node, names: Mapping[str, str]) -> tuple[Zone, ...]:
    zones: list[Zone] = []
    for node in child_lists(root, "zone"):
        zones.extend(_zone(node, names))
    return tuple(zones)


def _outline(root: Node) -> tuple[Segment, ...]:
    segments: list[Segment] = []
    for node in child_lists(root, "gr_line"):
        if child_value(node, "layer") != "Edge.Cuts":
            continue
        segments.append(
            Segment(
                start=_child_xy(node, "start", "gr_line"),
                end=_child_xy(node, "end", "gr_line"),
                width=0.0,
                layer="Edge.Cuts",
                net="",
            )
        )
    for node in child_lists(root, "gr_rect"):
        if child_value(node, "layer") != "Edge.Cuts":
            continue
        start = _child_xy(node, "start", "gr_rect")
        end = _child_xy(node, "end", "gr_rect")
        corners = [
            start,
            Point(end.x, start.y),
            end,
            Point(start.x, end.y),
        ]
        for index, point in enumerate(corners):
            segments.append(
                Segment(
                    start=point,
                    end=corners[(index + 1) % len(corners)],
                    width=0.0,
                    layer="Edge.Cuts",
                    net="",
                )
            )
    return tuple(segments)


def parse_pcb(text: str) -> Pcb:
    try:
        root = parse(text)
    except SexprError as exc:
        raise PcbError(f"design/board.kicad_pcb is not valid S-expression: {exc}") from exc
    if head(root) != "kicad_pcb":
        raise PcbError("design/board.kicad_pcb must start with a 'kicad_pcb' list")
    names = _net_names(root)
    return Pcb(
        footprints=_footprints(root, names),
        segments=_segments(root, names),
        vias=_vias(root, names),
        zones=_zones(root, names),
        outline=_outline(root),
    )


def load_pcb(board_root: Path) -> Pcb:
    path = board_root / BOARD_PATH
    if not path.is_file():
        raise PcbError("G-Parity: design/board.kicad_pcb is missing; author the Stage 5 layout")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PcbError(f"design/board.kicad_pcb cannot be read: {exc}") from exc
    return parse_pcb(text)


__all__ = [
    "BOARD_PATH",
    "Footprint",
    "Pad",
    "Pcb",
    "PcbError",
    "Point",
    "Segment",
    "Via",
    "Zone",
    "load_pcb",
    "parse_pcb",
]
