from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

from harness.gates.invariants import InvariantsError, load_invariants
from harness.gates.layout import boundary_crossing_points
from harness.gates.pcb import Pcb, PcbError, Point, load_pcb, parse_pcb
from harness.layout.tools import LayoutToolError, load_board, pcbnew, save_board

TIE_CHECK = "single_ground_tie"
TIE_FOOTPRINT = "#TIE1"
TIE_SUFFIXES = ("_TIE_A", "_TIE_B")
DEFAULT_GRID_MM = 1.0
PAD_GAP_MARGIN_MM = 0.01
_EPSILON = 1e-6


class TieError(Exception):
    """A single-ground tie cannot be split, searched or restored."""


@dataclass(frozen=True)
class TieBoundary:
    axis: str
    coordinate: float
    low: float
    high: float


@dataclass(frozen=True)
class TieSpec:
    invariant_id: str
    net: str
    source_ref: str
    source_pin: str
    sink_ref: str
    sink_pin: str
    count: int
    boundary: TieBoundary
    zone: tuple[float, float, float, float] | None
    grid_mm: float
    clearance_mm: float
    min_width_mm: float
    edge_clearance_mm: float
    boundary_source: str


@dataclass(frozen=True)
class TiePlacement:
    net: str
    nets: tuple[str, str]
    boundary: TieBoundary
    tie_point: tuple[float, float]
    pads: tuple[tuple[float, float], tuple[float, float]]
    footprint: str
    width_mm: float
    pad_size_mm: float


def _mapping(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TieError(f"G5: {label} must be a mapping")
    return cast(dict[str, object], value)


def _number(value: object, label: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise TieError(f"G5: {label} must be a number")
    return float(value)


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise TieError(f"G5: {label} must be a non-empty string")
    return value


def _pin(value: object, label: str) -> tuple[str, str]:
    record = _mapping(value, label)
    return _text(record.get("ref"), f"{label}.ref"), _text(record.get("pin"), f"{label}.pin")


def _boundary_from_target(target: Mapping[str, object], invariant_id: str) -> TieBoundary | None:
    raw = target.get("boundary")
    if raw is None:
        return None
    record = _mapping(raw, f"invariant {invariant_id} boundary")
    axis = record.get("axis")
    if axis not in {"x", "y"}:
        raise TieError(f"G5: invariant {invariant_id} boundary.axis must be 'x' or 'y'")
    coordinate = _number(record.get("coordinate"), f"invariant {invariant_id} boundary.coordinate")
    raw_range = record.get("range")
    if not isinstance(raw_range, list) or len(cast(list[object], raw_range)) != 2:
        raise TieError(f"G5: invariant {invariant_id} boundary.range must be a two-number list")
    values = cast(list[object], raw_range)
    low = _number(values[0], f"invariant {invariant_id} boundary.range[0]")
    high = _number(values[1], f"invariant {invariant_id} boundary.range[1]")
    if low > high:
        raise TieError(f"G5: invariant {invariant_id} boundary.range minimum exceeds maximum")
    return TieBoundary(axis=cast(str, axis), coordinate=coordinate, low=low, high=high)


def _placement_context(
    board_root: Path,
) -> tuple[tuple[float, float, float, float] | None, float, float]:
    path = board_root / "design" / "placement.yaml"
    if not path.is_file():
        return None, DEFAULT_GRID_MM, 0.0
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError) as exc:
        raise TieError(f"G5: design/placement.yaml cannot be read: {exc}") from exc
    document = _mapping(raw, "design/placement.yaml")
    grid = _number(document.get("grid_mm", DEFAULT_GRID_MM), "placement.grid_mm")
    edge = _number(document.get("edge_clearance_mm", 0.0), "placement.edge_clearance_mm")
    if grid <= 0 or edge < 0:
        raise TieError("G5: placement.grid_mm must be positive and edge_clearance_mm >= 0")
    zones = document.get("zones")
    zone: tuple[float, float, float, float] | None = None
    if isinstance(zones, dict):
        raw_zone = cast(dict[str, object], zones).get("tie")
        if raw_zone is not None:
            if not isinstance(raw_zone, list) or len(cast(list[object], raw_zone)) != 4:
                raise TieError("G5: placement.zones.tie must be four numbers")
            values = cast(list[object], raw_zone)
            zone = (
                _number(values[0], "placement.zones.tie[0]"),
                _number(values[1], "placement.zones.tie[1]"),
                _number(values[2], "placement.zones.tie[2]"),
                _number(values[3], "placement.zones.tie[3]"),
            )
    return zone, grid, edge


def _zone_boundary(zone: tuple[float, float, float, float], invariant_id: str) -> TieBoundary:
    x1, y1, x2, y2 = zone
    if x2 < x1 or y2 < y1:
        raise TieError(f"G5: placement.zones.tie for {invariant_id} has inverted bounds")
    if x2 - x1 <= y2 - y1:
        return TieBoundary("x", (x1 + x2) / 2.0, y1, y2)
    return TieBoundary("y", (y1 + y2) / 2.0, x1, x2)


def _outline_bbox(pcb: Pcb) -> tuple[float, float, float, float]:
    points = [point for segment in pcb.outline for point in (segment.start, segment.end)]
    if not points:
        raise TieError("G5: board outline is missing; cannot resolve a tie boundary")
    return (
        min(point.x for point in points),
        min(point.y for point in points),
        max(point.x for point in points),
        max(point.y for point in points),
    )


def _pad_position(pcb: Pcb, reference: str, pin: str, invariant_id: str) -> Point:
    footprint = pcb.footprint(reference)
    if footprint is None:
        raise TieError(f"G5: invariant {invariant_id} names {reference}, not on the PCB")
    for pad in footprint.pads:
        if pad.number == pin:
            return pad.position
    raise TieError(f"G5: invariant {invariant_id} pad {reference}.{pin} is not on the PCB")


def _bisector_boundary(
    board_root: Path,
    source_ref: str,
    source_pin: str,
    sink_ref: str,
    sink_pin: str,
    invariant_id: str,
) -> TieBoundary:
    try:
        pcb = load_pcb(board_root)
    except PcbError as exc:
        raise TieError(str(exc)) from exc
    source = _pad_position(pcb, source_ref, source_pin, invariant_id)
    sink = _pad_position(pcb, sink_ref, sink_pin, invariant_id)
    x_min, y_min, x_max, y_max = _outline_bbox(pcb)
    if abs(sink.x - source.x) >= abs(sink.y - source.y):
        return TieBoundary("x", (source.x + sink.x) / 2.0, y_min, y_max)
    return TieBoundary("y", (source.y + sink.y) / 2.0, x_min, x_max)


def _machine_minima(board_root: Path) -> tuple[float, float]:
    path = board_root / "design" / "machine_constraints.json"
    if not path.is_file():
        raise TieError(f"G5: {path} is missing; run pcb machine derive")
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise TieError(f"G5: {path} cannot be read: {exc}") from exc
    document = _mapping(raw, str(path))
    derived = document.get("derived")
    if not isinstance(derived, dict):
        raise TieError(f"G5: {path} has no derived block")
    record = cast(dict[str, object], derived)
    clearance = _number(record.get("min_clearance_mm"), f"{path} derived.min_clearance_mm")
    width = _number(record.get("min_width_mm"), f"{path} derived.min_width_mm")
    return clearance, width


def load_tie_spec(board_root: Path) -> TieSpec | None:
    try:
        invariants = load_invariants(board_root)
    except InvariantsError as exc:
        raise TieError(str(exc)) from exc
    matches = [item for item in invariants.items if item.check == TIE_CHECK]
    if not matches:
        return None
    if len(matches) > 1:
        raise TieError(f"G5: expected exactly one {TIE_CHECK} invariant, found {len(matches)}")
    invariant = matches[0]
    net = _text(invariant.target.get("net"), f"{invariant.id} net")
    source_ref, source_pin = _pin(invariant.target.get("from"), f"{invariant.id} from")
    sink_ref, sink_pin = _pin(invariant.target.get("to"), f"{invariant.id} to")
    count = invariant.params.get("count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise TieError(f"G5: invariant {invariant.id} count must be an integer >= 1")
    if count != 1:
        raise TieError(
            f"G5: invariant {invariant.id} asks for {count} ties; the DSN-only split "
            "authors exactly one bridge"
        )
    zone, grid, edge = _placement_context(board_root)
    boundary = _boundary_from_target(invariant.target, invariant.id)
    source = "invariant"
    if boundary is None and zone is not None:
        boundary = _zone_boundary(zone, invariant.id)
        source = "zone"
    if boundary is None:
        boundary = _bisector_boundary(
            board_root, source_ref, source_pin, sink_ref, sink_pin, invariant.id
        )
        source = "bisector"
    clearance, width = _machine_minima(board_root)
    return TieSpec(
        invariant_id=invariant.id,
        net=net,
        source_ref=source_ref,
        source_pin=source_pin,
        sink_ref=sink_ref,
        sink_pin=sink_pin,
        count=count,
        boundary=boundary,
        zone=zone,
        grid_mm=grid,
        clearance_mm=clearance,
        min_width_mm=width,
        edge_clearance_mm=edge,
        boundary_source=source,
    )


def _point_segment_distance(point: Point, start: Point, end: Point) -> float:
    dx = end.x - start.x
    dy = end.y - start.y
    length_squared = dx * dx + dy * dy
    if length_squared <= _EPSILON:
        return math.hypot(point.x - start.x, point.y - start.y)
    t = ((point.x - start.x) * dx + (point.y - start.y) * dy) / length_squared
    t = max(0.0, min(1.0, t))
    return math.hypot(point.x - (start.x + t * dx), point.y - (start.y + t * dy))


def _corridor(spec: TieSpec) -> tuple[float, float]:
    low, high = spec.boundary.low, spec.boundary.high
    if spec.zone is not None:
        x1, y1, x2, y2 = spec.zone
        if spec.boundary.axis == "x" and x1 - _EPSILON <= spec.boundary.coordinate <= x2 + _EPSILON:
            low, high = max(low, y1), min(high, y2)
        if spec.boundary.axis == "y" and y1 - _EPSILON <= spec.boundary.coordinate <= y2 + _EPSILON:
            low, high = max(low, x1), min(high, x2)
    return low, high


def _tie_pad_size(spec: TieSpec) -> float:
    return max(2.0 * spec.min_width_mm, spec.min_width_mm + 2.0 * spec.clearance_mm)


def _tie_pad_offset(spec: TieSpec, pad_size: float) -> float:
    return pad_size / 2.0 + spec.clearance_mm / 2.0 + PAD_GAP_MARGIN_MM


def _point_is_legal(pcb: Pcb, point: Point, spec: TieSpec, half: float) -> bool:
    x_min, y_min, x_max, y_max = _outline_bbox(pcb)
    margin = spec.edge_clearance_mm + half
    if not (
        x_min + margin <= point.x <= x_max - margin and y_min + margin <= point.y <= y_max - margin
    ):
        return False
    for footprint in pcb.footprints:
        for pad in footprint.pads:
            required = spec.clearance_mm + max(pad.size) / 2.0 + half
            if math.hypot(point.x - pad.position.x, point.y - pad.position.y) < required - _EPSILON:
                return False
    for segment in pcb.segments:
        required = spec.clearance_mm + segment.width / 2.0 + half
        if _point_segment_distance(point, segment.start, segment.end) < required - _EPSILON:
            return False
    for via in pcb.vias:
        required = spec.clearance_mm + via.diameter / 2.0 + half
        if math.hypot(point.x - via.position.x, point.y - via.position.y) < required - _EPSILON:
            return False
    return True


def _tie_point_is_legal(
    pcb: Pcb, point: Point, spec: TieSpec, pad_size: float, offset: float
) -> bool:
    half = pad_size / 2.0
    if not _point_is_legal(pcb, point, spec, half):
        return False
    for pad in _tie_pad_offsets((point.x, point.y), spec.boundary, offset):
        if not _point_is_legal(pcb, Point(*pad), spec, half):
            return False
    return True


def find_tie_point(board_path: Path, spec: TieSpec) -> tuple[float, float] | None:
    try:
        pcb = parse_pcb(board_path.read_text(encoding="utf-8"))
    except (OSError, PcbError) as exc:
        raise TieError(f"G5: cannot read '{board_path}': {exc}") from exc
    if any(zone.net == spec.net for zone in pcb.zones):
        raise TieError(
            f"G5: tie net '{spec.net}' has copper zones; the DSN-only split refuses them"
        )
    low, high = _corridor(spec)
    if low > high + _EPSILON:
        raise TieError(
            f"G5: boundary {spec.boundary.axis}={spec.boundary.coordinate:g} does not "
            "intersect the tie corridor"
        )
    step = spec.grid_mm if spec.grid_mm > _EPSILON else DEFAULT_GRID_MM
    count = int((high - low) / step + _EPSILON)
    center = round(((low + high) / 2.0 - low) / step)
    center = max(0, min(count, center))
    pad_size = _tie_pad_size(spec)
    offset = _tie_pad_offset(spec, pad_size)
    for delta in range(count + 1):
        indices = (center,) if delta == 0 else (center + delta, center - delta)
        for index in indices:
            if index < 0 or index > count:
                continue
            value = low + index * step
            point = (
                Point(spec.boundary.coordinate, value)
                if spec.boundary.axis == "x"
                else Point(value, spec.boundary.coordinate)
            )
            if _tie_point_is_legal(pcb, point, spec, pad_size, offset):
                return (point.x, point.y)
    return None


def _to_point(position: Any, module: Any) -> Point:
    return Point(module.ToMM(position.x), module.ToMM(position.y))


def _side(point: Point, boundary: TieBoundary) -> int:
    value = point.x if boundary.axis == "x" else point.y
    if abs(value - boundary.coordinate) <= _EPSILON:
        return 0
    return -1 if value < boundary.coordinate else 1


def _assign_tie_copper(
    board: Any,
    module: Any,
    net_name: str,
    nets: tuple[Any, Any],
    boundary: TieBoundary,
) -> None:
    for footprint in board.GetFootprints():
        if footprint.GetReference() == TIE_FOOTPRINT:
            continue
        for pad in footprint.Pads():
            if pad.GetNetname() != net_name:
                continue
            side = _side(_to_point(pad.GetPosition(), module), boundary)
            if side == 0:
                raise TieError(
                    f"G5: pad {footprint.GetReference()}.{pad.GetNumber()} lies on the tie boundary"
                )
            pad.SetNet(nets[0] if side < 0 else nets[1])
    for track in board.GetTracks():
        if track.GetNetname() != net_name:
            continue
        if track.GetClass() == "PCB_VIA":
            position = _to_point(track.GetPosition(), module)
        else:
            start = _to_point(track.GetStart(), module)
            end = _to_point(track.GetEnd(), module)
            position = Point((start.x + end.x) / 2.0, (start.y + end.y) / 2.0)
        side = _side(position, boundary)
        if side == 0:
            raise TieError("G5: tie-net copper lies on the tie boundary")
        track.SetNet(nets[0] if side < 0 else nets[1])


def _tie_pad_offsets(
    point: tuple[float, float], boundary: TieBoundary, offset: float
) -> tuple[tuple[float, float], tuple[float, float]]:
    if boundary.axis == "x":
        return (
            (point[0] - offset, point[1]),
            (point[0] + offset, point[1]),
        )
    return (
        (point[0], point[1] - offset),
        (point[0], point[1] + offset),
    )


def _add_tie_footprint(
    board: Any,
    module: Any,
    point: tuple[float, float],
    boundary: TieBoundary,
    nets: tuple[Any, Any],
    pad_size: float,
    offset: float,
) -> Any:
    footprint = module.FOOTPRINT(board)
    footprint.SetReference(TIE_FOOTPRINT)
    footprint.SetValue("TIE")
    footprint.SetFPID(module.LIB_ID("local", "TIE"))
    footprint.SetPosition(module.VECTOR2I_MM(*point))
    pads = _tie_pad_offsets(point, boundary, offset)
    for number, net, position in (("1", nets[0], pads[0]), ("2", nets[1], pads[1])):
        pad = module.PAD(footprint)
        pad.SetNumber(number)
        pad.SetAttribute(module.PAD_ATTRIB_SMD)
        pad.SetShape(module.PAD_SHAPE_RECT)
        pad.SetSize(module.VECTOR2I_MM(pad_size, pad_size))
        layers = module.LSET()
        layers.AddLayer(module.F_Cu)
        layers.AddLayer(module.F_Mask)
        layers.AddLayer(module.F_Paste)
        pad.SetLayerSet(layers)
        pad.SetPosition(module.VECTOR2I_MM(*position))
        pad.SetNet(net)
        footprint.Add(pad)
    board.Add(footprint)
    return footprint


def _temporary_nets(board: Any, module: Any, spec: TieSpec) -> tuple[str, str]:
    names = (f"{spec.net}{TIE_SUFFIXES[0]}", f"{spec.net}{TIE_SUFFIXES[1]}")
    for name in names:
        if board.FindNet(name) is not None:
            raise TieError(f"G5: board already has temporary net '{name}'")
    nets: list[Any] = []
    for name in names:
        net = module.NETINFO_ITEM(board, name)
        board.Add(net)
        nets.append(net)
    return names


def split_tie(board_path: Path, output_path: Path, spec: TieSpec) -> TiePlacement:
    point = find_tie_point(board_path, spec)
    if point is None:
        raise TieError(
            f"G5: no legal tie point on {spec.boundary.axis}={spec.boundary.coordinate:g} "
            f"between {spec.boundary.low:g} and {spec.boundary.high:g}"
        )
    try:
        board = load_board(board_path)
    except LayoutToolError as exc:
        raise TieError(str(exc)) from exc
    module = pcbnew()
    names = _temporary_nets(board, module, spec)
    nets = (board.FindNet(names[0]), board.FindNet(names[1]))
    if nets[0] is None or nets[1] is None:
        raise TieError("G5: temporary tie nets could not be created")
    _assign_tie_copper(board, module, spec.net, nets, spec.boundary)
    pad_size = _tie_pad_size(spec)
    offset = _tie_pad_offset(spec, pad_size)
    pads = _tie_pad_offsets(point, spec.boundary, offset)
    _add_tie_footprint(board, module, point, spec.boundary, nets, pad_size, offset)
    save_board(board, output_path)
    return TiePlacement(
        net=spec.net,
        nets=names,
        boundary=spec.boundary,
        tie_point=point,
        pads=pads,
        footprint=TIE_FOOTPRINT,
        width_mm=spec.min_width_mm,
        pad_size_mm=pad_size,
    )


def _restore_original_net(board: Any, module: Any, name: str) -> Any:
    original = board.FindNet(name)
    if original is None:
        original = module.NETINFO_ITEM(board, name)
        board.Add(original)
    return original


def _temporary_net_items(board: Any, names: tuple[str, str]) -> list[Any]:
    nets: list[Any] = []
    for name in names:
        net = board.FindNet(name)
        if net is None:
            raise TieError(f"G5: board has no temporary net '{name}' to restore")
        nets.append(net)
    return nets


def _rename_tie_copper(board: Any, names: tuple[str, str], original: Any) -> None:
    for footprint in board.GetFootprints():
        for pad in footprint.Pads():
            if pad.GetNetname() in names:
                pad.SetNet(original)
    for track in board.GetTracks():
        if track.GetNetname() in names:
            track.SetNet(original)


def _remove_tie_footprint(board: Any) -> None:
    footprint = board.FindFootprintByReference(TIE_FOOTPRINT)
    if footprint is None:
        raise TieError(f"G5: tie footprint '{TIE_FOOTPRINT}' is missing from the routed board")
    board.RemoveNative(footprint)


def _add_bridge(board: Any, module: Any, original: Any, placement: TiePlacement) -> None:
    bridge = module.PCB_TRACK(board)
    bridge.SetLayer(module.F_Cu)
    bridge.SetWidth(module.FromMM(placement.width_mm))
    bridge.SetNet(original)
    bridge.SetStart(module.VECTOR2I_MM(*placement.pads[0]))
    bridge.SetEnd(module.VECTOR2I_MM(*placement.pads[1]))
    board.Add(bridge)


def restore_tie(board_path: Path, output_path: Path, placement: TiePlacement) -> float:
    try:
        board = load_board(board_path)
    except LayoutToolError as exc:
        raise TieError(str(exc)) from exc
    module = pcbnew()
    original = _restore_original_net(board, module, placement.net)
    temporary = _temporary_net_items(board, placement.nets)
    _rename_tie_copper(board, placement.nets, original)
    _remove_tie_footprint(board)
    _add_bridge(board, module, original, placement)
    for net in temporary:
        board.RemoveNative(net)
    save_board(board, output_path)
    return math.dist(placement.pads[0], placement.pads[1])


def tie_signature(placement: TiePlacement | None) -> str:
    if placement is None:
        return "none"
    boundary = placement.boundary
    return ":".join(
        (
            boundary.axis,
            f"{boundary.coordinate:g}",
            f"{boundary.low:g}",
            f"{boundary.high:g}",
            f"{placement.tie_point[0]:g}",
            f"{placement.tie_point[1]:g}",
        )
    )


def count_boundary_crossings(board_path: Path, placement: TiePlacement) -> int:
    try:
        pcb = parse_pcb(board_path.read_text(encoding="utf-8"))
    except (OSError, PcbError) as exc:
        raise TieError(f"G5: cannot read '{board_path}': {exc}") from exc
    segments = [segment for segment in pcb.segments if segment.net == placement.net]
    return len(
        boundary_crossing_points(segments, placement.boundary.axis, placement.boundary.coordinate)
    )


__all__ = [
    "DEFAULT_GRID_MM",
    "TIE_CHECK",
    "TIE_FOOTPRINT",
    "TIE_SUFFIXES",
    "TieBoundary",
    "TieError",
    "TiePlacement",
    "TieSpec",
    "count_boundary_crossings",
    "find_tie_point",
    "load_tie_spec",
    "restore_tie",
    "split_tie",
    "tie_signature",
]
