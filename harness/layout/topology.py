from __future__ import annotations

import math
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.gates.invariants import Invariant, Invariants
from harness.gates.pcb import Pad, Pcb, Point, parse_pcb
from harness.layout.board import TrackSpec, load_board, pcbnew, save_board

MIN_EXPANSION_MM = 0.25
MAX_EXPANSION_MM = 3.0
EXPANSION_STEP_MM = 0.25
EDGE_CLEARANCE_MM = 0.5


class TopologyError(Exception):
    """The guard-ring/star-tie topology cannot be authored for this placement."""


@dataclass(frozen=True)
class RingSpec:
    invariant: Invariant
    around_net: str
    ring_net: str
    gap_mm: float


@dataclass(frozen=True)
class _Box:
    x_min: float
    y_min: float
    x_max: float
    y_max: float

    @property
    def width(self) -> float:
        return self.x_max - self.x_min

    @property
    def height(self) -> float:
        return self.y_max - self.y_min


def guard_ring_spec(invariants: Invariants) -> RingSpec | None:
    for invariant in invariants.items:
        if invariant.check != "geometry_ring":
            continue
        around_net = invariant.target.get("around_net")
        ring_net = invariant.target.get("ring_net")
        gap = invariant.params.get("gap_mm")
        if not isinstance(around_net, str) or not isinstance(ring_net, str):
            raise TopologyError(f"{invariant.id}: geometry_ring needs string nets")
        if not isinstance(gap, int | float) or isinstance(gap, bool):
            raise TopologyError(f"{invariant.id}: geometry_ring gap_mm must be a number")
        return RingSpec(invariant, around_net, ring_net, float(gap))
    return None


def _all_pads(pcb: Pcb) -> tuple[Pad, ...]:
    return tuple(pad for footprint in pcb.footprints for pad in footprint.pads)


def _pad_radius(pad: Pad) -> float:
    return max(pad.size) / 2.0


def _point_segment_distance(point: Point, start: Point, end: Point) -> float:
    dx = end.x - start.x
    dy = end.y - start.y
    if dx == 0.0 and dy == 0.0:
        return math.hypot(point.x - start.x, point.y - start.y)
    length_squared = dx * dx + dy * dy
    t = ((point.x - start.x) * dx + (point.y - start.y) * dy) / length_squared
    t = max(0.0, min(1.0, t))
    return math.hypot(point.x - (start.x + t * dx), point.y - (start.y + t * dy))


def _point_in_box(point: Point, box: _Box) -> bool:
    return box.x_min <= point.x <= box.x_max and box.y_min <= point.y <= box.y_max


def _pad_box(pad: Pad) -> _Box:
    radius = _pad_radius(pad)
    return _Box(
        pad.position.x - radius,
        pad.position.y - radius,
        pad.position.x + radius,
        pad.position.y + radius,
    )


def _union_box(boxes: list[_Box]) -> _Box:
    return _Box(
        min(box.x_min for box in boxes),
        min(box.y_min for box in boxes),
        max(box.x_max for box in boxes),
        max(box.y_max for box in boxes),
    )


def _outline_box(pcb: Pcb) -> _Box:
    points = [point for segment in pcb.outline for point in (segment.start, segment.end)]
    if not points:
        raise TopologyError("board outline is missing; cannot place the guard ring")
    return _Box(
        min(point.x for point in points),
        min(point.y for point in points),
        max(point.x for point in points),
        max(point.y for point in points),
    )


def _corners(box: _Box) -> tuple[Point, Point, Point, Point]:
    return (
        Point(box.x_min, box.y_min),
        Point(box.x_max, box.y_min),
        Point(box.x_max, box.y_max),
        Point(box.x_min, box.y_max),
    )


def _edges(box: _Box) -> tuple[tuple[Point, Point], ...]:
    corners = _corners(box)
    return tuple((corners[index], corners[(index + 1) % 4]) for index in range(4))


def _gap_to_edges(point: Point, box: _Box) -> float:
    return min(_point_segment_distance(point, start, end) for start, end in _edges(box))


def _box_clear_of_pads(
    box: _Box,
    pads: tuple[Pad, ...],
    excluded_nets: frozenset[str],
    clearance_mm: float,
    width_mm: float,
) -> bool:
    for pad in pads:
        if pad.net in excluded_nets:
            continue
        gap = _gap_to_edges(pad.position, box) - _pad_radius(pad) - width_mm / 2.0
        if gap + 1e-6 < clearance_mm:
            return False
    return True


def _around_gap_ok(box: _Box, around: tuple[Pad, ...], gap_mm: float) -> bool:
    for pad in around:
        if not _point_in_box(pad.position, box):
            return False
        if _gap_to_edges(pad.position, box) + 1e-6 < gap_mm + _pad_radius(pad):
            return False
    return True


def _stub_for(
    box: _Box,
    ring_pads: tuple[Pad, ...],
    pads: tuple[Pad, ...],
    ring_net: str,
    clearance_mm: float,
    width_mm: float,
) -> tuple[Point, Point] | None:
    best: tuple[float, Point, Point] | None = None
    for pad in ring_pads:
        for start, end in _edges(box):
            dx = end.x - start.x
            dy = end.y - start.y
            length_squared = dx * dx + dy * dy
            if length_squared == 0.0:
                continue
            t = (pad.position.x - start.x) * dx + (pad.position.y - start.y) * dy
            t = max(0.0, min(1.0, t / length_squared))
            target = Point(start.x + t * dx, start.y + t * dy)
            length = math.hypot(target.x - pad.position.x, target.y - pad.position.y)
            if length <= 1e-6:
                continue
            if not _stub_clear(pad.position, target, pads, ring_net, clearance_mm, width_mm):
                continue
            if best is None or length < best[0]:
                best = (length, pad.position, target)
    if best is None:
        return None
    return (best[1], best[2])


def _stub_clear(
    start: Point,
    end: Point,
    pads: tuple[Pad, ...],
    ring_net: str,
    clearance_mm: float,
    width_mm: float,
) -> bool:
    for pad in pads:
        if pad.net == ring_net:
            continue
        gap = _point_segment_distance(pad.position, start, end)
        gap -= _pad_radius(pad) + width_mm / 2.0
        if gap + 1e-6 < clearance_mm:
            return False
    return True


def _expansions(minimum_mm: float) -> tuple[float, ...]:
    values: list[float] = []
    value = MIN_EXPANSION_MM
    while value <= MAX_EXPANSION_MM + 1e-9:
        if value + 1e-9 >= minimum_mm:
            values.append(round(value, 3))
        value += EXPANSION_STEP_MM
    return tuple(values)


def _candidate_boxes(base: _Box, expansions: tuple[float, ...], allowed: _Box) -> list[_Box]:
    candidates: list[_Box] = []
    for left in expansions:
        for right in expansions:
            for bottom in expansions:
                for top in expansions:
                    box = _Box(
                        base.x_min - left,
                        base.y_min - bottom,
                        base.x_max + right,
                        base.y_max + top,
                    )
                    if (
                        box.x_min >= allowed.x_min
                        and box.y_min >= allowed.y_min
                        and box.x_max <= allowed.x_max
                        and box.y_max <= allowed.y_max
                    ):
                        candidates.append(box)
    candidates.sort(key=lambda box: box.width * box.height)
    return candidates


def plan_guard_ring(
    pcb: Pcb,
    spec: RingSpec,
    min_width_mm: float,
    min_clearance_mm: float,
    edge_clearance_mm: float = EDGE_CLEARANCE_MM,
) -> list[TrackSpec]:
    pads = _all_pads(pcb)
    around = tuple(pad for pad in pads if pad.net == spec.around_net)
    ring_pads = tuple(pad for pad in pads if pad.net == spec.ring_net)
    if not around:
        raise TopologyError(f"around net '{spec.around_net}' has no pads on the board")
    if not ring_pads:
        raise TopologyError(f"ring net '{spec.ring_net}' has no pads on the board")
    width = min_width_mm
    minimum_margin = max(spec.gap_mm, min_clearance_mm + width / 2.0, MIN_EXPANSION_MM)
    expansions = _expansions(minimum_margin)
    if not expansions:
        raise TopologyError("no legal guard-ring expansion fits the machine minima")
    base = _union_box([_pad_box(pad) for pad in around])
    outline = _outline_box(pcb)
    allowed = _Box(
        outline.x_min + edge_clearance_mm,
        outline.y_min + edge_clearance_mm,
        outline.x_max - edge_clearance_mm,
        outline.y_max - edge_clearance_mm,
    )
    excluded = frozenset((spec.around_net, spec.ring_net))
    for box in _candidate_boxes(base, expansions, allowed):
        if not _around_gap_ok(box, around, spec.gap_mm):
            continue
        if not _box_clear_of_pads(box, pads, excluded, min_clearance_mm, width):
            continue
        stub = _stub_for(box, ring_pads, pads, spec.ring_net, min_clearance_mm, width)
        if stub is None:
            continue
        tracks: list[TrackSpec] = []
        for start, end in _edges(box):
            tracks.append(
                TrackSpec(
                    net=spec.ring_net,
                    start=(start.x, start.y),
                    end=(end.x, end.y),
                    width_mm=width,
                )
            )
        tracks.append(
            TrackSpec(
                net=spec.ring_net,
                start=(stub[0].x, stub[0].y),
                end=(stub[1].x, stub[1].y),
                width_mm=width,
            )
        )
        return tracks
    raise TopologyError(
        f"no clearance-clean guard ring around '{spec.around_net}' fits the board "
        f"for this placement"
    )


def plan_tie_stubs(
    pcb: Pcb,
    component: str,
    nets: tuple[str, ...],
    min_width_mm: float,
    length_mm: float = 1.2,
) -> list[TrackSpec]:
    footprint = next((item for item in pcb.footprints if item.reference == component), None)
    if footprint is None:
        return []
    pads = tuple(pad for pad in footprint.pads if pad.net in nets)
    if not pads:
        return []
    centre_x = sum(pad.position.x for pad in pads) / len(pads)
    centre_y = sum(pad.position.y for pad in pads) / len(pads)
    tracks: list[TrackSpec] = []
    for pad in pads:
        dx = pad.position.x - centre_x
        dy = pad.position.y - centre_y
        length = math.hypot(dx, dy)
        if length < 1e-6:
            continue
        end = Point(
            pad.position.x + dx / length * length_mm,
            pad.position.y + dy / length * length_mm,
        )
        tracks.append(
            TrackSpec(
                net=pad.net,
                start=(pad.position.x, pad.position.y),
                end=(end.x, end.y),
                width_mm=min_width_mm,
            )
        )
    return tracks


def snap_dangling_ends(
    board_path: Path,
    output_path: Path,
    max_snap_mm: float = 2.0,
) -> int:
    module = pcbnew()
    board = load_board(board_path)
    tracks = [track for track in board.GetTracks() if track.GetClass() != "PCB_VIA"]
    pads = [pad for footprint in board.GetFootprints() for pad in footprint.Pads()]
    moved = 0
    for _pass in range(2):
        for track in tracks:
            net = track.GetNetname()
            for end_name in ("start", "end"):
                point = track.GetStart() if end_name == "start" else track.GetEnd()
                x, y = point.x / 1e6, point.y / 1e6
                if _endpoint_connected(x, y, net, track, tracks, pads):
                    continue
                target = _nearest_same_net_endpoint(x, y, net, track, tracks, max_snap_mm)
                if target is None:
                    continue
                target_vector = module.VECTOR2I_MM(target[0], target[1])
                if end_name == "start":
                    track.SetStart(target_vector)
                else:
                    track.SetEnd(target_vector)
                moved += 1
    if moved:
        save_board(board, output_path)
    elif board_path != output_path:
        shutil.copy2(board_path, output_path)
    return moved


def _endpoint_connected(
    x: float,
    y: float,
    net: str,
    track: Any,
    tracks: list[Any],
    pads: list[Any],
) -> bool:
    for pad in pads:
        if pad.GetNetname() != net:
            continue
        px, py = pad.GetPosition().x / 1e6, pad.GetPosition().y / 1e6
        radius = max(pad.GetSize().x, pad.GetSize().y) / 2e6
        if math.hypot(px - x, py - y) <= radius + 1e-3:
            return True
    for other in tracks:
        if other is track:
            continue
        if other.GetNetname() != net:
            continue
        start = (other.GetStart().x / 1e6, other.GetStart().y / 1e6)
        end = (other.GetEnd().x / 1e6, other.GetEnd().y / 1e6)
        distance = _point_segment_distance(
            Point(x, y), Point(start[0], start[1]), Point(end[0], end[1])
        )
        if distance <= 1e-2:
            return True
    return False


def _nearest_same_net_endpoint(
    x: float,
    y: float,
    net: str,
    track: Any,
    tracks: list[Any],
    max_snap_mm: float,
) -> tuple[float, float] | None:
    best: tuple[float, float, float] | None = None
    for other in tracks:
        if other is track or other.GetNetname() != net:
            continue
        for point in (other.GetStart(), other.GetEnd()):
            px, py = point.x / 1e6, point.y / 1e6
            distance = math.hypot(px - x, py - y)
            if distance <= 1e-6 or distance > max_snap_mm:
                continue
            if best is None or distance < best[2]:
                best = (px, py, distance)
    return None if best is None else (best[0], best[1])


def author_topology(
    board_path: Path,
    output_path: Path,
    invariants: Invariants,
    min_width_mm: float,
    min_clearance_mm: float,
    edge_clearance_mm: float = EDGE_CLEARANCE_MM,
    tie_component: str | None = None,
    tie_nets: tuple[str, ...] = (),
) -> int:
    spec = guard_ring_spec(invariants)
    if spec is None:
        return 0
    text = board_path.read_text(encoding="utf-8")
    pcb = parse_pcb(text)
    tracks = plan_guard_ring(pcb, spec, min_width_mm, min_clearance_mm, edge_clearance_mm)
    if tie_component is not None:
        tracks.extend(plan_tie_stubs(pcb, tie_component, tie_nets, min_width_mm))
    document = [
        {
            "net": track.net,
            "start": list(track.start),
            "end": list(track.end),
            "width_mm": track.width_mm,
            "layer": track.layer,
        }
        for track in tracks
    ]
    from harness.layout.board import write_tracks

    write_tracks(board_path, document, output_path)
    return len(tracks)


__all__ = [
    "RingSpec",
    "TopologyError",
    "author_topology",
    "guard_ring_spec",
    "plan_guard_ring",
    "plan_tie_stubs",
    "snap_dangling_ends",
]
