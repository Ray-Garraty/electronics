"""Board-agnostic routing-quality metrics.

Single source for copper length, via count, bends, same-net cycles, immediate
reversals and ``detour_ratio`` (plan `docs/plans/pcb-routing-quality.md` §6.2
T-1..T-3, §7.4). The optimizer, the layout report and the G5 report consume this
module and never re-derive the definitions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from harness.gates.pcb import Pcb, Point, Segment, load_pcb

NODE_TOLERANCE_MM = 1e-3
BEND_TOLERANCE_DEG = 5.0
REVERSAL_TOLERANCE_DEG = 5.0
DETOUR_FLAG_RATIO = 1.5

_NodeKey = tuple[int, int]


@dataclass(frozen=True)
class NetMetrics:
    net: str
    length_mm: float
    vias: int
    bends: int
    cycles: int
    reversals: int
    lower_bound_mm: float
    detour_ratio: float


@dataclass(frozen=True)
class RoutingMetrics:
    length_mm: float
    vias: int
    bends: int
    cycles: int
    reversals: int
    detour_ratio: float
    per_net: tuple[NetMetrics, ...] = ()

    @property
    def nets_over_detour_threshold(self) -> tuple[NetMetrics, ...]:
        return tuple(item for item in self.per_net if item.detour_ratio > DETOUR_FLAG_RATIO)


@dataclass(frozen=True)
class _Piece:
    start: _LayerKey
    end: _LayerKey
    length: float


def _key(point: Point) -> _NodeKey:
    return (round(point.x / NODE_TOLERANCE_MM), round(point.y / NODE_TOLERANCE_MM))


def _distance(first: Point, second: Point) -> float:
    return math.hypot(second.x - first.x, second.y - first.y)


def _point_segment_distance(point: Point, start: Point, end: Point) -> float:
    dx = end.x - start.x
    dy = end.y - start.y
    length_squared = dx * dx + dy * dy
    if length_squared == 0.0:
        return _distance(point, start)
    t = ((point.x - start.x) * dx + (point.y - start.y) * dy) / length_squared
    t = max(0.0, min(1.0, t))
    return math.hypot(point.x - (start.x + t * dx), point.y - (start.y + t * dy))


def _segment_parameter(point: Point, start: Point, end: Point) -> float:
    dx = end.x - start.x
    dy = end.y - start.y
    length_squared = dx * dx + dy * dy
    if length_squared == 0.0:
        return 0.0
    return ((point.x - start.x) * dx + (point.y - start.y) * dy) / length_squared


def _rectilinear_mst(points: tuple[Point, ...]) -> float:
    """Sum of Manhattan edges of a minimum spanning tree over the points."""
    if len(points) < 2:
        return 0.0
    nodes = list(points)
    visited = [False] * len(nodes)
    best = [math.inf] * len(nodes)
    best[0] = 0.0
    total = 0.0
    for _ in range(len(nodes)):
        index = next(
            (i for i in range(len(nodes)) if not visited[i] and best[i] < math.inf),
            None,
        )
        if index is None:
            break
        visited[index] = True
        total += best[index]
        for other in range(len(nodes)):
            if visited[other]:
                continue
            candidate = abs(nodes[index].x - nodes[other].x) + abs(nodes[index].y - nodes[other].y)
            if candidate < best[other]:
                best[other] = candidate
    return total


def _unique_positions(points: list[Point]) -> tuple[Point, ...]:
    seen: dict[_NodeKey, Point] = {}
    for point in points:
        seen.setdefault(_key(point), point)
    return tuple(seen[key] for key in sorted(seen))


_LayerKey = tuple[_NodeKey, str]


def _split_segment(
    segment_start: Point,
    segment_end: Point,
    nodes: dict[_LayerKey, Point],
    layer: str,
    start_key: _LayerKey,
    end_key: _LayerKey,
) -> list[_LayerKey]:
    interior = [
        key
        for key, point in nodes.items()
        if key[1] == layer
        and key not in {start_key, end_key}
        and _point_segment_distance(point, segment_start, segment_end) <= NODE_TOLERANCE_MM
        and 0.0 < _segment_parameter(point, segment_start, segment_end) < 1.0
    ]
    interior.sort(key=lambda key: _segment_parameter(nodes[key], segment_start, segment_end))
    return [start_key, *interior, end_key]


def _find(parent: dict[_LayerKey, _LayerKey], key: _LayerKey) -> _LayerKey:
    while parent[key] != key:
        parent[key] = parent[parent[key]]
        key = parent[key]
    return key


@dataclass(frozen=True)
class _LayerTopology:
    bends: int
    cycles: int
    reversals: int


def _layer_nodes(
    segments: tuple[Segment, ...],
    layer: str,
    pad_keys: set[_NodeKey],
    via_keys: set[_NodeKey],
) -> dict[_LayerKey, Point]:
    nodes: dict[_LayerKey, Point] = {}
    for segment in segments:
        nodes.setdefault((_key(segment.start), layer), segment.start)
        nodes.setdefault((_key(segment.end), layer), segment.end)
    extra = {*pad_keys, *via_keys}
    for point_key in extra:
        point = Point(point_key[0] * NODE_TOLERANCE_MM, point_key[1] * NODE_TOLERANCE_MM)
        nodes.setdefault((point_key, layer), point)
    return nodes


def _layer_pieces(
    segments: tuple[Segment, ...],
    layer: str,
    nodes: dict[_LayerKey, Point],
) -> list[_Piece]:
    pieces: list[_Piece] = []
    for segment in segments:
        start_key = (_key(segment.start), layer)
        end_key = (_key(segment.end), layer)
        if start_key == end_key:
            continue
        ordered = _split_segment(segment.start, segment.end, nodes, layer, start_key, end_key)
        for first, second in pairwise(ordered):
            pieces.append(_Piece(first, second, _distance(nodes[first], nodes[second])))
    return pieces


def _count_cycles(pieces: list[_Piece], nodes: dict[_LayerKey, Point]) -> int:
    parent = {key: key for key in nodes}
    cycles = 0
    for piece in sorted(pieces, key=lambda item: (item.start, item.end, item.length)):
        first = _find(parent, piece.start)
        second = _find(parent, piece.end)
        if first == second:
            cycles += 1
        else:
            parent[first] = second
    return cycles


def _unit_vector(origin: Point, target: Point) -> Point | None:
    length = _distance(origin, target)
    if length <= NODE_TOLERANCE_MM:
        return None
    return Point((target.x - origin.x) / length, (target.y - origin.y) / length)


def _count_turns(
    pieces: list[_Piece],
    nodes: dict[_LayerKey, Point],
    pad_keys: set[_NodeKey],
    via_keys: set[_NodeKey],
) -> tuple[int, int]:
    incidents: dict[_LayerKey, list[_LayerKey]] = {key: [] for key in nodes}
    for piece in pieces:
        incidents[piece.start].append(piece.end)
        incidents[piece.end].append(piece.start)
    bends = 0
    reversals = 0
    for key in sorted(incidents):
        neighbours = incidents[key]
        if len(neighbours) != 2 or key[0] in via_keys:
            continue
        vectors = [
            vector for other in neighbours if (vector := _unit_vector(nodes[key], nodes[other]))
        ]
        if len(vectors) != 2:
            continue
        dot = vectors[0].x * vectors[1].x + vectors[0].y * vectors[1].y
        dot = max(-1.0, min(1.0, dot))
        if dot > math.cos(math.radians(REVERSAL_TOLERANCE_DEG)):
            reversals += 1
        elif key[0] not in pad_keys and dot > math.cos(math.radians(180.0 - BEND_TOLERANCE_DEG)):
            bends += 1
    return bends, reversals


def _layer_topology(
    segments: tuple[Segment, ...],
    layer: str,
    pad_keys: set[_NodeKey],
    via_keys: set[_NodeKey],
) -> _LayerTopology:
    nodes = _layer_nodes(segments, layer, pad_keys, via_keys)
    pieces = _layer_pieces(segments, layer, nodes)
    bends, reversals = _count_turns(pieces, nodes, pad_keys, via_keys)
    return _LayerTopology(
        bends=bends,
        cycles=_count_cycles(pieces, nodes),
        reversals=reversals,
    )


def _net_metrics(net: str, pcb: Pcb, points: tuple[Point, ...]) -> NetMetrics:
    segments = tuple(segment for segment in pcb.segments if segment.net == net)
    vias = tuple(via for via in pcb.vias if via.net == net)
    by_layer: dict[str, list[Segment]] = {}
    for segment in segments:
        by_layer.setdefault(segment.layer, []).append(segment)
    pad_keys = {_key(point) for point in points}
    via_keys = {_key(via.position) for via in vias}
    bends = 0
    cycles = 0
    reversals = 0
    for layer in sorted(by_layer):
        topology = _layer_topology(tuple(by_layer[layer]), layer, pad_keys, via_keys)
        bends += topology.bends
        cycles += topology.cycles
        reversals += topology.reversals
    length_mm = sum(_distance(segment.start, segment.end) for segment in segments)
    lower_bound = _rectilinear_mst(points)
    detour_ratio = 1.0 if lower_bound <= NODE_TOLERANCE_MM else length_mm / lower_bound
    return NetMetrics(
        net=net,
        length_mm=length_mm,
        vias=len(vias),
        bends=bends,
        cycles=cycles,
        reversals=reversals,
        lower_bound_mm=lower_bound,
        detour_ratio=detour_ratio,
    )


def compute_routing_metrics(pcb: Pcb) -> RoutingMetrics:
    """Compute per-net and total metrics for a parsed board."""
    pad_positions: dict[str, list[Point]] = {}
    for footprint in pcb.footprints:
        for pad in footprint.pads:
            if pad.net:
                pad_positions.setdefault(pad.net, []).append(pad.position)
    via_positions: dict[str, list[Point]] = {}
    for via in pcb.vias:
        if via.net:
            via_positions.setdefault(via.net, []).append(via.position)
    nets = {
        *pad_positions,
        *(segment.net for segment in pcb.segments if segment.net),
        *via_positions,
    }
    per_net: list[NetMetrics] = []
    for net in sorted(nets):
        points = _unique_positions([*pad_positions.get(net, []), *via_positions.get(net, [])])
        per_net.append(_net_metrics(net, pcb, points))
    bounded = [item for item in per_net if item.lower_bound_mm > NODE_TOLERANCE_MM]
    lower_bound = sum(item.lower_bound_mm for item in bounded)
    detour_ratio = (
        sum(item.length_mm for item in bounded) / lower_bound if lower_bound > 0.0 else 1.0
    )
    return RoutingMetrics(
        length_mm=sum(item.length_mm for item in per_net),
        vias=sum(item.vias for item in per_net),
        bends=sum(item.bends for item in per_net),
        cycles=sum(item.cycles for item in per_net),
        reversals=sum(item.reversals for item in per_net),
        detour_ratio=detour_ratio,
        per_net=tuple(per_net),
    )


def routing_metrics(board_root: Path) -> RoutingMetrics:
    """Compute metrics for ``<board_root>/design/board.kicad_pcb``."""
    return compute_routing_metrics(load_pcb(board_root))


def advisory_report_lines(metrics: RoutingMetrics) -> tuple[str, ...]:
    """Markdown lines for the advisory routing-quality section of a report."""
    lines = [
        "## Routing quality (advisory)",
        "",
        "Not a commit gate; hard gates (DRC, G-Parity, invariants) are unchanged.",
        "",
        f"- copper_length_mm: {metrics.length_mm:.3f}",
        f"- vias: {metrics.vias}",
        f"- bends: {metrics.bends}",
        f"- same_net_cycles: {metrics.cycles}",
        f"- immediate_reversals: {metrics.reversals}",
        f"- detour_ratio: {metrics.detour_ratio:.3f} (flag above {DETOUR_FLAG_RATIO:g})",
        "",
        "detour_ratio compares routed copper to the rectilinear MST lower bound over",
        "each net's pad and via points.",
        "",
        "| net | length_mm | vias | bends | cycles | reversals | lower_bound_mm | detour_ratio |",
        "|---|---|---|---|---|---|---|---|",
    ]
    lines.extend(
        f"| {item.net} | {item.length_mm:.3f} | {item.vias} | {item.bends} | "
        f"{item.cycles} | {item.reversals} | {item.lower_bound_mm:.3f} | "
        f"{item.detour_ratio:.3f} |"
        for item in metrics.per_net
    )
    return tuple(lines)


__all__ = [
    "BEND_TOLERANCE_DEG",
    "DETOUR_FLAG_RATIO",
    "NODE_TOLERANCE_MM",
    "REVERSAL_TOLERANCE_DEG",
    "NetMetrics",
    "RoutingMetrics",
    "advisory_report_lines",
    "compute_routing_metrics",
    "routing_metrics",
]
