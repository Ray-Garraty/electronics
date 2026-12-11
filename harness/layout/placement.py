from __future__ import annotations

import math
import random
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

import yaml

from harness.gates.circuit import CircuitError, load_circuit
from harness.gates.constraints import ConstraintsError, load_constraints
from harness.layout.orientation import Part, is_flippable
from harness.layout.tools import load_board, pcbnew, save_board

Image = tuple[float, float, float, float]
Move = tuple[float, float, float]

COHESION_WEIGHT = 0.15
DECOUPLING_WEIGHT = 0.10


class PlacementError(Exception):
    """The placement spec or board geometry cannot produce a hard-clean variant."""


@dataclass(frozen=True)
class Anchor:
    ref: str
    edge: str
    position: float


@dataclass(frozen=True)
class MountingHole:
    x: float
    y: float
    radius: float


@dataclass(frozen=True)
class Group:
    name: str
    zone: str
    refs: tuple[str, ...]


@dataclass(frozen=True)
class Ring:
    zone: str
    allowed_refs: frozenset[str]
    gap_mm: float


@dataclass(frozen=True)
class Tie:
    component: str
    nets: tuple[str, ...]


@dataclass(frozen=True)
class LoopConfig:
    max_variants: int
    attempts_per_variant: int
    passes: tuple[int, ...]
    selections: tuple[str, ...]
    max_runtime_s: float
    threads: int
    seed_base: int
    allow_vias: bool
    allow_bcu: bool
    allow_jumpers: bool
    max_attempts: int | None = None


@dataclass(frozen=True)
class EscalationConfig:
    max_runtime_s: float
    max_attempts: int
    passes: tuple[int, ...]
    selections: tuple[str, ...]
    report_vias_above: int


@dataclass(frozen=True)
class OrientationSearch:
    refs: tuple[str, ...]
    step_deg: float
    objective: str = "vias_then_length"


@dataclass(frozen=True)
class RoutingConfig:
    channel_tracks: int = 0
    exclude_rails: bool = False


@dataclass(frozen=True)
class PlacementSpec:
    board_size: tuple[float, float]
    edge_clearance: float
    courtyard_clearance: float
    grid: float
    anchors: tuple[Anchor, ...]
    holes: tuple[MountingHole, ...]
    zones: dict[str, Image]
    groups: tuple[Group, ...]
    ring: Ring | None
    tie: Tie | None
    loop: LoopConfig
    escalation: EscalationConfig | None = None
    fixed: tuple[tuple[str, Move], ...] = ()
    orientations: tuple[tuple[str, float], ...] = ()
    orientation_search: OrientationSearch | None = None
    routing: RoutingConfig = RoutingConfig()

    def group_of(self) -> dict[str, Group]:
        return {ref: group for group in self.groups for ref in group.refs}

    def all_refs(self) -> set[str]:
        return {ref for group in self.groups for ref in group.refs}


@dataclass(frozen=True)
class Foot:
    ref: str
    width: float
    height: float
    rotation: float
    pads: tuple[tuple[str, float, float], ...]
    pad_x0: float
    pad_x1: float
    pad_y0: float
    pad_y1: float
    center_x: float = 0.0
    center_y: float = 0.0

    def rotated(self, delta_deg: float) -> Foot:
        """Return this footprint rotated by ``delta_deg`` in the board frame."""
        angle = delta_deg % 360.0
        new_rotation = (self.rotation + delta_deg) % 360.0
        if abs(angle) < 1e-9:
            return replace(self, rotation=new_rotation)

        def turn(x: float, y: float) -> tuple[float, float]:
            if abs(angle) < 1e-9:
                return (x, y)
            if abs(angle - 90.0) < 1e-9:
                return (y, -x)
            if abs(angle - 180.0) < 1e-9:
                return (-x, -y)
            if abs(angle - 270.0) < 1e-9:
                return (-y, x)
            radians = math.radians(angle)
            cosine = math.cos(radians)
            sine = math.sin(radians)
            return (x * cosine + y * sine, -x * sine + y * cosine)

        def turned_box(x0: float, y0: float, x1: float, y1: float) -> Image:
            if not all(math.isfinite(value) for value in (x0, y0, x1, y1)):
                return (x0, y0, x1, y1)
            points = (turn(x0, y0), turn(x1, y0), turn(x1, y1), turn(x0, y1))
            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            return (min(xs), min(ys), max(xs), max(ys))

        pads = tuple((net, *turn(dx, dy)) for net, dx, dy in self.pads)
        pad_box = turned_box(self.pad_x0, self.pad_y0, self.pad_x1, self.pad_y1)
        footprint_box = turned_box(
            self.center_x - self.width / 2,
            self.center_y - self.height / 2,
            self.center_x + self.width / 2,
            self.center_y + self.height / 2,
        )
        return replace(
            self,
            width=footprint_box[2] - footprint_box[0],
            height=footprint_box[3] - footprint_box[1],
            rotation=new_rotation,
            pads=pads,
            pad_x0=pad_box[0],
            pad_x1=pad_box[2],
            pad_y0=pad_box[1],
            pad_y1=pad_box[3],
            center_x=(footprint_box[0] + footprint_box[2]) / 2,
            center_y=(footprint_box[1] + footprint_box[3]) / 2,
        )


@dataclass(frozen=True)
class Candidate:
    name: str
    seed: int
    moves: dict[str, Move]
    hpwl: float
    crossings: int


@dataclass(frozen=True)
class Score:
    hpwl: float
    cohesion: float
    decoupling: float

    @property
    def total(self) -> float:
        return self.hpwl + COHESION_WEIGHT * self.cohesion + DECOUPLING_WEIGHT * self.decoupling


def _mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PlacementError(f"design/placement.yaml: '{label}' must be a mapping")
    return cast(dict[str, Any], value)


def _number(value: object, label: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise PlacementError(f"design/placement.yaml: '{label}' must be a number")
    return float(value)


def _integer(value: object, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise PlacementError(f"design/placement.yaml: '{label}' must be an integer")
    return value


def _string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise PlacementError(f"design/placement.yaml: '{label}' must be a non-empty string")
    return value


def _numbers(value: object, label: str, count: int) -> tuple[float, ...]:
    if not isinstance(value, list):
        raise PlacementError(f"design/placement.yaml: '{label}' must be {count} numbers")
    items = cast(list[object], value)
    if len(items) != count:
        raise PlacementError(f"design/placement.yaml: '{label}' must be {count} numbers")
    numbers: list[float] = [_number(item, f"{label}[]") for item in items]
    return tuple(numbers)


def _strings(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise PlacementError(f"design/placement.yaml: '{label}' must be a list")
    return tuple(_string(item, f"{label}[]") for item in cast(list[object], value))


def _fixed_spec(document: dict[str, object]) -> tuple[tuple[str, Move], ...]:
    if "fixed" not in document:
        return ()
    fixed: list[tuple[str, Move]] = []
    fixed_doc = _mapping(document.get("fixed"), "fixed")
    for ref, entry in fixed_doc.items():
        values = cast(list[object], entry)
        if len(values) not in {2, 3} or not all(
            isinstance(item, int | float) and not isinstance(item, bool) for item in values
        ):
            raise PlacementError(
                f"design/placement.yaml: 'fixed.{ref}' must be [x, y] or [x, y, rotation]"
            )
        rotation = float(cast(int | float, values[2])) if len(values) == 3 else 0.0
        fixed.append(
            (
                ref,
                (
                    float(cast(int | float, values[0])),
                    float(cast(int | float, values[1])),
                    rotation,
                ),
            )
        )
    return tuple(fixed)


def _orientations_spec(document: dict[str, object]) -> tuple[tuple[str, float], ...]:
    if "orientations" not in document:
        return ()
    orientation_doc = _mapping(document.get("orientations"), "orientations")
    items: list[tuple[str, float]] = []
    for ref, value in orientation_doc.items():
        angle = _number(value, f"orientations.{ref}")
        if abs(angle % 90.0) > 1e-6:
            raise PlacementError(
                f"design/placement.yaml: 'orientations.{ref}' must be a multiple of 90"
            )
        items.append((str(ref), angle % 360.0))
    return tuple(sorted(items))


def _orientation_search_spec(document: dict[str, object]) -> OrientationSearch | None:
    if "orientation_search" not in document:
        return None
    search_doc = _mapping(document.get("orientation_search"), "orientation_search")
    step = _number(search_doc.get("step_deg"), "orientation_search.step_deg")
    if abs(step - 90.0) > 1e-6 and abs(step - 180.0) > 1e-6:
        raise PlacementError(
            "design/placement.yaml: 'orientation_search.step_deg' must be 90 or 180"
        )
    objective = _string(
        search_doc.get("objective", "vias_then_length"), "orientation_search.objective"
    )
    if objective not in {"vias_then_length", "length_then_vias"}:
        raise PlacementError(
            "design/placement.yaml: 'orientation_search.objective' must be "
            "'vias_then_length' or 'length_then_vias'"
        )
    refs = _strings(search_doc.get("refs"), "orientation_search.refs")
    return OrientationSearch(refs=refs, step_deg=step, objective=objective)


def _routing_spec(document: dict[str, object]) -> RoutingConfig:
    if "routing" not in document:
        return RoutingConfig()
    routing_doc = _mapping(document.get("routing"), "routing")
    channel_tracks = _integer(routing_doc.get("channel_tracks", 0), "routing.channel_tracks")
    if channel_tracks < 0:
        raise PlacementError("design/placement.yaml: 'routing.channel_tracks' must be >= 0")
    exclude_rails = routing_doc.get("exclude_rails", False)
    if not isinstance(exclude_rails, bool):
        raise PlacementError("design/placement.yaml: 'routing.exclude_rails' must be a boolean")
    return RoutingConfig(channel_tracks=channel_tracks, exclude_rails=exclude_rails)


def load_spec(board_root: Path) -> PlacementSpec:
    path = board_root / "design" / "placement.yaml"
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except OSError as exc:
        raise PlacementError(f"design/placement.yaml cannot be read: {exc}") from exc
    except yaml.YAMLError as exc:
        raise PlacementError(f"design/placement.yaml is invalid YAML: {exc}") from exc
    document = _mapping(raw, "root")
    if _integer(document.get("schema_version"), "schema_version") != 1:
        raise PlacementError("design/placement.yaml: unsupported schema_version")
    size = _numbers(document.get("board_size_mm"), "board_size_mm", 2)
    anchors_doc = _mapping(document.get("anchors"), "anchors")
    anchors = tuple(
        Anchor(
            ref=ref,
            edge=_string(_mapping(record, f"anchors.{ref}").get("edge"), f"anchors.{ref}.edge"),
            position=_number(
                _mapping(record, f"anchors.{ref}").get("position"), f"anchors.{ref}.position"
            ),
        )
        for ref, record in anchors_doc.items()
    )
    holes_doc = _mapping(document.get("mounting_holes"), "mounting_holes")
    radius = _number(holes_doc.get("radius_mm"), "mounting_holes.radius_mm")
    positions = holes_doc.get("positions")
    if not isinstance(positions, list):
        raise PlacementError("design/placement.yaml: 'mounting_holes.positions' must be a list")
    holes = tuple(
        MountingHole(
            x=_numbers(item, "mounting_holes.positions[]", 2)[0],
            y=_numbers(item, "mounting_holes.positions[]", 2)[1],
            radius=radius,
        )
        for item in cast(list[object], positions)
    )
    zones_doc = _mapping(document.get("zones"), "zones")
    zones = {
        name: cast(Image, _numbers(record, f"zones.{name}", 4))
        for name, record in zones_doc.items()
    }
    groups_doc = _mapping(document.get("groups"), "groups")
    groups = tuple(
        Group(
            name=name,
            zone=_string(_mapping(record, f"groups.{name}").get("zone"), f"groups.{name}.zone"),
            refs=_strings(_mapping(record, f"groups.{name}").get("refs"), f"groups.{name}.refs"),
        )
        for name, record in groups_doc.items()
    )
    ring = None
    if "ring" in document:
        ring_doc = _mapping(document.get("ring"), "ring")
        ring = Ring(
            zone=_string(ring_doc.get("zone"), "ring.zone"),
            allowed_refs=frozenset(_strings(ring_doc.get("allowed_refs"), "ring.allowed_refs")),
            gap_mm=_number(ring_doc.get("gap_mm", 0.0), "ring.gap_mm"),
        )
    tie = None
    if "tie" in document:
        tie_doc = _mapping(document.get("tie"), "tie")
        tie = Tie(
            component=_string(tie_doc.get("component"), "tie.component"),
            nets=_strings(tie_doc.get("nets"), "tie.nets"),
        )
    fixed = _fixed_spec(document)
    orientations = _orientations_spec(document)
    loop_doc = _mapping(document.get("loop"), "loop")
    passes = loop_doc.get("passes")
    if not isinstance(passes, list):
        raise PlacementError("design/placement.yaml: 'loop.passes' must be a list")
    selections = _strings(loop_doc.get("selections"), "loop.selections")
    loop = LoopConfig(
        max_variants=_integer(loop_doc.get("max_variants"), "loop.max_variants"),
        attempts_per_variant=_integer(
            loop_doc.get("attempts_per_variant"), "loop.attempts_per_variant"
        ),
        passes=tuple(_integer(item, "loop.passes[]") for item in cast(list[object], passes)),
        selections=selections,
        max_runtime_s=_number(loop_doc.get("max_runtime_s"), "loop.max_runtime_s"),
        threads=_integer(loop_doc.get("threads"), "loop.threads"),
        seed_base=_integer(loop_doc.get("seed_base", 0), "loop.seed_base"),
        allow_vias=bool(loop_doc.get("allow_vias", False)),
        allow_bcu=bool(loop_doc.get("allow_bcu", False)),
        allow_jumpers=bool(loop_doc.get("allow_jumpers", False)),
        max_attempts=(
            _integer(loop_doc.get("max_attempts"), "loop.max_attempts")
            if "max_attempts" in loop_doc
            else None
        ),
    )
    escalation = None
    if "escalation" in document:
        escalation_doc = _mapping(document.get("escalation"), "escalation")
        escalation_passes = escalation_doc.get("passes")
        if not isinstance(escalation_passes, list):
            raise PlacementError("design/placement.yaml: 'escalation.passes' must be a list")
        escalation = EscalationConfig(
            max_runtime_s=_number(escalation_doc.get("max_runtime_s"), "escalation.max_runtime_s"),
            max_attempts=_integer(escalation_doc.get("max_attempts"), "escalation.max_attempts"),
            passes=tuple(
                _integer(item, "escalation.passes[]")
                for item in cast(list[object], escalation_passes)
            ),
            selections=_strings(escalation_doc.get("selections"), "escalation.selections"),
            report_vias_above=_integer(
                escalation_doc.get("report_vias_above"), "escalation.report_vias_above"
            ),
        )
    orientation_search = _orientation_search_spec(document)
    routing = _routing_spec(document)
    return PlacementSpec(
        board_size=(size[0], size[1]),
        edge_clearance=_number(document.get("edge_clearance_mm"), "edge_clearance_mm"),
        courtyard_clearance=_number(
            document.get("courtyard_clearance_mm"), "courtyard_clearance_mm"
        ),
        grid=_number(document.get("grid_mm"), "grid_mm"),
        anchors=anchors,
        holes=holes,
        zones=zones,
        groups=groups,
        ring=ring,
        tie=tie,
        loop=loop,
        escalation=escalation,
        fixed=fixed,
        orientations=orientations,
        orientation_search=orientation_search,
        routing=routing,
    )


def load_feet(board_path: Path) -> dict[str, Foot]:
    module = pcbnew()
    board = load_board(board_path)
    feet: dict[str, Foot] = {}
    for footprint in board.GetFootprints():
        ref = footprint.GetReference()
        if not ref or ref.startswith("#"):
            continue
        position = footprint.GetPosition()
        box = footprint.GetBoundingBox(False, False)
        pads: list[tuple[str, float, float]] = []
        pad_x0 = pad_y0 = math.inf
        pad_x1 = pad_y1 = -math.inf
        for pad in footprint.Pads():
            pad_position = pad.GetPosition()
            pads.append(
                (
                    pad.GetNetname(),
                    module.ToMM(pad_position.x - position.x),
                    module.ToMM(pad_position.y - position.y),
                )
            )
            pad_box = pad.GetBoundingBox()
            x0 = module.ToMM(pad_box.GetX() - position.x)
            y0 = module.ToMM(pad_box.GetY() - position.y)
            pad_x0 = min(pad_x0, x0)
            pad_y0 = min(pad_y0, y0)
            pad_x1 = max(pad_x1, x0 + module.ToMM(pad_box.GetWidth()))
            pad_y1 = max(pad_y1, y0 + module.ToMM(pad_box.GetHeight()))
        feet[ref] = Foot(
            ref=ref,
            width=module.ToMM(box.GetWidth()),
            height=module.ToMM(box.GetHeight()),
            rotation=footprint.GetOrientationDegrees(),
            pads=tuple(pads),
            pad_x0=pad_x0,
            pad_x1=pad_x1,
            pad_y0=pad_y0,
            pad_y1=pad_y1,
            center_x=module.ToMM(box.GetCenter().x - position.x),
            center_y=module.ToMM(box.GetCenter().y - position.y),
        )
    return feet


def _target_orientations(spec: PlacementSpec) -> dict[str, float]:
    targets = {ref: rotation for ref, (_, _, rotation) in spec.fixed}
    targets.update(dict(spec.orientations))
    return targets


def oriented_feet(
    spec: PlacementSpec,
    feet: dict[str, Foot],
    rotations: Mapping[str, float] | None = None,
) -> dict[str, Foot]:
    """Return feet transformed to the orientation the board will actually use."""
    targets = _target_orientations(spec)
    if rotations is not None:
        targets.update(rotations)
    return {
        ref: foot.rotated(targets[ref] - foot.rotation) if ref in targets else foot
        for ref, foot in feet.items()
    }


def routing_channel_mm(board_root: Path, spec: PlacementSpec) -> float:
    """Reserve ``channel_tracks`` routing channels between courtyards."""
    if spec.routing.channel_tracks <= 0:
        return 0.0
    try:
        constraints = load_constraints(board_root, board_root.name)
    except ConstraintsError as exc:
        raise PlacementError(f"placement routing channel cannot be derived: {exc}") from exc
    return spec.routing.channel_tracks * (constraints.min_width_mm + constraints.min_clearance_mm)


def distribution_nets(board_root: Path, spec: PlacementSpec) -> frozenset[str]:
    """Return circuit rails that must not pull HPWL (ground and power)."""
    if not spec.routing.exclude_rails:
        return frozenset()
    try:
        circuit = load_circuit(board_root.parents[1], board_root)
    except CircuitError as exc:
        raise PlacementError(f"placement rail exclusion cannot be derived: {exc}") from exc
    return frozenset(circuit.rails)


def _anchors(spec: PlacementSpec, feet: dict[str, Foot]) -> dict[str, Move]:
    width, height = spec.board_size
    out: dict[str, Move] = {}
    for anchor in spec.anchors:
        foot = feet.get(anchor.ref)
        if foot is None:
            raise PlacementError(f"anchor '{anchor.ref}' is not on the board")
        low = spec.edge_clearance - foot.pad_y0
        high = height - spec.edge_clearance - foot.pad_y1
        y = min(max(anchor.position * height, low), high)
        if anchor.edge == "left":
            x = spec.edge_clearance - foot.pad_x0
        elif anchor.edge == "right":
            x = width - spec.edge_clearance - foot.pad_x1
        else:
            raise PlacementError(f"anchor '{anchor.ref}' has unsupported edge '{anchor.edge}'")
        out[anchor.ref] = (x, y, foot.rotation)
    return out


def _pinned(spec: PlacementSpec, feet: dict[str, Foot]) -> dict[str, Move]:
    pinned = dict(_anchors(spec, feet))
    pinned.update(spec.fixed)
    return pinned


def _rect_circle_gap(image: Image, centre: MountingHole) -> float:
    x0, y0, x1, y1 = image
    dx = max(x0 - centre.x, 0.0, centre.x - x1)
    dy = max(y0 - centre.y, 0.0, centre.y - y1)
    return math.hypot(dx, dy)


def _intersects(first: Image, second: Image) -> bool:
    return (
        first[0] < second[2]
        and second[0] < first[2]
        and first[1] < second[3]
        and second[1] < first[3]
    )


def _image(x: float, y: float, foot: Foot) -> Image:
    return (
        x + foot.center_x - foot.width / 2,
        y + foot.center_y - foot.height / 2,
        x + foot.center_x + foot.width / 2,
        y + foot.center_y + foot.height / 2,
    )


def _net_points(
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    extra: tuple[str, float, float] | None = None,
) -> dict[str, list[tuple[float, float]]]:
    points: dict[str, list[tuple[float, float]]] = {}
    entries = list(placed.items())
    if extra is not None:
        entries.append((extra[0], (extra[1], extra[2])))
    for ref, (x, y) in entries:
        for net, dx, dy in feet[ref].pads:
            if net:
                points.setdefault(net, []).append((x + dx, y + dy))
    return points


def _hpwl(
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    extra: tuple[str, float, float] | None = None,
    *,
    exclude_nets: frozenset[str] = frozenset(),
) -> float:
    total = 0.0
    for net, points in _net_points(placed, feet, extra).items():
        if net in exclude_nets or len(points) < 2:
            continue
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        total += (max(xs) - min(xs)) + (max(ys) - min(ys))
    return total


def _orient(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _crosses(
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
    d: tuple[float, float],
) -> bool:
    first = _orient(a, b, c)
    second = _orient(a, b, d)
    third = _orient(c, d, a)
    fourth = _orient(c, d, b)
    return (first > 1e-6 > second or second > 1e-6 > first) and (
        third > 1e-6 > fourth or fourth > 1e-6 > third
    )


def _mst(
    points: list[tuple[float, float]],
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    if len(points) < 2:
        return []
    remaining = list(range(1, len(points)))
    inside = [0]
    edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
    while remaining:
        best: tuple[float, int, int] | None = None
        for i in inside:
            for j in remaining:
                distance = math.hypot(points[i][0] - points[j][0], points[i][1] - points[j][1])
                if best is None or distance < best[0]:
                    best = (distance, i, j)
        if best is None:
            raise PlacementError("minimum spanning tree could not connect the net")
        _, i, j = best
        edges.append((points[i], points[j]))
        inside.append(j)
        remaining.remove(j)
    return edges


def _crossings(
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    *,
    exclude_nets: frozenset[str] = frozenset(),
) -> int:
    edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for net, points in _net_points(placed, feet).items():
        if net in exclude_nets:
            continue
        edges.extend(_mst(points))
    count = 0
    for i in range(len(edges)):
        for j in range(i + 1, len(edges)):
            if _crosses(*edges[i], *edges[j]):
                count += 1
    return count


def _nets(foot: Foot) -> set[str]:
    return {net for net, _, _ in foot.pads if net}


def _is_ic(foot: Foot) -> bool:
    return len(foot.pads) >= 4


def _decoupling_for(
    ref: str,
    x: float,
    y: float,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
) -> float:
    foot = feet[ref]
    if len(foot.pads) != 2:
        return 0.0
    nets = _nets(foot)
    best = math.inf
    for other, (ox, oy) in placed.items():
        if other == ref or not _is_ic(feet[other]) or not nets & _nets(feet[other]):
            continue
        best = min(best, math.hypot(x - ox, y - oy))
    return 0.0 if best == math.inf else best


def _decoupling(placed: dict[str, tuple[float, float]], feet: dict[str, Foot]) -> float:
    total = 0.0
    for ref, (x, y) in placed.items():
        others = {other: point for other, point in placed.items() if other != ref}
        total += _decoupling_for(ref, x, y, others, feet)
    return total


def _cohesion(spec: PlacementSpec, placed: dict[str, tuple[float, float]]) -> float:
    total = 0.0
    for group in spec.groups:
        members = [placed[ref] for ref in group.refs if ref in placed]
        if len(members) < 2:
            continue
        centre = (
            sum(point[0] for point in members) / len(members),
            sum(point[1] for point in members) / len(members),
        )
        total += sum(math.hypot(point[0] - centre[0], point[1] - centre[1]) for point in members)
    return total


def _centroid(group: Group, placed: dict[str, tuple[float, float]]) -> tuple[float, float] | None:
    members = [placed[ref] for ref in group.refs if ref in placed]
    if not members:
        return None
    return (
        sum(point[0] for point in members) / len(members),
        sum(point[1] for point in members) / len(members),
    )


def _fits(
    ref: str,
    x: float,
    y: float,
    zone: Image,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    clearance: float,
    holes: tuple[MountingHole, ...],
) -> bool:
    image = _image(x, y, feet[ref])
    if not (
        zone[0] <= image[0] and image[2] <= zone[2] and zone[1] <= image[1] and image[3] <= zone[3]
    ):
        return False
    for other, (ox, oy) in placed.items():
        other_image = _image(ox, oy, feet[other])
        if _intersects(
            (
                image[0] - clearance,
                image[1] - clearance,
                image[2] + clearance,
                image[3] + clearance,
            ),
            other_image,
        ):
            return False
    return all(_rect_circle_gap(image, hole) >= hole.radius + clearance for hole in holes)


def _validate_edges_and_zones(
    spec: PlacementSpec,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    anchors: dict[str, Move],
) -> list[str]:
    violations: list[str] = []
    width, height = spec.board_size
    group_of = spec.group_of()
    for ref, (x, y) in placed.items():
        foot = feet[ref]
        if (
            x + foot.pad_x0 < spec.edge_clearance - 1e-6
            or x + foot.pad_x1 > width - spec.edge_clearance + 1e-6
        ):
            violations.append(f"{ref}: pad exceeds x edge clearance")
        if (
            y + foot.pad_y0 < spec.edge_clearance - 1e-6
            or y + foot.pad_y1 > height - spec.edge_clearance + 1e-6
        ):
            violations.append(f"{ref}: pad exceeds y edge clearance")
        if ref in anchors:
            continue
        group = group_of[ref]
        zone = spec.zones[group.zone]
        image = _image(x, y, foot)
        if not (
            zone[0] <= image[0]
            and image[2] <= zone[2]
            and zone[1] <= image[1]
            and image[3] <= zone[3]
        ):
            violations.append(f"{ref}: outside zone '{group.zone}'")
    return violations


def _validate_overlaps(
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    clearance: float,
    base_clearance: float,
    anchors: dict[str, Move],
) -> list[str]:
    violations: list[str] = []
    refs = sorted(placed)
    for index, first in enumerate(refs):
        for second in refs[index + 1 :]:
            pair_clearance = base_clearance if first in anchors and second in anchors else clearance
            first_image = _image(*placed[first], feet[first])
            second_image = _image(*placed[second], feet[second])
            padded = (
                first_image[0] - pair_clearance,
                first_image[1] - pair_clearance,
                first_image[2] + pair_clearance,
                first_image[3] + pair_clearance,
            )
            if _intersects(padded, second_image):
                violations.append(f"{first}/{second}: courtyard overlap")
    return violations


def _validate_holes(
    spec: PlacementSpec,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
) -> list[str]:
    return [
        f"{ref}: intersects mounting-hole keepout"
        for ref, (x, y) in placed.items()
        for hole in spec.holes
        if _rect_circle_gap(_image(x, y, feet[ref]), hole) < hole.radius
    ]


def _validate_ring(
    spec: PlacementSpec,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    anchors: dict[str, Move],
) -> list[str]:
    if spec.ring is None:
        return []
    ring_zone = spec.zones[spec.ring.zone]
    return [
        f"{ref}: outside ring allowed set but inside '{spec.ring.zone}'"
        for ref, (x, y) in placed.items()
        if ref not in spec.ring.allowed_refs
        and ref not in anchors
        and _intersects(_image(x, y, feet[ref]), ring_zone)
    ]


def _validate_tie(
    spec: PlacementSpec,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    anchors: dict[str, Move],
) -> list[str]:
    if spec.tie is None:
        return []
    group = spec.group_of().get(spec.tie.component)
    if group is None:
        return []
    tie_zone = spec.zones[group.zone]
    return [
        f"{ref}: crosses single tie-point boundary"
        for ref, (x, y) in placed.items()
        if ref != spec.tie.component
        and ref not in anchors
        and _intersects(_image(x, y, feet[ref]), tie_zone)
    ]


def validate_placement(
    spec: PlacementSpec,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    anchors: dict[str, Move] | None = None,
    rotations: Mapping[str, float] | None = None,
    *,
    channel_mm: float = 0.0,
) -> list[str]:
    feet = oriented_feet(spec, feet, rotations)
    if anchors is None:
        anchors = _pinned(spec, feet)
    return [
        *_validate_edges_and_zones(spec, placed, feet, anchors),
        *_validate_overlaps(
            placed,
            feet,
            spec.courtyard_clearance + channel_mm,
            spec.courtyard_clearance,
            anchors,
        ),
        *_validate_holes(spec, placed, feet),
        *_validate_ring(spec, placed, feet, anchors),
        *_validate_tie(spec, placed, feet, anchors),
    ]


def _positions(low: float, high: float, half: float, grid: float) -> list[float]:
    start = math.ceil((low + half) / grid) * grid
    end = math.floor((high - half) / grid) * grid
    values: list[float] = []
    value = start
    while value <= end + 1e-9:
        values.append(round(value, 3))
        value += grid
    return values


def _flippable(foot: Foot) -> bool:
    return is_flippable(
        Part(
            ref=foot.ref,
            rotation=foot.rotation,
            pad_nets=tuple(net for net, _, _ in foot.pads),
        )
    )


def place_variant(
    spec: PlacementSpec,
    feet: dict[str, Foot],
    seed: int,
    deterministic: bool,
    *,
    channel_mm: float = 0.0,
    exclude_nets: frozenset[str] = frozenset(),
) -> dict[str, Move] | None:
    feet = oriented_feet(spec, feet)
    clearance = spec.courtyard_clearance + channel_mm
    anchors = _pinned(spec, feet)
    group_of = spec.group_of()
    placed: dict[str, tuple[float, float]] = {ref: (x, y) for ref, (x, y, _) in anchors.items()}
    order = sorted(
        (ref for ref in feet if ref not in anchors),
        key=lambda ref: feet[ref].width * feet[ref].height,
        reverse=True,
    )
    rng = random.Random(seed)  # noqa: S311  # seeded layout search, not cryptography
    for ref in order:
        group = group_of.get(ref)
        if group is None:
            raise PlacementError(f"component '{ref}' is not assigned to a placement group")
        zone = spec.zones[group.zone]
        foot = feet[ref]
        deltas = (0.0, 180.0) if _flippable(foot) else (0.0,)
        candidates: list[tuple[float, float, float, float]] = []
        for delta in deltas:
            trial_foot = foot if delta == 0.0 else foot.rotated(delta)
            trial_feet = dict(feet)
            trial_feet[ref] = trial_foot
            for x in _positions(
                zone[0] - trial_foot.center_x,
                zone[2] - trial_foot.center_x,
                trial_foot.width / 2,
                spec.grid,
            ):
                for y in _positions(
                    zone[1] - trial_foot.center_y,
                    zone[3] - trial_foot.center_y,
                    trial_foot.height / 2,
                    spec.grid,
                ):
                    if not _fits(ref, x, y, zone, placed, trial_feet, clearance, spec.holes):
                        continue
                    trial = dict(placed)
                    trial[ref] = (x, y)
                    cost = _hpwl(trial, trial_feet, exclude_nets=exclude_nets)
                    centre = _centroid(group, placed)
                    if centre is not None:
                        cost += COHESION_WEIGHT * math.hypot(x - centre[0], y - centre[1])
                    cost += DECOUPLING_WEIGHT * _decoupling_for(ref, x, y, placed, trial_feet)
                    candidates.append((cost, x, y, delta))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        top = candidates[:6]
        _, x, y, delta = top[0] if deterministic else rng.choice(top)
        placed[ref] = (x, y)
        feet[ref] = foot if delta == 0.0 else foot.rotated(delta)
    return {ref: (x, y, feet[ref].rotation) for ref, (x, y) in placed.items() if ref not in anchors}


def prepare_base(
    board_root: Path,
    board_path: Path,
    spec: PlacementSpec,
    output: Path,
) -> Path:
    module = pcbnew()
    board = load_board(board_path)
    for track in list(board.GetTracks()):
        board.RemoveNative(track)
    for drawing in list(board.GetDrawings()):
        if drawing.GetLayer() == module.Edge_Cuts:
            board.RemoveNative(drawing)
    shape = module.PCB_SHAPE(board)
    shape.SetShape(module.SHAPE_T_RECT)
    shape.SetStart(module.VECTOR2I_MM(0, 0))
    shape.SetEnd(module.VECTOR2I_MM(*spec.board_size))
    shape.SetLayer(module.Edge_Cuts)
    shape.SetWidth(module.FromMM(0.1))
    board.Add(shape)
    feet = oriented_feet(spec, load_feet(board_path))
    for ref, (x, y, rotation) in _pinned(spec, feet).items():
        footprint = board.FindFootprintByReference(ref)
        if footprint is None:
            raise PlacementError(f"anchor '{ref}' is not on the board")
        footprint.SetPosition(module.VECTOR2I_MM(x, y))
        footprint.SetOrientationDegrees(rotation)
    for ref, rotation in spec.orientations:
        footprint = board.FindFootprintByReference(ref)
        if footprint is None:
            raise PlacementError(f"orientation '{ref}' is not on the board")
        footprint.SetOrientationDegrees(rotation)
    save_board(board, output)
    return output


def generate_variants(
    board_root: Path,
    board_path: Path,
    count: int,
    seed_base: int = 0,
    spec: PlacementSpec | None = None,
) -> list[Candidate]:
    spec = spec if spec is not None else load_spec(board_root)
    feet = oriented_feet(spec, load_feet(board_path))
    anchors = _pinned(spec, feet)
    channel_mm = routing_channel_mm(board_root, spec)
    exclude_nets = distribution_nets(board_root, spec)
    variants: list[Candidate] = []
    for index in range(count):
        seed = seed_base + index
        moves = place_variant(
            spec,
            feet,
            seed,
            deterministic=index == 0,
            channel_mm=channel_mm,
            exclude_nets=exclude_nets,
        )
        if moves is None:
            continue
        rotations = {ref: move[2] for ref, move in moves.items()}
        candidate_feet = oriented_feet(spec, feet, rotations)
        placed = {ref: (value[0], value[1]) for ref, value in moves.items()}
        placed.update({ref: (value[0], value[1]) for ref, value in anchors.items()})
        violations = validate_placement(
            spec,
            placed,
            candidate_feet,
            anchors,
            rotations,
            channel_mm=channel_mm,
        )
        if violations:
            continue
        variants.append(
            Candidate(
                name=f"v{index}",
                seed=seed,
                moves=moves,
                hpwl=_hpwl(placed, candidate_feet, exclude_nets=exclude_nets),
                crossings=_crossings(placed, candidate_feet, exclude_nets=exclude_nets),
            )
        )
    if not variants:
        raise PlacementError("no hard-clean placement variant was generated")
    return variants


def _placed_for(
    spec: PlacementSpec, feet: dict[str, Foot], candidate: Candidate
) -> dict[str, tuple[float, float]]:
    placed = {ref: (move[0], move[1]) for ref, move in candidate.moves.items()}
    placed.update({ref: (move[0], move[1]) for ref, move in _pinned(spec, feet).items()})
    return placed


def score_candidate(
    spec: PlacementSpec,
    feet: dict[str, Foot],
    candidate: Candidate,
    *,
    exclude_nets: frozenset[str] = frozenset(),
) -> Score:
    rotations = {ref: move[2] for ref, move in candidate.moves.items()}
    feet = oriented_feet(spec, feet, rotations)
    placed = _placed_for(spec, feet, candidate)
    return Score(
        hpwl=_hpwl(placed, feet, exclude_nets=exclude_nets),
        cohesion=_cohesion(spec, placed),
        decoupling=_decoupling(placed, feet),
    )


def search_moves(candidates: list[Candidate]) -> dict[str, dict[str, list[float]]]:
    return {
        candidate.name: {ref: list(move) for ref, move in sorted(candidate.moves.items())}
        for candidate in candidates
    }


def ranked_report(
    spec: PlacementSpec,
    feet: dict[str, Foot],
    candidates: list[Candidate],
    *,
    exclude_nets: frozenset[str] = frozenset(),
) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for candidate in candidates:
        score = score_candidate(spec, feet, candidate, exclude_nets=exclude_nets)
        rows.append(
            {
                "name": candidate.name,
                "seed": candidate.seed,
                "hpwl": round(score.hpwl, 3),
                "crossings": candidate.crossings,
                "cohesion": round(score.cohesion, 3),
                "decoupling": round(score.decoupling, 3),
                "score": round(score.total, 3),
                "moves": {ref: list(move) for ref, move in sorted(candidate.moves.items())},
            }
        )
    rows.sort(key=lambda row: (cast(float, row["score"]), cast(int, row["crossings"])))
    return rows


__all__ = [
    "Candidate",
    "EscalationConfig",
    "Foot",
    "LoopConfig",
    "OrientationSearch",
    "PlacementError",
    "PlacementSpec",
    "RoutingConfig",
    "Score",
    "distribution_nets",
    "generate_variants",
    "load_feet",
    "load_spec",
    "oriented_feet",
    "place_variant",
    "prepare_base",
    "ranked_report",
    "routing_channel_mm",
    "score_candidate",
    "search_moves",
    "validate_placement",
]
