from __future__ import annotations

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.gates.invariants import Invariant, Invariants
from harness.gates.machine import MachineConstraints
from harness.gates.pcb import Footprint, Pad, Pcb, Point, Segment, Via, Zone
from harness.render.machine import render_rules
from harness.render.project import render_project

GATE = "G5"
PROJECT_DIR = Path("design")
CONSTRAINTS_PATH = Path("design") / "machine_constraints.json"
RULES_PATH = Path("design") / "rules.kicad_dru"
_EPSILON = 1e-6
_MAX_CYCLE_EDGES = 64
_MAX_CYCLES = 16


class LayoutError(Exception):
    """The PCB layout cannot satisfy G5 effective minima or layout invariants."""


@dataclass(frozen=True)
class Minima:
    clearance_mm: float
    track_width_mm: float
    annular_ring_mm: float


@dataclass(frozen=True)
class NetclassMinima:
    name: str
    minima: Minima


@dataclass(frozen=True)
class EffectiveMinima:
    board: Minima
    netclasses: tuple[NetclassMinima, ...]
    custom: Minima


@dataclass(frozen=True)
class _Edge:
    start: int
    end: int
    segment: Segment


def _number(value: object, label: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise LayoutError(f"{GATE}: {label} must be a number")
    return float(value)


def _mapping(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise LayoutError(f"{GATE}: {label} must be a mapping")
    return cast(dict[str, object], value)


def _project(board_root: Path) -> dict[str, object]:
    projects = sorted((board_root / PROJECT_DIR).glob("*.kicad_pro"))
    if not projects:
        raise LayoutError(
            f"{GATE}: design/*.kicad_pro is missing; commit the KiCad project settings"
        )
    if len(projects) > 1:
        names = ", ".join(path.name for path in projects)
        raise LayoutError(f"{GATE}: design/ has multiple .kicad_pro files ({names}); keep one")
    try:
        raw = cast(object, json.loads(projects[0].read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise LayoutError(f"{GATE}: {projects[0].name} cannot be read: {exc}") from exc
    return _mapping(raw, projects[0].name)


def _compare(scope: str, value: float, required: float, kind: str) -> None:
    if value + _EPSILON >= required:
        return
    raise LayoutError(
        f"{GATE}: {scope} {kind}={value:g} mm is below the derived minimum {required:g} mm; "
        "raise the setting instead of lowering the machine constraint"
    )


def _board_minima(project: dict[str, object]) -> Minima:
    board = _mapping(project.get("board"), "board")
    settings = _mapping(board.get("design_settings"), "board.design_settings")
    rules = _mapping(settings.get("rules"), "board.design_settings.rules")
    return Minima(
        clearance_mm=_number(rules.get("min_clearance"), "board rules.min_clearance"),
        track_width_mm=_number(rules.get("min_track_width"), "board rules.min_track_width"),
        annular_ring_mm=_number(
            rules.get("min_via_annular_width"), "board rules.min_via_annular_width"
        ),
    )


def _netclass_minima(project: dict[str, object]) -> tuple[NetclassMinima, ...]:
    net_settings = _mapping(project.get("net_settings"), "net_settings")
    raw_classes = net_settings.get("classes")
    if not isinstance(raw_classes, list) or not raw_classes:
        raise LayoutError(f"{GATE}: net_settings.classes must be a non-empty list")
    classes: list[NetclassMinima] = []
    for index, item in enumerate(cast(list[object], raw_classes)):
        record = _mapping(item, f"net_settings.classes[{index}]")
        name = record.get("name")
        if not isinstance(name, str) or not name:
            raise LayoutError(f"{GATE}: net_settings.classes[{index}] has no name")
        via_diameter = _number(record.get("via_diameter"), f"netclass '{name}' via_diameter")
        via_drill = _number(record.get("via_drill"), f"netclass '{name}' via_drill")
        classes.append(
            NetclassMinima(
                name=name,
                minima=Minima(
                    clearance_mm=_number(record.get("clearance"), f"netclass '{name}' clearance"),
                    track_width_mm=_number(
                        record.get("track_width"), f"netclass '{name}' track_width"
                    ),
                    annular_ring_mm=(via_diameter - via_drill) / 2.0,
                ),
            )
        )
    return tuple(classes)


def _check_machine_artifacts(board_root: Path, constraints: MachineConstraints) -> None:
    path = board_root / CONSTRAINTS_PATH
    if not path.is_file():
        raise LayoutError(
            f"{GATE}: design/machine_constraints.json is missing; run pcb machine derive"
        )
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise LayoutError(f"{GATE}: design/machine_constraints.json cannot be read: {exc}") from exc
    document = _mapping(raw, "machine_constraints.json")
    recorded = document.get("constraints_sha256")
    if recorded != constraints.constraints_sha256:
        raise LayoutError(
            f"{GATE}: design/machine_constraints.json records {recorded}, but G0 derives "
            f"{constraints.constraints_sha256}; re-run pcb machine derive"
        )
    rules_path = board_root / RULES_PATH
    if not rules_path.is_file():
        raise LayoutError(f"{GATE}: design/rules.kicad_dru is missing; run pcb machine derive")
    expected = render_rules(
        min_clearance_mm=constraints.min_clearance_mm,
        min_width_mm=constraints.min_width_mm,
        min_annular_ring_mm=constraints.min_annular_ring_mm,
    )
    try:
        actual = rules_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LayoutError(f"{GATE}: design/rules.kicad_dru cannot be read: {exc}") from exc
    if actual != expected:
        raise LayoutError(
            f"{GATE}: design/rules.kicad_dru does not match the G0 constraints; "
            "re-run pcb machine derive instead of editing it"
        )


def check_effective_minima(board_root: Path, constraints: MachineConstraints) -> EffectiveMinima:
    _check_machine_artifacts(board_root, constraints)
    project = _project(board_root)
    board = _board_minima(project)
    effective_clearance = constraints.effective_min_clearance_mm
    effective_width = constraints.effective_min_width_mm
    _compare("board min_clearance", board.clearance_mm, effective_clearance, "clearance")
    _compare("board min_track_width", board.track_width_mm, effective_width, "track width")
    _compare(
        "board min_via_annular_width",
        board.annular_ring_mm,
        constraints.min_annular_ring_mm,
        "annular ring",
    )
    classes = _netclass_minima(project)
    for entry in classes:
        minima = entry.minima
        _compare(
            f"netclass '{entry.name}'",
            minima.clearance_mm,
            effective_clearance,
            "clearance",
        )
        _compare(
            f"netclass '{entry.name}'",
            minima.track_width_mm,
            effective_width,
            "track width",
        )
        _compare(
            f"netclass '{entry.name}'",
            minima.annular_ring_mm,
            constraints.min_annular_ring_mm,
            "annular ring",
        )
    _check_project_artifact(board_root, constraints)
    custom = Minima(
        clearance_mm=effective_clearance,
        track_width_mm=effective_width,
        annular_ring_mm=constraints.min_annular_ring_mm,
    )
    return EffectiveMinima(board=board, netclasses=classes, custom=custom)


def _check_project_artifact(board_root: Path, constraints: MachineConstraints) -> None:
    path = board_root / PROJECT_DIR / "board.kicad_pro"
    if not path.is_file():
        raise LayoutError(f"{GATE}: design/board.kicad_pro is missing; run pcb machine derive")
    expected = render_project(
        min_clearance_mm=constraints.effective_min_clearance_mm,
        min_track_width_mm=constraints.effective_min_width_mm,
        min_annular_ring_mm=constraints.min_annular_ring_mm,
    )
    try:
        actual = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LayoutError(f"{GATE}: design/board.kicad_pro cannot be read: {exc}") from exc
    if actual != expected:
        raise LayoutError(
            f"{GATE}: design/board.kicad_pro does not match the G0 constraints; "
            "re-run pcb machine derive instead of editing it"
        )


def _point_segment_distance(point: Point, start: Point, end: Point) -> float:
    dx = end.x - start.x
    dy = end.y - start.y
    length_squared = dx * dx + dy * dy
    if length_squared <= _EPSILON:
        return math.hypot(point.x - start.x, point.y - start.y)
    t = ((point.x - start.x) * dx + (point.y - start.y) * dy) / length_squared
    t = max(0.0, min(1.0, t))
    nearest = Point(start.x + t * dx, start.y + t * dy)
    return math.hypot(point.x - nearest.x, point.y - nearest.y)


def _orientation(a: Point, b: Point, c: Point) -> float:
    return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)


def _on_segment(start: Point, end: Point, point: Point) -> bool:
    return (
        min(start.x, end.x) - _EPSILON <= point.x <= max(start.x, end.x) + _EPSILON
        and min(start.y, end.y) - _EPSILON <= point.y <= max(start.y, end.y) + _EPSILON
    )


def _segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    o1 = _orientation(a, b, c)
    o2 = _orientation(a, b, d)
    o3 = _orientation(c, d, a)
    o4 = _orientation(c, d, b)
    if ((o1 > _EPSILON and o2 < -_EPSILON) or (o1 < -_EPSILON and o2 > _EPSILON)) and (
        (o3 > _EPSILON and o4 < -_EPSILON) or (o3 < -_EPSILON and o4 > _EPSILON)
    ):
        return True
    if abs(o1) <= _EPSILON and _on_segment(a, b, c):
        return True
    if abs(o2) <= _EPSILON and _on_segment(a, b, d):
        return True
    if abs(o3) <= _EPSILON and _on_segment(c, d, a):
        return True
    return bool(abs(o4) <= _EPSILON and _on_segment(c, d, b))


def _segment_distance(first: Segment, second: Segment) -> float:
    if _segments_intersect(first.start, first.end, second.start, second.end):
        return 0.0
    distances = [
        _point_segment_distance(first.start, second.start, second.end),
        _point_segment_distance(first.end, second.start, second.end),
        _point_segment_distance(second.start, first.start, first.end),
        _point_segment_distance(second.end, first.start, first.end),
    ]
    return min(distances)


def _point_in_polygon(point: Point, polygon: tuple[Point, ...]) -> bool:
    inside = False
    count = len(polygon)
    for index in range(count):
        a = polygon[index]
        b = polygon[(index + 1) % count]
        if (a.y > point.y) != (b.y > point.y):
            x = (b.x - a.x) * (point.y - a.y) / (b.y - a.y) + a.x
            if point.x < x:
                inside = not inside
    return inside


def _point_polygon_distance(point: Point, polygon: tuple[Point, ...]) -> float:
    if _point_in_polygon(point, polygon):
        return 0.0
    count = len(polygon)
    return min(
        _point_segment_distance(point, polygon[index], polygon[(index + 1) % count])
        for index in range(count)
    )


def _pad_radius(pad: Pad) -> float:
    return max(pad.size) / 2.0


def _pad_segment_distance(pad: Pad, segment: Segment) -> float:
    return max(
        0.0,
        _point_segment_distance(pad.position, segment.start, segment.end)
        - _pad_radius(pad)
        - segment.width / 2.0,
    )


def _pad_pad_distance(first: Pad, second: Pad) -> float:
    distance = math.hypot(
        first.position.x - second.position.x, first.position.y - second.position.y
    )
    return max(0.0, distance - _pad_radius(first) - _pad_radius(second))


def _via_segment_distance(via: Via, segment: Segment) -> float:
    return max(
        0.0,
        _point_segment_distance(via.position, segment.start, segment.end)
        - via.diameter / 2.0
        - segment.width / 2.0,
    )


def _center(item: Pad | Segment | Via) -> Point:
    if isinstance(item, Pad):
        return item.position
    if isinstance(item, Via):
        return item.position
    return Point((item.start.x + item.end.x) / 2.0, (item.start.y + item.end.y) / 2.0)


def _pad_touch(pad: Pad, other: object) -> bool:
    if isinstance(other, Pad):
        return _pad_pad_distance(pad, other) <= _EPSILON
    if isinstance(other, Segment):
        return _pad_segment_distance(pad, other) <= _EPSILON
    if isinstance(other, Via):
        distance = math.hypot(pad.position.x - other.position.x, pad.position.y - other.position.y)
        return distance <= (other.diameter / 2.0 + _pad_radius(pad)) + _EPSILON
    if isinstance(other, Zone):
        return _point_polygon_distance(pad.position, other.polygon) <= _EPSILON
    return False


def _segment_touch(segment: Segment, other: object) -> bool:
    if isinstance(other, Pad):
        return _pad_segment_distance(other, segment) <= _EPSILON
    if isinstance(other, Segment):
        return _segment_distance(segment, other) <= (segment.width + other.width) / 2.0 + _EPSILON
    if isinstance(other, Via):
        return _via_segment_distance(other, segment) <= _EPSILON
    if isinstance(other, Zone):
        return _point_polygon_distance(_center(segment), other.polygon) <= _EPSILON
    return False


def _via_touch(via: Via, other: object) -> bool:
    if isinstance(other, Pad):
        return _pad_touch(other, via)
    if isinstance(other, Segment):
        return _via_segment_distance(via, other) <= _EPSILON
    if isinstance(other, Via):
        return (
            math.hypot(via.position.x - other.position.x, via.position.y - other.position.y)
            <= (via.diameter + other.diameter) / 2.0 + _EPSILON
        )
    if isinstance(other, Zone):
        return _point_polygon_distance(via.position, other.polygon) <= _EPSILON
    return False


def _zone_touch(zone: Zone, other: object) -> bool:
    if isinstance(other, Zone):
        return any(_point_in_polygon(point, other.polygon) for point in zone.polygon) or any(
            _point_in_polygon(point, zone.polygon) for point in other.polygon
        )
    if isinstance(other, (Pad, Segment, Via)):
        return _point_polygon_distance(_center(other), zone.polygon) <= _EPSILON
    return False


def _touching(first: object, second: object) -> bool:
    if isinstance(first, Pad):
        return _pad_touch(first, second)
    if isinstance(first, Segment):
        return _segment_touch(first, second)
    if isinstance(first, Via):
        return _via_touch(first, second)
    if isinstance(first, Zone):
        return _zone_touch(first, second)
    return False


def _net_copper(pcb: Pcb, net: str) -> list[Pad | Segment | Via | Zone]:
    copper: list[Pad | Segment | Via | Zone] = []
    for footprint in pcb.footprints:
        copper.extend(pad for pad in footprint.pads if pad.net == net)
    copper.extend(segment for segment in pcb.segments if segment.net == net)
    copper.extend(via for via in pcb.vias if via.net == net)
    copper.extend(zone for zone in pcb.zones if zone.net == net)
    return copper


def _components(items: list[Pad | Segment | Via | Zone]) -> list[list[Pad | Segment | Via | Zone]]:
    parent = list(range(len(items)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first: int, second: int) -> None:
        a = find(first)
        b = find(second)
        if a != b:
            parent[b] = a

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if _touching(items[i], items[j]):
                union(i, j)
    groups: dict[int, list[Pad | Segment | Via | Zone]] = {}
    for index, item in enumerate(items):
        groups.setdefault(find(index), []).append(item)
    return list(groups.values())


def _footprint_bbox(pcb: Pcb, reference: str) -> tuple[float, float, float, float]:
    footprint = pcb.footprint(reference)
    if footprint is None:
        raise LayoutError(f"{GATE}: single_tie_point names ref '{reference}', not on the PCB")
    points = [footprint.position]
    points.extend(pad.position for pad in footprint.pads)
    return (
        min(point.x for point in points),
        min(point.y for point in points),
        max(point.x for point in points),
        max(point.y for point in points),
    )


def _intersects_bbox(
    item: Pad | Segment | Via | Zone, bbox: tuple[float, float, float, float]
) -> bool:
    x_min, y_min, x_max, y_max = bbox
    if isinstance(item, Zone):
        return any(
            x_min <= point.x <= x_max and y_min <= point.y <= y_max for point in item.polygon
        )
    point = item.position if isinstance(item, (Pad, Via)) else _center(item)
    return x_min <= point.x <= x_max and y_min <= point.y <= y_max


def _check_single_tie_point(invariant: Invariant, pcb: Pcb) -> None:
    raw_groups = invariant.target.get("groups")
    if not isinstance(raw_groups, list):
        raise LayoutError(f"{GATE}: invariant {invariant.id} groups must be a list")
    groups = [entry for entry in cast(list[object], raw_groups) if isinstance(entry, str)]
    count = invariant.params.get("count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise LayoutError(f"{GATE}: invariant {invariant.id} count must be an integer >= 1")
    items: list[Pad | Segment | Via | Zone] = []
    for net in groups:
        copper = _net_copper(pcb, net)
        if not copper:
            raise LayoutError(
                f"{GATE}: invariant {invariant.id} names net '{net}', but the PCB has no copper on it"
            )
        items.extend(copper)
    near = invariant.target.get("near")
    bbox = _footprint_bbox(pcb, near) if isinstance(near, str) else None
    components = _components(items)
    if bbox is not None:
        components = [
            component
            for component in components
            if any(_intersects_bbox(item, bbox) for item in component)
        ]
    if len(components) != count:
        raise LayoutError(
            f"{GATE}: invariant {invariant.id} expected {count} ground tie component(s), "
            f"found {len(components)}"
        )


def _copper_items_with_context(
    pcb: Pcb, net: str
) -> list[tuple[Pad | Segment | Via | Zone, str | None, str | None]]:
    items: list[tuple[Pad | Segment | Via | Zone, str | None, str | None]] = [
        (pad, footprint.reference, pad.number)
        for footprint in pcb.footprints
        for pad in footprint.pads
        if pad.net == net
    ]
    items.extend((segment, None, None) for segment in pcb.segments if segment.net == net)
    items.extend((via, None, None) for via in pcb.vias if via.net == net)
    items.extend((zone, None, None) for zone in pcb.zones if zone.net == net)
    return items


def _pad_node(
    items: list[tuple[Pad | Segment | Via | Zone, str | None, str | None]],
    selector: object,
    label: str,
    invariant: Invariant,
) -> int:
    record = _mapping(selector, f"invariant {invariant.id} {label}")
    reference = record.get("ref")
    pin = record.get("pin")
    if not isinstance(reference, str) or not isinstance(pin, str):
        raise LayoutError(f"{GATE}: invariant {invariant.id} {label} needs string ref/pin")
    for index, (item, ref, number) in enumerate(items):
        if isinstance(item, Pad) and ref == reference and number == pin:
            return index
    raise LayoutError(
        f"{GATE}: invariant {invariant.id} {label} pad {reference}.{pin} is not on the net"
    )


def _edge_disjoint_paths(adjacency: list[list[int]], source: int, sink: int) -> int:
    capacity: dict[tuple[int, int], int] = {}
    for node, neighbours in enumerate(adjacency):
        for neighbour in neighbours:
            capacity[(node, neighbour)] = 1
    flow = 0
    while True:
        previous: dict[int, int | None] = {source: None}
        queue = [source]
        while queue and sink not in previous:
            node = queue.pop(0)
            for neighbour in adjacency[node]:
                if neighbour not in previous and capacity.get((node, neighbour), 0) > 0:
                    previous[neighbour] = node
                    queue.append(neighbour)
        if sink not in previous:
            return flow
        node = sink
        while previous[node] is not None:
            parent = cast(int, previous[node])
            capacity[(parent, node)] -= 1
            capacity[(node, parent)] = capacity.get((node, parent), 0) + 1
            node = parent
        flow += 1


def _boundary_spec(invariant: Invariant) -> tuple[str, float, float, float] | None:
    raw = invariant.target.get("boundary")
    if raw is None:
        return None
    record = _mapping(raw, f"invariant {invariant.id} boundary")
    axis = record.get("axis")
    if axis not in {"x", "y"}:
        raise LayoutError(f"{GATE}: invariant {invariant.id} boundary.axis must be 'x' or 'y'")
    coordinate = _number(record.get("coordinate"), f"invariant {invariant.id} boundary.coordinate")
    raw_range = record.get("range")
    if not isinstance(raw_range, list):
        raise LayoutError(
            f"{GATE}: invariant {invariant.id} boundary.range must be a two-number list"
        )
    values = cast(list[object], raw_range)
    if len(values) != 2:
        raise LayoutError(
            f"{GATE}: invariant {invariant.id} boundary.range must be a two-number list"
        )
    low = _number(values[0], f"invariant {invariant.id} boundary.range[0]")
    high = _number(values[1], f"invariant {invariant.id} boundary.range[1]")
    if low > high:
        raise LayoutError(
            f"{GATE}: invariant {invariant.id} boundary.range minimum {low:g} exceeds {high:g}"
        )
    return cast(str, axis), coordinate, low, high


def _line_side(value: float, coordinate: float) -> int:
    if abs(value - coordinate) <= _EPSILON:
        return 0
    return 1 if value > coordinate else -1


def _shortest_path(adjacency: list[list[int]], source: int, sink: int) -> list[int] | None:
    previous: dict[int, int | None] = {source: None}
    queue = [source]
    while queue:
        node = queue.pop(0)
        if node == sink:
            break
        for neighbour in adjacency[node]:
            if neighbour not in previous:
                previous[neighbour] = node
                queue.append(neighbour)
    if sink not in previous:
        return None
    path: list[int] = []
    node: int | None = sink
    while node is not None:
        path.append(node)
        node = previous[node]
    path.reverse()
    return path


def _segment_boundary(
    segment: Segment, axis: str, coordinate: float
) -> tuple[Point | None, tuple[tuple[float, float], int] | None]:
    start_value = segment.start.x if axis == "x" else segment.start.y
    end_value = segment.end.x if axis == "x" else segment.end.y
    start_side = _line_side(start_value, coordinate)
    end_side = _line_side(end_value, coordinate)
    if start_side * end_side < 0:
        fraction = (coordinate - start_value) / (end_value - start_value)
        other = (
            segment.start.y + fraction * (segment.end.y - segment.start.y)
            if axis == "x"
            else segment.start.x + fraction * (segment.end.x - segment.start.x)
        )
        point = Point(coordinate, other) if axis == "x" else Point(other, coordinate)
        return point, None
    if start_side == 0 and end_side != 0:
        return None, ((round(segment.start.x, 6), round(segment.start.y, 6)), end_side)
    if end_side == 0 and start_side != 0:
        return None, ((round(segment.end.x, 6), round(segment.end.y, 6)), start_side)
    return None, None


def _check_boundary_points(
    points: list[Point],
    axis: str,
    coordinate: float,
    low: float,
    high: float,
    count: int,
    invariant: Invariant,
) -> None:
    net = invariant.target.get("net")
    if len(points) != count:
        raise LayoutError(
            f"{GATE}: invariant {invariant.id} boundary {axis}={coordinate:g} expected {count} "
            f"crossing(s) of net '{net}', found {len(points)}"
        )
    other_axis = "y" if axis == "x" else "x"
    for point in points:
        value = point.y if axis == "x" else point.x
        if value < low - _EPSILON or value > high + _EPSILON:
            raise LayoutError(
                f"{GATE}: invariant {invariant.id} boundary crossing at {other_axis}={value:g} "
                f"is outside range [{low:g}, {high:g}]"
            )


def boundary_crossing_points(
    segments: Iterable[Segment], axis: str, coordinate: float
) -> list[Point]:
    points: list[Point] = []
    on_line: dict[tuple[float, float], set[int]] = {}
    for segment in segments:
        point, endpoint = _segment_boundary(segment, axis, coordinate)
        if point is not None:
            points.append(point)
        if endpoint is not None:
            key, side = endpoint
            on_line.setdefault(key, set()).add(side)
    points.extend(
        Point(x, y) for (x, y), sides in sorted(on_line.items()) if -1 in sides and 1 in sides
    )
    return points


def _boundary_crossings(
    items: list[tuple[Pad | Segment | Via | Zone, str | None, str | None]],
    path: list[int],
    axis: str,
    coordinate: float,
    low: float,
    high: float,
    count: int,
    invariant: Invariant,
) -> None:
    segments: list[Segment] = []
    for index in path:
        item, _, _ = items[index]
        if isinstance(item, Zone):
            raise LayoutError(
                f"{GATE}: invariant {invariant.id} boundary check does not support copper "
                f"zones on net '{invariant.target.get('net')}'"
            )
        if isinstance(item, Segment):
            segments.append(item)
    points = boundary_crossing_points(segments, axis, coordinate)
    _check_boundary_points(points, axis, coordinate, low, high, count, invariant)


def _copper_adjacency(
    items: list[tuple[Pad | Segment | Via | Zone, str | None, str | None]],
) -> list[list[int]]:
    adjacency: list[list[int]] = [[] for _ in items]
    for first in range(len(items)):
        for second in range(first + 1, len(items)):
            if _touching(items[first][0], items[second][0]):
                adjacency[first].append(second)
                adjacency[second].append(first)
    return adjacency


def _check_single_ground_tie(invariant: Invariant, pcb: Pcb) -> None:
    net = invariant.target.get("net")
    count = invariant.params.get("count")
    if not isinstance(net, str):
        raise LayoutError(f"{GATE}: invariant {invariant.id} net must be a string")
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise LayoutError(f"{GATE}: invariant {invariant.id} count must be an integer >= 1")
    items = _copper_items_with_context(pcb, net)
    if not items:
        raise LayoutError(
            f"{GATE}: invariant {invariant.id} names net '{net}', but the PCB has no copper on it"
        )
    source = _pad_node(items, invariant.target.get("from"), "from", invariant)
    sink = _pad_node(items, invariant.target.get("to"), "to", invariant)
    if source == sink:
        raise LayoutError(f"{GATE}: invariant {invariant.id} from and to must differ")
    adjacency = _copper_adjacency(items)
    paths = _edge_disjoint_paths(adjacency, source, sink)
    if paths != count:
        raise LayoutError(
            f"{GATE}: invariant {invariant.id} expected {count} copper trace(s) between "
            f"'{net}' {invariant.target.get('from')} and {invariant.target.get('to')}, "
            f"found {paths}"
        )
    boundary = _boundary_spec(invariant)
    if boundary is None:
        return
    axis, coordinate, low, high = boundary
    path = _shortest_path(adjacency, source, sink)
    if path is None:
        raise LayoutError(
            f"{GATE}: invariant {invariant.id} has no copper path between "
            f"{invariant.target.get('from')} and {invariant.target.get('to')}"
        )
    _boundary_crossings(items, path, axis, coordinate, low, high, count, invariant)


def _segment_graph(
    segments: list[Segment],
) -> tuple[list[Point], dict[int, list[tuple[int, int]]]]:
    vertices: list[Point] = []
    index: dict[tuple[float, float], int] = {}

    def vertex(point: Point) -> int:
        key = (round(point.x, 6), round(point.y, 6))
        if key not in index:
            index[key] = len(vertices)
            vertices.append(Point(key[0], key[1]))
        return index[key]

    edges = [
        _Edge(start=vertex(segment.start), end=vertex(segment.end), segment=segment)
        for segment in segments
    ]
    adjacency: dict[int, list[tuple[int, int]]] = {}
    for edge_index, edge in enumerate(edges):
        adjacency.setdefault(edge.start, []).append((edge.end, edge_index))
        adjacency.setdefault(edge.end, []).append((edge.start, edge_index))
    return vertices, adjacency


def _walk_cycles(
    start: int,
    adjacency: dict[int, list[tuple[int, int]]],
    vertices: list[Point],
) -> dict[frozenset[int], tuple[Point, ...]]:
    found: dict[frozenset[int], tuple[Point, ...]] = {}
    stack: list[tuple[int, tuple[int, ...], tuple[int, ...]]] = [(start, (start,), ())]
    while stack:
        current, path, path_edges = stack.pop()
        if len(path_edges) > _MAX_CYCLE_EDGES or len(found) >= _MAX_CYCLES:
            continue
        for neighbor, edge_index in adjacency[current]:
            if edge_index in path_edges:
                continue
            if neighbor == start and len(path_edges) >= 3:
                cycle = tuple(vertices[path[i]] for i in range(len(path)))
                found.setdefault(frozenset((*path_edges, edge_index)), cycle)
                continue
            if neighbor in path:
                continue
            stack.append((neighbor, (*path, neighbor), (*path_edges, edge_index)))
    return found


def _cycle_polygons(segments: list[Segment]) -> list[tuple[Point, ...]]:
    vertices, adjacency = _segment_graph(segments)
    found: dict[frozenset[int], tuple[Point, ...]] = {}
    for start in adjacency:
        found.update(_walk_cycles(start, adjacency, vertices))
    return list(found.values())


def _around_points(pcb: Pcb, net: str) -> list[tuple[Point, float]]:
    around: list[tuple[Point, float]] = [
        (pad.position, _pad_radius(pad))
        for footprint in pcb.footprints
        for pad in footprint.pads
        if pad.net == net
    ]
    around.extend((segment.start, 0.0) for segment in pcb.segments if segment.net == net)
    around.extend((segment.end, 0.0) for segment in pcb.segments if segment.net == net)
    around.extend((via.position, via.diameter / 2.0) for via in pcb.vias if via.net == net)
    if not around:
        raise LayoutError(f"{GATE}: net '{net}' has no copper on the PCB")
    return around


def _ring_polygons(
    pcb: Pcb, ring_net: str, closure: bool
) -> tuple[list[Segment], list[tuple[Point, ...]]]:
    ring = [segment for segment in pcb.segments if segment.net == ring_net]
    if not ring:
        raise LayoutError(f"{GATE}: ring net '{ring_net}' has no tracks on the PCB")
    polygons = _cycle_polygons(ring)
    if closure and not polygons:
        raise LayoutError(f"{GATE}: ring net '{ring_net}' has no closed copper loop")
    if not polygons:
        polygons = [zone.polygon for zone in pcb.zones if zone.net == ring_net]
    return ring, polygons


def _encloses(
    polygon: tuple[Point, ...],
    around: list[tuple[Point, float]],
    ring: list[Segment],
    gap: float,
) -> bool:
    if not all(_point_in_polygon(point, polygon) for point, _radius in around):
        return False
    return all(
        min(_point_segment_distance(point, segment.start, segment.end) for segment in ring)
        >= gap + radius - _EPSILON
        for point, radius in around
    )


def _check_geometry_ring(invariant: Invariant, pcb: Pcb) -> None:
    around_net = invariant.target.get("around_net")
    ring_net = invariant.target.get("ring_net")
    closure = invariant.target.get("closure")
    gap = _number(invariant.params.get("gap_mm"), f"invariant {invariant.id} gap_mm")
    if not isinstance(around_net, str) or not isinstance(ring_net, str):
        raise LayoutError(f"{GATE}: invariant {invariant.id} needs string nets")
    if not isinstance(closure, bool):
        raise LayoutError(f"{GATE}: invariant {invariant.id} closure must be a boolean")
    around = _around_points(pcb, around_net)
    ring, polygons = _ring_polygons(pcb, ring_net, closure)
    if any(_encloses(polygon, around, ring, gap) for polygon in polygons):
        return
    raise LayoutError(
        f"{GATE}: invariant {invariant.id} found no '{ring_net}' loop enclosing '{around_net}' "
        f"with a {gap:g} mm gap"
    )


def _mounting_holes(pcb: Pcb) -> list[tuple[Point, float]]:
    holes: list[tuple[Point, float]] = []
    for footprint in pcb.footprints:
        if footprint.value != "MountingHole" and not footprint.reference.startswith("#H"):
            continue
        holes.extend((pad.position, max(pad.size) / 2.0) for pad in footprint.pads)
    return holes


def _rect_circle_gap(bbox: tuple[float, float, float, float], centre: Point) -> float:
    x0, y0, x1, y1 = bbox
    dx = max(x0 - centre.x, 0.0, centre.x - x1)
    dy = max(y0 - centre.y, 0.0, centre.y - y1)
    return math.hypot(dx, dy)


def _clearance_short(gap: float, radius: float, min_clearance: float) -> bool:
    return gap + _EPSILON < radius + min_clearance


def _footprint_hole_violations(
    invariant_id: str,
    footprint: Footprint,
    holes: list[tuple[Point, float]],
    min_clearance: float,
) -> list[str]:
    if footprint.bbox is None:
        raise LayoutError(
            f"{GATE}: invariant {invariant_id} cannot measure footprint "
            f"'{footprint.reference}' (no courtyard or pads)"
        )
    found: list[str] = []
    for centre, radius in holes:
        if _clearance_short(_rect_circle_gap(footprint.bbox, centre), radius, min_clearance):
            found.append(f"courtyard {footprint.reference}")
            break
    for pad in footprint.pads:
        pad_bbox = (
            pad.position.x - pad.size[0] / 2.0,
            pad.position.y - pad.size[1] / 2.0,
            pad.position.x + pad.size[0] / 2.0,
            pad.position.y + pad.size[1] / 2.0,
        )
        for centre, radius in holes:
            if _clearance_short(_rect_circle_gap(pad_bbox, centre), radius, min_clearance):
                found.append(f"pad {footprint.reference}.{pad.number}")
                break
    return found


def _track_hole_violations(
    segments: tuple[Segment, ...], holes: list[tuple[Point, float]], min_clearance: float
) -> list[str]:
    found: list[str] = []
    for segment in segments:
        for centre, radius in holes:
            gap = _point_segment_distance(centre, segment.start, segment.end)
            if _clearance_short(gap - segment.width / 2.0, radius, min_clearance):
                found.append(f"track {segment.net or '-'}")
                break
    return found


def _via_hole_violations(
    vias: tuple[Via, ...], holes: list[tuple[Point, float]], min_clearance: float
) -> list[str]:
    found: list[str] = []
    for via in vias:
        for centre, radius in holes:
            gap = math.hypot(via.position.x - centre.x, via.position.y - centre.y)
            if _clearance_short(gap - via.diameter / 2.0, radius, min_clearance):
                found.append(f"via {via.net or '-'}")
                break
    return found


def _check_mounting_hole_clearance(invariant: Invariant, pcb: Pcb) -> None:
    raw = invariant.params.get("min_clearance_mm", 0.0)
    min_clearance = _number(raw, f"invariant {invariant.id} min_clearance_mm")
    holes = _mounting_holes(pcb)
    if not holes:
        raise LayoutError(f"{GATE}: invariant {invariant.id} found no mounting-hole footprints")
    hole_refs = {
        footprint.reference
        for footprint in pcb.footprints
        if footprint.value == "MountingHole" or footprint.reference.startswith("#H")
    }
    violations: list[str] = []
    for footprint in pcb.footprints:
        if footprint.reference not in hole_refs:
            violations.extend(
                _footprint_hole_violations(invariant.id, footprint, holes, min_clearance)
            )
    violations.extend(_track_hole_violations(pcb.segments, holes, min_clearance))
    violations.extend(_via_hole_violations(pcb.vias, holes, min_clearance))
    if violations:
        raise LayoutError(
            f"{GATE}: invariant {invariant.id} found copper or courtyards closer than "
            f"{min_clearance:g} mm to a mounting hole: {', '.join(sorted(set(violations)))}"
        )


_LAYOUT_CHECKS = {
    "single_tie_point": _check_single_tie_point,
    "single_ground_tie": _check_single_ground_tie,
    "geometry_ring": _check_geometry_ring,
    "mounting_hole_clearance": _check_mounting_hole_clearance,
}


def check_layout_invariants(invariants: Invariants, pcb: Pcb) -> int:
    evaluated = 0
    for invariant in invariants.items:
        if invariant.phase != "layout":
            continue
        checker = _LAYOUT_CHECKS.get(invariant.check)
        if checker is None:
            raise LayoutError(
                f"{GATE}: invariant {invariant.id} uses check '{invariant.check}', "
                "which cannot be evaluated against a PCB"
            )
        evaluated += 1
        checker(invariant, pcb)
    return evaluated


__all__ = [
    "GATE",
    "EffectiveMinima",
    "LayoutError",
    "Minima",
    "NetclassMinima",
    "boundary_crossing_points",
    "check_effective_minima",
    "check_layout_invariants",
]
