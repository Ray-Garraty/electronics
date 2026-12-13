from __future__ import annotations

import math
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.gates.pcb import Pcb, Point, parse_pcb
from harness.layout.metrics import RoutingMetrics, compute_routing_metrics
from harness.layout.tools import load_board, pcbnew, save_board

DEFAULT_BUDGET = 16
ACCEPT_TOLERANCE_MM = 1e-6
NODE_TOLERANCE_MM = 1e-3
COLLINEAR_TOLERANCE = 1e-4


class OptimizeError(Exception):
    """The post-route optimizer cannot run."""


@dataclass(frozen=True)
class OptimizeResult:
    board_path: Path
    accepted: int
    rejected: int
    before: RoutingMetrics
    after: RoutingMetrics


@dataclass(frozen=True)
class _Operation:
    kind: str
    indices: tuple[int, ...]
    value: tuple[float, float] | None = None
    layer: str | None = None

    def key(self) -> tuple[object, ...]:
        return (self.kind, self.indices, self.value, self.layer)


@dataclass(frozen=True)
class _Measure:
    metrics: RoutingMetrics
    segments: int


def _vec_point(vector: Any) -> Point:
    return Point(vector.x / 1e6, vector.y / 1e6)


def _track_start(track: Any) -> Point:
    return _vec_point(track.GetStart())


def _track_end(track: Any) -> Point:
    return _vec_point(track.GetEnd())


def _track_length(track: Any) -> float:
    start = _track_start(track)
    end = _track_end(track)
    return math.hypot(end.x - start.x, end.y - start.y)


def _is_via(track: Any) -> bool:
    return track.GetClass() == "PCB_VIA"


def _key(point: Point) -> tuple[int, int]:
    return (round(point.x / NODE_TOLERANCE_MM), round(point.y / NODE_TOLERANCE_MM))


def _distance(first: Point, second: Point) -> float:
    return math.hypot(second.x - first.x, second.y - first.y)


def _tracks(board: Any) -> list[Any]:
    return list(board.GetTracks())


def _pad_keys(board: Any) -> set[tuple[int, int]]:
    keys: set[tuple[int, int]] = set()
    for footprint in board.GetFootprints():
        for pad in footprint.Pads():
            keys.add(_key(_vec_point(pad.GetPosition())))
    return keys


def _set_point(track: Any, side: str, point: Point) -> None:
    module = pcbnew()
    vector = module.VECTOR2I_MM(point.x, point.y)
    if side == "start":
        track.SetStart(vector)
    else:
        track.SetEnd(vector)


def _outer(track: Any, side: str) -> Point:
    return _track_end(track) if side == "start" else _track_start(track)


def _sides(track: Any) -> tuple[tuple[str, Point], tuple[str, Point]]:
    return (("start", _track_start(track)), ("end", _track_end(track)))


def _canonical(track: Any) -> tuple[object, ...]:
    start = _key(_track_start(track))
    end = _key(_track_end(track))
    return (
        track.GetNetname(),
        track.GetLayer(),
        round(pcbnew().ToMM(track.GetWidth()), 6),
        min(start, end),
        max(start, end),
        _key(_vec_point(track.GetPosition())) if _is_via(track) else (0, 0),
    )


def _junction(first: Any, second: Any) -> tuple[str, str, Point] | None:
    for side_first, point_first in _sides(first):
        for side_second, point_second in _sides(second):
            if _key(point_first) == _key(point_second):
                return side_first, side_second, point_first
    return None


def _same_pair(first: Any, second: Any) -> bool:
    return (
        first.GetNetname() == second.GetNetname()
        and first.GetLayer() == second.GetLayer()
        and abs(pcbnew().ToMM(first.GetWidth()) - pcbnew().ToMM(second.GetWidth())) <= 1e-6
    )


def _project(point: Point, first: Point, second: Point) -> Point:
    dx = second.x - first.x
    dy = second.y - first.y
    length_squared = dx * dx + dy * dy
    if length_squared == 0.0:
        return first
    t = ((point.x - first.x) * dx + (point.y - first.y) * dy) / length_squared
    t = max(0.0, min(1.0, t))
    return Point(first.x + t * dx, first.y + t * dy)


def _find_root(
    parent: dict[tuple[int, int], tuple[int, int]],
    key: tuple[int, int],
) -> tuple[int, int]:
    parent.setdefault(key, key)
    while parent[key] != key:
        parent[key] = parent[parent[key]]
        key = parent[key]
    return key


def _vertex_operations(
    tracks: list[Any],
    key: tuple[int, int],
    incident: list[tuple[int, str]],
) -> list[_Operation]:
    if len(incident) != 2 or incident[0][0] == incident[1][0]:
        return []
    first_index, first_side = incident[0]
    second_index, second_side = incident[1]
    first = tracks[first_index]
    second = tracks[second_index]
    if first.GetNetname() != second.GetNetname() or first.GetLayer() != second.GetLayer():
        return []
    first_outer = _outer(first, first_side)
    second_outer = _outer(second, second_side)
    if _key(first_outer) == _key(second_outer):
        return []
    vertex = Point(key[0] * NODE_TOLERANCE_MM, key[1] * NODE_TOLERANCE_MM)
    total = _track_length(first) + _track_length(second)
    direct = _distance(first_outer, second_outer)
    if direct < total - NODE_TOLERANCE_MM:
        return [_Operation("dogleg", (first_index, second_index))]
    moved = _project(vertex, first_outer, second_outer)
    if _distance(moved, vertex) <= NODE_TOLERANCE_MM:
        return []
    shortened = _distance(first_outer, moved) + _distance(moved, second_outer)
    if shortened < total - NODE_TOLERANCE_MM:
        return [_Operation("slide", (first_index, second_index), value=(moved.x, moved.y))]
    return []


def _cycle_operations(tracks: list[Any]) -> list[_Operation]:
    groups: dict[tuple[str, int], list[tuple[float, int, tuple[int, int], tuple[int, int]]]] = {}
    for index, track in enumerate(tracks):
        if _is_via(track) or _track_length(track) <= NODE_TOLERANCE_MM:
            continue
        group = groups.setdefault((track.GetNetname(), track.GetLayer()), [])
        group.append(
            (_track_length(track), index, _key(_track_start(track)), _key(_track_end(track)))
        )
    operations: list[_Operation] = []
    for edges in groups.values():
        parent: dict[tuple[int, int], tuple[int, int]] = {}
        for _length, index, start, end in sorted(
            edges, key=lambda edge: (edge[0], min(edge[2], edge[3]), max(edge[2], edge[3]))
        ):
            root_start = _find_root(parent, start)
            root_end = _find_root(parent, end)
            if root_start == root_end:
                operations.append(_Operation("cycle", (index,)))
            else:
                parent[root_start] = root_end
    return operations


def _dogleg_operations(
    tracks: list[Any],
    pads: set[tuple[int, int]],
    vias: set[tuple[int, int]],
) -> list[_Operation]:
    endpoints: dict[tuple[int, int], list[tuple[int, str]]] = {}
    for index, track in enumerate(tracks):
        if _is_via(track):
            continue
        for side, point in _sides(track):
            endpoints.setdefault(_key(point), []).append((index, side))
    operations: list[_Operation] = []
    for key in sorted(endpoints):
        if key in pads or key in vias:
            continue
        incident = sorted(endpoints[key], key=lambda item: _canonical(tracks[item[0]]))
        operations.extend(_vertex_operations(tracks, key, incident))
    return operations


def _via_incident(tracks: list[Any], via: Any) -> list[tuple[int, Any]]:
    via_key = _key(_vec_point(via.GetPosition()))
    incident: list[tuple[int, Any]] = []
    for index, track in enumerate(tracks):
        if _is_via(track) or track.GetNetname() != via.GetNetname():
            continue
        if _key(_track_start(track)) == via_key or _key(_track_end(track)) == via_key:
            incident.append((index, track))
    return incident


def _via_relocation(
    via_index: int,
    incident: list[tuple[int, Any]],
    via_key: tuple[int, int],
) -> _Operation | None:
    if len(incident) != 2:
        return None
    (removed_index, removed), (kept_index, kept) = incident
    removed_outer = None
    for _side, point in _sides(removed):
        if _key(point) != via_key:
            removed_outer = point
    kept_outer = None
    for _side, point in _sides(kept):
        if _key(point) != via_key:
            kept_outer = point
    if removed_outer is None or kept_outer is None:
        return None
    old = _track_length(removed) + _track_length(kept)
    new = _distance(kept_outer, removed_outer)
    if new >= old - NODE_TOLERANCE_MM:
        return None
    return _Operation(
        "relocate",
        (via_index, removed_index, kept_index),
        value=(removed_outer.x, removed_outer.y),
    )


def _via_operations(tracks: list[Any]) -> list[_Operation]:
    operations: list[_Operation] = []
    ordered = sorted(
        (item for item in enumerate(tracks) if _is_via(item[1])),
        key=lambda item: _canonical(item[1]),
    )
    for via_index, via in ordered:
        incident = _via_incident(tracks, via)
        if len(incident) != 2:
            continue
        via_key = _key(_vec_point(via.GetPosition()))
        layers = [track.GetLayer() for _, track in incident]
        if set(layers) == {pcbnew().F_Cu, pcbnew().B_Cu}:
            for index, track in incident:
                if track.GetLayer() == pcbnew().B_Cu:
                    operations.append(_Operation("via", (via_index, index), layer="F.Cu"))
                    break
        for first in range(2):
            ordered = incident if first == 0 else list(reversed(incident))
            relocation = _via_relocation(via_index, ordered, via_key)
            if relocation is not None:
                operations.append(relocation)
    return operations


def _drop_operations(tracks: list[Any]) -> list[_Operation]:
    ordered = sorted(enumerate(tracks), key=lambda item: _canonical(item[1]))
    return [
        _Operation("drop", (index,))
        for index, track in ordered
        if not _is_via(track) and _track_length(track) <= NODE_TOLERANCE_MM
    ]


def _dedupe_operations(tracks: list[Any]) -> list[_Operation]:
    operations: list[_Operation] = []
    seen: dict[tuple[object, ...], int] = {}
    for index, track in sorted(enumerate(tracks), key=lambda item: _canonical(item[1])):
        if _is_via(track):
            continue
        signature = (
            track.GetNetname(),
            track.GetLayer(),
            round(pcbnew().ToMM(track.GetWidth()), 6),
            frozenset((_key(_track_start(track)), _key(_track_end(track)))),
        )
        if signature in seen:
            operations.append(_Operation("dedupe", (index,)))
        else:
            seen[signature] = index
    return operations


def _merge_operations(tracks: list[Any]) -> list[_Operation]:
    operations: list[_Operation] = []
    ordered = sorted(enumerate(tracks), key=lambda item: _canonical(item[1]))
    for position, (first_index, first) in enumerate(ordered):
        if _is_via(first):
            continue
        for second_index, second in ordered[position + 1 :]:
            if _is_via(second) or not _same_pair(first, second):
                continue
            junction = _junction(first, second)
            if junction is None:
                continue
            first_side, second_side, vertex = junction
            first_outer = _outer(first, first_side)
            second_outer = _outer(second, second_side)
            if _key(first_outer) == _key(second_outer):
                continue
            first_vector = Point(first_outer.x - vertex.x, first_outer.y - vertex.y)
            second_vector = Point(second_outer.x - vertex.x, second_outer.y - vertex.y)
            cross = first_vector.x * second_vector.y - first_vector.y * second_vector.x
            scale = (_distance(first_outer, vertex) + 1e-12) * (
                _distance(second_outer, vertex) + 1e-12
            )
            if abs(cross) / scale <= COLLINEAR_TOLERANCE:
                operations.append(_Operation("merge", (first_index, second_index)))
    return operations


def _operations(board: Any, pads: set[tuple[int, int]]) -> list[_Operation]:
    tracks = _tracks(board)
    operations = [
        *_drop_operations(tracks),
        *_dedupe_operations(tracks),
        *_merge_operations(tracks),
        *_cycle_operations(tracks),
    ]
    via_points = {_key(_vec_point(track.GetPosition())) for track in tracks if _is_via(track)}
    operations.extend(_dogleg_operations(tracks, pads, via_points))
    operations.extend(_via_operations(tracks))
    return operations


def _apply_merge(board: Any, operation: _Operation, tracks: list[Any]) -> None:
    first_index, second_index = operation.indices
    first = tracks[first_index]
    second = tracks[second_index]
    junction = _junction(first, second)
    if junction is None:
        raise OptimizeError("merge candidates no longer share an endpoint")
    first_side, second_side, _vertex = junction
    first_outer = _outer(first, first_side)
    second_outer = _outer(second, second_side)
    outer_side = "end" if first_side == "start" else "start"
    _set_point(first, first_side, second_outer)
    _set_point(first, outer_side, first_outer)
    board.RemoveNative(second)


def _apply_relocate(board: Any, operation: _Operation, tracks: list[Any]) -> None:
    via_index, removed_index, kept_index = operation.indices
    if operation.value is None:
        raise OptimizeError("relocation is missing its target point")
    via = tracks[via_index]
    kept = tracks[kept_index]
    target = Point(*operation.value)
    via_key = _key(_vec_point(via.GetPosition()))
    for side, point in _sides(kept):
        if _key(point) == via_key:
            _set_point(kept, side, target)
            break
    via.SetPosition(pcbnew().VECTOR2I_MM(target.x, target.y))
    board.RemoveNative(tracks[removed_index])


def _apply(board: Any, operation: _Operation) -> None:
    module = pcbnew()
    tracks = _tracks(board)
    if operation.kind in {"drop", "cycle", "dedupe"}:
        board.RemoveNative(tracks[operation.indices[0]])
        return
    if operation.kind in {"merge", "dogleg"}:
        _apply_merge(board, operation, tracks)
        return
    if operation.kind == "slide":
        first_index, second_index = operation.indices
        first = tracks[first_index]
        second = tracks[second_index]
        junction = _junction(first, second)
        if junction is None or operation.value is None:
            raise OptimizeError("slide candidates no longer share an endpoint")
        first_side, second_side, _vertex = junction
        moved = Point(*operation.value)
        _set_point(first, first_side, moved)
        _set_point(second, second_side, moved)
        return
    if operation.kind == "relocate":
        _apply_relocate(board, operation, tracks)
        return
    if operation.kind == "via":
        via_index, segment_index = operation.indices
        tracks[segment_index].SetLayer(module.F_Cu if operation.layer == "F.Cu" else module.B_Cu)
        board.RemoveNative(tracks[via_index])
        return
    raise OptimizeError(f"unknown optimizer operation '{operation.kind}'")


def _measure(path: Path) -> _Measure:
    pcb: Pcb = parse_pcb(path.read_text(encoding="utf-8"))
    return _Measure(metrics=compute_routing_metrics(pcb), segments=len(pcb.segments))


def _has_cycles(metrics: RoutingMetrics) -> bool:
    return metrics.cycles > 0 or metrics.reversals > 0


def _closer_to_cycle_free(before: RoutingMetrics, after: RoutingMetrics) -> bool:
    if after.reversals > before.reversals or after.cycles > before.cycles:
        return False
    return after.cycles < before.cycles or after.reversals < before.reversals


def _accepts_clean(before: _Measure, after: _Measure) -> bool:
    if after.metrics.vias > before.metrics.vias:
        return False
    if after.metrics.length_mm > before.metrics.length_mm + ACCEPT_TOLERANCE_MM:
        return False
    if after.metrics.vias < before.metrics.vias:
        return True
    if after.metrics.length_mm < before.metrics.length_mm - ACCEPT_TOLERANCE_MM:
        return True
    if after.metrics.bends < before.metrics.bends:
        return True
    return after.segments < before.segments


def _accepts(before: _Measure, after: _Measure) -> bool:
    if _has_cycles(before.metrics):
        return _closer_to_cycle_free(before.metrics, after.metrics)
    if _has_cycles(after.metrics):
        return False
    return _accepts_clean(before, after)


def optimize_board(
    board_path: Path,
    output_path: Path,
    *,
    verify: Callable[[Path], bool],
    budget: int = DEFAULT_BUDGET,
) -> OptimizeResult:
    """Run bounded, deterministic cleanup passes verified by ``verify``."""
    if budget < 0:
        raise OptimizeError("optimizer budget must be >= 0")
    board_path = board_path.resolve()
    output_path = output_path.resolve()
    work = Path(tempfile.mkdtemp(prefix="pcb-optimize-"))
    try:
        current = work / "current.kicad_pcb"
        shutil.copy2(board_path, current)
        before = _measure(current)
        best = before
        accepted = 0
        rejected = 0
        refused: set[tuple[object, ...]] = set()
        while accepted < budget:
            progressed = False
            while True:
                board = load_board(current)
                operations = _operations(board, _pad_keys(board))
                operation = next(
                    (item for item in operations if item.key() not in refused),
                    None,
                )
                if operation is None:
                    break
                candidate = work / f"candidate_{accepted}_{rejected}.kicad_pcb"
                try:
                    _apply(board, operation)
                    save_board(board, candidate)
                    after = _measure(candidate)
                except (OptimizeError, OSError):
                    refused.add(operation.key())
                    rejected += 1
                    continue
                if _accepts(best, after) and verify(candidate):
                    shutil.copy2(candidate, current)
                    best = after
                    accepted += 1
                    refused.clear()
                    progressed = True
                    break
                refused.add(operation.key())
                rejected += 1
            if not progressed:
                break
        output_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(current, output_path)
        return OptimizeResult(
            board_path=output_path,
            accepted=accepted,
            rejected=rejected,
            before=before.metrics,
            after=best.metrics,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)
