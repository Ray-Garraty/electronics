from __future__ import annotations

import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml

from harness.layout.tools import load_board, pcbnew, save_board

Image = tuple[float, float, float, float]
Move = tuple[float, float, float]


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


@dataclass(frozen=True)
class Candidate:
    name: str
    seed: int
    moves: dict[str, Move]
    hpwl: float
    crossings: int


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
    )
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
        )
    return feet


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
    return (x - foot.width / 2, y - foot.height / 2, x + foot.width / 2, y + foot.height / 2)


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
) -> float:
    total = 0.0
    for points in _net_points(placed, feet, extra).values():
        if len(points) < 2:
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


def _crossings(placed: dict[str, tuple[float, float]], feet: dict[str, Foot]) -> int:
    edges: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for points in _net_points(placed, feet).values():
        edges.extend(_mst(points))
    count = 0
    for i in range(len(edges)):
        for j in range(i + 1, len(edges)):
            if _crosses(*edges[i], *edges[j]):
                count += 1
    return count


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
    spec: PlacementSpec,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
) -> list[str]:
    violations: list[str] = []
    refs = sorted(placed)
    for index, first in enumerate(refs):
        for second in refs[index + 1 :]:
            first_image = _image(*placed[first], feet[first])
            second_image = _image(*placed[second], feet[second])
            padded = (
                first_image[0] - spec.courtyard_clearance,
                first_image[1] - spec.courtyard_clearance,
                first_image[2] + spec.courtyard_clearance,
                first_image[3] + spec.courtyard_clearance,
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


def _validate(
    spec: PlacementSpec,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    anchors: dict[str, Move],
) -> list[str]:
    return [
        *_validate_edges_and_zones(spec, placed, feet, anchors),
        *_validate_overlaps(spec, placed, feet),
        *_validate_holes(spec, placed, feet),
        *_validate_ring(spec, placed, feet, anchors),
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


def place_variant(
    spec: PlacementSpec,
    feet: dict[str, Foot],
    seed: int,
    deterministic: bool,
) -> dict[str, Move] | None:
    anchors = _anchors(spec, feet)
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
        candidates: list[tuple[float, float, float]] = []
        for x in _positions(zone[0], zone[2], foot.width / 2, spec.grid):
            for y in _positions(zone[1], zone[3], foot.height / 2, spec.grid):
                if not _fits(ref, x, y, zone, placed, feet, spec.courtyard_clearance, spec.holes):
                    continue
                trial = dict(placed)
                trial[ref] = (x, y)
                cost = _hpwl(trial, feet)
                centre = _centroid(group, placed)
                if centre is not None:
                    cost += 0.15 * math.hypot(x - centre[0], y - centre[1])
                candidates.append((cost, x, y))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        top = candidates[:6]
        _, x, y = top[0] if deterministic else rng.choice(top)
        placed[ref] = (x, y)
    moves = {
        ref: (x, y, feet[ref].rotation) for ref, (x, y) in placed.items() if ref not in anchors
    }
    return moves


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
    feet = load_feet(board_path)
    for ref, (x, y, rotation) in _anchors(spec, feet).items():
        footprint = board.FindFootprintByReference(ref)
        if footprint is None:
            raise PlacementError(f"anchor '{ref}' is not on the board")
        footprint.SetPosition(module.VECTOR2I_MM(x, y))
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
    feet = load_feet(board_path)
    anchors = _anchors(spec, feet)
    variants: list[Candidate] = []
    for index in range(count):
        seed = seed_base + index
        moves = place_variant(spec, feet, seed, deterministic=index == 0)
        if moves is None:
            continue
        placed = {ref: (value[0], value[1]) for ref, value in moves.items()}
        placed.update({ref: (value[0], value[1]) for ref, value in anchors.items()})
        violations = _validate(spec, placed, feet, anchors)
        if violations:
            continue
        variants.append(
            Candidate(
                name=f"v{index}",
                seed=seed,
                moves=moves,
                hpwl=_hpwl(placed, feet),
                crossings=_crossings(placed, feet),
            )
        )
    if not variants:
        raise PlacementError("no hard-clean placement variant was generated")
    return variants


__all__ = [
    "Candidate",
    "Foot",
    "LoopConfig",
    "PlacementError",
    "PlacementSpec",
    "generate_variants",
    "load_feet",
    "load_spec",
    "place_variant",
    "prepare_base",
]
