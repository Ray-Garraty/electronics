from __future__ import annotations

import difflib
import math
import random
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, cast

import yaml

from harness.gates.circuit import CircuitError, load_circuit
from harness.gates.constraints import ConstraintsError, load_constraints
from harness.gates.invariants import InvariantsError, load_invariants
from harness.layout.orientation import Part, is_flippable
from harness.layout.tools import load_board, pcbnew, save_board
from harness.schemas.manifest import PLACEMENT_SCHEMA, ManifestError, validate_document

Image = tuple[float, float, float, float]
Move = tuple[float, float, float]

COHESION_WEIGHT = 0.15
DECOUPLING_WEIGHT = 0.10

# Bend/via-aware surrogate (plan docs/plans/pcb-routing-quality.md Phase Q4).
# The routed objective is vias then copper length; HPWL cannot see either. These
# weights fold a collinear-bend estimate, an inward-escape penalty and the
# layer-conflict (MST-crossing) count into the placement cost in millimetre
# units. Vias dominate because this process realises them as hand-soldered wire
# links (plan §4.4).
BEND_COST_MM = 0.5
ESCAPE_COST_MM = 0.5
VIA_COST_MM = 4.0
SURROGATE_VERSION = "placement-surrogate-v1"
LAYER_PREFERENCES = ("F", "B")
MAX_CONSTRUCTION_ATTEMPTS = 8
SEARCH_BUDGET = 500
BACKTRACK_BRANCH = 8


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
class HardRule:
    id: str
    source: str
    statement: str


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
class DiversityConfig:
    """Structural search knobs; deterministic for a given (seed, variant) pair.

    ``net_order``/``pad_order`` perturb the order in which the proxy lists pads,
    which changes MST tie-breaking and therefore the surrogate and the greedy
    choice. ``via_cost`` trades copper length against predicted vias.
    ``layer_preference`` breaks equal-cost candidate ties toward a first routing
    layer. The same knobs always reproduce the same placement (plan §6.3 QD-6,
    §6.2 T-8).
    """

    net_order: str = "forward"
    pad_order: str = "forward"
    via_cost: float = VIA_COST_MM
    layer_preference: str = "F"


DEFAULT_DIVERSITY = DiversityConfig()


def diversity_for(variant: int, seed: int) -> DiversityConfig:
    """Derive the diversity knobs for one variant from its seed."""
    if variant == 0:
        return DEFAULT_DIVERSITY
    rng = random.Random((seed * 1_000_003) ^ (variant * 0x9E3779B1))  # noqa: S311
    return DiversityConfig(
        net_order=rng.choice(("forward", "reverse")),
        pad_order=rng.choice(("forward", "reverse")),
        via_cost=rng.choice((VIA_COST_MM * 0.5, VIA_COST_MM, VIA_COST_MM * 2.0)),
        layer_preference=rng.choice(LAYER_PREFERENCES),
    )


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
    outline_margin: float = 0.0
    hard_rules: tuple[HardRule, ...] = ()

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
    x: float = 0.0
    y: float = 0.0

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
    bends: int = 0
    escapes: float = 0.0
    layer_conflicts: int = 0
    surrogate: float = 0.0
    diversity: DiversityConfig | None = None


@dataclass(frozen=True)
class Score:
    hpwl: float
    cohesion: float
    decoupling: float
    bends: int = 0
    escapes: float = 0.0
    layer_conflicts: int = 0
    surrogate: float = 0.0

    @property
    def total(self) -> float:
        return (
            self.hpwl
            + COHESION_WEIGHT * self.cohesion
            + DECOUPLING_WEIGHT * self.decoupling
            + self.surrogate
        )


def _mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise PlacementError(f"design/placement.yaml: '{label}' must be a mapping")
    return cast(dict[str, Any], value)


def _number(value: object, label: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise PlacementError(f"design/placement.yaml: '{label}' must be a number")
    return float(value)


def _outline_margin(document: dict[str, object]) -> float:
    value = _number(document.get("outline_margin_mm", 0.0), "outline_margin_mm")
    if value < 0:
        raise PlacementError("design/placement.yaml: 'outline_margin_mm' must be >= 0")
    return value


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


def _hard_rules_spec(board_root: Path, document: dict[str, object]) -> tuple[HardRule, ...]:
    values = _strings(document.get("hard_rules", []), "hard_rules")
    if not values:
        return ()
    try:
        invariants = {item.id: item for item in load_invariants(board_root).items}
    except InvariantsError as exc:
        raise PlacementError(f"design/placement.yaml: cannot resolve hard_rules: {exc}") from exc
    rules: list[HardRule] = []
    for invariant_id in values:
        invariant = invariants.get(invariant_id)
        if invariant is None:
            raise PlacementError(
                f"design/placement.yaml: hard_rules references unknown invariant '{invariant_id}'"
            )
        rules.append(
            HardRule(id=invariant_id, source=invariant.ts_clause, statement=invariant.statement)
        )
    return tuple(rules)


def _orientations_block(rotations: Mapping[str, float]) -> list[str]:
    lines = ["orientations:\n"]
    lines.extend(f"  {ref}: {rotations[ref] % 360.0:g}\n" for ref in sorted(rotations))
    return lines


def _replace_orientations(text: str, rotations: Mapping[str, float]) -> str:
    lines = text.splitlines(keepends=True)
    block = _orientations_block(rotations)
    start = next(
        (index for index, line in enumerate(lines) if line.split(":", 1)[0] == "orientations"),
        None,
    )
    if start is None:
        prefix = text if not text or text.endswith("\n") else text + "\n"
        separator = "\n" if prefix and not prefix.endswith("\n\n") else ""
        return prefix + separator + "".join(block)
    end = start + 1
    while end < len(lines) and lines[end][:1] in {" ", "\t"}:
        end += 1
    return "".join(lines[:start] + block + lines[end:])


def apply_orientations(board_root: Path, rotations: Mapping[str, float]) -> str:
    """Replace only the top-level ``orientations:`` block and return a unified diff."""
    path = board_root / "design" / "placement.yaml"
    try:
        original = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PlacementError(f"design/placement.yaml cannot be read: {exc}") from exc
    updated = _replace_orientations(original, rotations)
    try:
        document = cast(object, yaml.safe_load(updated))
    except yaml.YAMLError as exc:
        raise PlacementError(f"design/placement.yaml is invalid YAML after apply: {exc}") from exc
    try:
        validate_document(document, PLACEMENT_SCHEMA, "design/placement.yaml")
    except ManifestError as exc:
        raise PlacementError(str(exc)) from exc
    if updated != original:
        temporary = path.with_name(path.name + ".tmp")
        try:
            temporary.write_text(updated, encoding="utf-8")
            temporary.replace(path)
        except OSError as exc:
            raise PlacementError(f"design/placement.yaml cannot be written: {exc}") from exc
    return "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            updated.splitlines(keepends=True),
            fromfile="a/design/placement.yaml",
            tofile="b/design/placement.yaml",
        )
    )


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
    outline_margin = _outline_margin(document)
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
    hard_rules = _hard_rules_spec(board_root, document)
    return PlacementSpec(
        board_size=(size[0], size[1]),
        outline_margin=outline_margin,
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
        hard_rules=hard_rules,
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
            x=module.ToMM(position.x),
            y=module.ToMM(position.y),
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


def _net_pad_entries(
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    *,
    exclude_nets: frozenset[str],
    diversity: DiversityConfig,
) -> dict[str, list[tuple[str, float, float]]]:
    refs = sorted(placed)
    if diversity.net_order == "reverse":
        refs = list(reversed(refs))
    entries: dict[str, list[tuple[str, float, float]]] = {}
    for ref in refs:
        x, y = placed[ref]
        pads = feet[ref].pads
        ordered = list(reversed(pads)) if diversity.pad_order == "reverse" else list(pads)
        for net, dx, dy in ordered:
            if not net or net in exclude_nets:
                continue
            entries.setdefault(net, []).append((ref, x + dx, y + dy))
    return entries


def _inward(
    ref: str, x: float, y: float, pad_x: float, pad_y: float, feet: dict[str, Foot]
) -> tuple[float, float] | None:
    foot = feet[ref]
    vx = (x + foot.center_x) - pad_x
    vy = (y + foot.center_y) - pad_y
    length = math.hypot(vx, vy)
    if length <= 1e-9:
        return None
    return (vx / length, vy / length)


def _escape_penalty(
    net: str,
    pads: list[tuple[str, float, float]],
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
) -> float:
    penalty = 0.0
    for index, (ref, px, py) in enumerate(pads):
        best: tuple[float, float, float] | None = None
        for other, (_other_ref, ox, oy) in enumerate(pads):
            if other == index:
                continue
            distance = math.hypot(ox - px, oy - py)
            if best is None or distance < best[0]:
                best = (distance, ox, oy)
        if best is None or best[0] <= 1e-9:
            continue
        inward = _inward(ref, *placed[ref], px, py, feet)
        if inward is None:
            continue
        nx = (best[1] - px) / best[0]
        ny = (best[2] - py) / best[0]
        dot = inward[0] * nx + inward[1] * ny
        if dot > 0.5:
            penalty += dot
    return penalty


@dataclass(frozen=True)
class PlacementSurrogate:
    bends: int
    escapes: float
    layer_conflicts: int

    def cost(self, diversity: DiversityConfig) -> float:
        return (
            BEND_COST_MM * self.bends
            + ESCAPE_COST_MM * self.escapes
            + diversity.via_cost * self.layer_conflicts
        )


def _surrogate(
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    *,
    exclude_nets: frozenset[str] = frozenset(),
    diversity: DiversityConfig = DEFAULT_DIVERSITY,
) -> PlacementSurrogate:
    entries = _net_pad_entries(placed, feet, exclude_nets=exclude_nets, diversity=diversity)
    bends = 0
    escapes = 0.0
    edges: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    for net, pads in entries.items():
        points = [(x, y) for _, x, y in pads]
        for start, end in _mst(points):
            if abs(start[0] - end[0]) > 1e-6 and abs(start[1] - end[1]) > 1e-6:
                bends += 1
            edges.append((net, start, end))
        escapes += _escape_penalty(net, pads, placed, feet)
    conflicts = 0
    for index, (net, first_start, first_end) in enumerate(edges):
        for other_net, second_start, second_end in edges[index + 1 :]:
            if net == other_net:
                continue
            if _crosses(first_start, first_end, second_start, second_end):
                conflicts += 1
    return PlacementSurrogate(bends=bends, escapes=round(escapes, 6), layer_conflicts=conflicts)


def placement_surrogate(
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    *,
    exclude_nets: frozenset[str] = frozenset(),
    diversity: DiversityConfig = DEFAULT_DIVERSITY,
) -> PlacementSurrogate:
    """Bend/escape/layer-conflict proxy for a placed board (plan Phase Q4)."""
    return _surrogate(placed, feet, exclude_nets=exclude_nets, diversity=diversity)


def _surrogate_cost(
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    *,
    exclude_nets: frozenset[str] = frozenset(),
    diversity: DiversityConfig = DEFAULT_DIVERSITY,
) -> float:
    return _surrogate(placed, feet, exclude_nets=exclude_nets, diversity=diversity).cost(diversity)


def _total_cost(
    spec: PlacementSpec,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    *,
    exclude_nets: frozenset[str],
    diversity: DiversityConfig,
) -> float:
    return (
        _hpwl(placed, feet, exclude_nets=exclude_nets)
        + COHESION_WEIGHT * _cohesion(spec, placed)
        + DECOUPLING_WEIGHT * _decoupling(placed, feet)
        + _surrogate_cost(placed, feet, exclude_nets=exclude_nets, diversity=diversity)
    )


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
    *,
    board_size: tuple[float, float] | None = None,
    edge_clearance: float = 0.0,
) -> bool:
    image = _image(x, y, feet[ref])
    if not (
        zone[0] <= image[0] and image[2] <= zone[2] and zone[1] <= image[1] and image[3] <= zone[3]
    ):
        return False
    if board_size is not None:
        foot = feet[ref]
        if (
            x + foot.pad_x0 < edge_clearance - 1e-6
            or x + foot.pad_x1 > board_size[0] - edge_clearance + 1e-6
            or y + foot.pad_y0 < edge_clearance - 1e-6
            or y + foot.pad_y1 > board_size[1] - edge_clearance + 1e-6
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


def _refine_shifts(
    spec: PlacementSpec,
    feet: dict[str, Foot],
    placed: dict[str, tuple[float, float]],
    *,
    exclude_nets: frozenset[str],
    diversity: DiversityConfig,
    channel_mm: float,
    anchors: dict[str, Move],
    passes: int = 2,
) -> dict[str, tuple[float, float]]:
    """Small bounded x/y shifts while hard rules stay satisfied.

    Each move is an orthogonal step of one placement grid cell; overlaps, zones,
    mounting holes and edge/ring/tie rules are re-checked by ``_fits`` before a
    move can be considered, so an overlapping placement is never accepted.
    """
    clearance = spec.courtyard_clearance + channel_mm
    group_of = spec.group_of()
    step = spec.grid if spec.grid > 0 else 1.0
    movable = sorted(ref for ref in placed if ref not in anchors)
    rotations = {ref: foot.rotation for ref, foot in feet.items()}
    for _ in range(passes):
        improved = False
        for ref in movable:
            zone = spec.zones[group_of[ref].zone]
            current = placed[ref]
            others = {other: point for other, point in placed.items() if other != ref}
            best = current
            best_cost = _total_cost(
                spec, placed, feet, exclude_nets=exclude_nets, diversity=diversity
            )
            for dx, dy in ((-step, 0.0), (step, 0.0), (0.0, -step), (0.0, step)):
                nx = round(current[0] + dx, 6)
                ny = round(current[1] + dy, 6)
                if not _fits(
                    ref,
                    nx,
                    ny,
                    zone,
                    others,
                    feet,
                    clearance,
                    spec.holes,
                    board_size=spec.board_size,
                    edge_clearance=spec.edge_clearance,
                ):
                    continue
                trial = dict(placed)
                trial[ref] = (nx, ny)
                if validate_placement(spec, trial, feet, anchors, rotations, channel_mm=channel_mm):
                    continue
                cost = _total_cost(
                    spec, trial, feet, exclude_nets=exclude_nets, diversity=diversity
                )
                if cost < best_cost - 1e-9:
                    best_cost = cost
                    best = (nx, ny)
            if best != current:
                placed[ref] = best
                improved = True
        if not improved:
            break
    return placed


def _ref_candidates(
    spec: PlacementSpec,
    ref: str,
    placed: dict[str, tuple[float, float]],
    feet: dict[str, Foot],
    zone: Image,
    clearance: float,
    group: Group,
    exclude_nets: frozenset[str],
) -> list[tuple[float, float, float, float]]:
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
                if not _fits(
                    ref,
                    x,
                    y,
                    zone,
                    placed,
                    trial_feet,
                    clearance,
                    spec.holes,
                    board_size=spec.board_size,
                    edge_clearance=spec.edge_clearance,
                ):
                    continue
                trial = dict(placed)
                trial[ref] = (x, y)
                cost = _hpwl(trial, trial_feet, exclude_nets=exclude_nets)
                centre = _centroid(group, placed)
                if centre is not None:
                    cost += COHESION_WEIGHT * math.hypot(x - centre[0], y - centre[1])
                cost += DECOUPLING_WEIGHT * _decoupling_for(ref, x, y, placed, trial_feet)
                candidates.append((cost, x, y, delta))
    candidates.sort(key=lambda item: item[0])
    return candidates


def _greedy_construct(
    spec: PlacementSpec,
    feet: dict[str, Foot],
    start_placed: dict[str, tuple[float, float]],
    clearance: float,
    order: list[str],
    *,
    exclude_nets: frozenset[str],
    rng: random.Random,
    deterministic: bool,
) -> tuple[dict[str, tuple[float, float]], dict[str, Foot]] | None:
    group_of = spec.group_of()
    placed = dict(start_placed)
    local_feet = dict(feet)
    for ref in order:
        group = group_of[ref]
        candidates = _ref_candidates(
            spec,
            ref,
            placed,
            local_feet,
            spec.zones[group.zone],
            clearance,
            group,
            exclude_nets,
        )
        if not candidates:
            return None
        if deterministic:
            _, x, y, delta = candidates[0]
        else:
            _, x, y, delta = rng.choice(candidates[:6])
        placed[ref] = (x, y)
        foot = local_feet[ref]
        local_feet[ref] = foot if delta == 0.0 else foot.rotated(delta)
    return placed, local_feet


def _bottom_left_construct(
    spec: PlacementSpec,
    feet: dict[str, Foot],
    start_placed: dict[str, tuple[float, float]],
    clearance: float,
    order: list[str],
    *,
    exclude_nets: frozenset[str],
    rng: random.Random,
    randomize: bool,
) -> tuple[dict[str, tuple[float, float]], dict[str, Foot]] | None:
    group_of = spec.group_of()
    budget = [SEARCH_BUDGET]

    def search(
        index: int,
        placed: dict[str, tuple[float, float]],
        local_feet: dict[str, Foot],
    ) -> tuple[dict[str, tuple[float, float]], dict[str, Foot]] | None:
        if index >= len(order):
            return placed, local_feet
        if budget[0] <= 0:
            return None
        ref = order[index]
        group = group_of[ref]
        candidates = _ref_candidates(
            spec,
            ref,
            placed,
            local_feet,
            spec.zones[group.zone],
            clearance,
            group,
            exclude_nets,
        )
        if not candidates:
            return None
        pool = sorted(candidates, key=lambda item: (item[2], item[1]))[:BACKTRACK_BRANCH]
        if randomize and len(pool) > 1:
            offset = rng.randrange(len(pool))
            pool = pool[offset:] + pool[:offset]
        for _, x, y, delta in pool:
            budget[0] -= 1
            if budget[0] < 0:
                return None
            next_placed = dict(placed)
            next_placed[ref] = (x, y)
            next_feet = dict(local_feet)
            foot = local_feet[ref]
            next_feet[ref] = foot if delta == 0.0 else foot.rotated(delta)
            result = search(index + 1, next_placed, next_feet)
            if result is not None:
                return result
        return None

    return search(0, dict(start_placed), dict(feet))


def _construct_attempt(
    spec: PlacementSpec,
    feet: dict[str, Foot],
    anchors: dict[str, Move],
    clearance: float,
    order: list[str],
    *,
    exclude_nets: frozenset[str],
    rng: random.Random,
    deterministic: bool,
    randomize: bool,
) -> tuple[dict[str, tuple[float, float]], dict[str, Foot]] | None:
    """Plan a full placement: HPWL greedy first, bottom-left packed fallback.

    The greedy keeps the original placement intent, but a tight zone can leave a
    later part with no position. The fallback is a bounded bottom-left
    depth-first search: it packs from a corner and backtracks when a part does
    not fit, so a feasible placement is found whenever one exists within the
    node budget. Either path enforces every hard rule; only clean placements
    reach the caller.
    """
    start_placed: dict[str, tuple[float, float]] = {
        ref: (x, y) for ref, (x, y, _) in anchors.items()
    }
    greedy = _greedy_construct(
        spec,
        feet,
        start_placed,
        clearance,
        order,
        exclude_nets=exclude_nets,
        rng=rng,
        deterministic=deterministic,
    )
    if greedy is not None:
        return greedy
    return _bottom_left_construct(
        spec,
        feet,
        start_placed,
        clearance,
        order,
        exclude_nets=exclude_nets,
        rng=rng,
        randomize=randomize,
    )


def place_variant(
    spec: PlacementSpec,
    feet: dict[str, Foot],
    seed: int,
    deterministic: bool,
    *,
    channel_mm: float = 0.0,
    exclude_nets: frozenset[str] = frozenset(),
    diversity: DiversityConfig = DEFAULT_DIVERSITY,
    shifts: bool = True,
) -> dict[str, Move] | None:
    """HPWL greedy (with a packed bottom-left fallback), then local shifts.

    The first attempt is the deterministic HPWL greedy (largest part first); if
    a tight zone leaves a later part without a spot, a bounded bottom-left
    backtracking packer finds a feasible placement. Remaining attempts reshuffle
    the order for structural diversity, reproducibly from ``seed``. Hard rules
    are enforced inside every attempt, so a restart can only change which clean
    placement is found, never accept an overlap.
    """
    base_feet = oriented_feet(spec, feet)
    clearance = spec.courtyard_clearance + channel_mm
    anchors = _pinned(spec, base_feet)
    group_of = spec.group_of()
    for ref in base_feet:
        if ref not in anchors and ref not in group_of:
            raise PlacementError(f"component '{ref}' is not assigned to a placement group")
    order = sorted(
        (ref for ref in base_feet if ref not in anchors),
        key=lambda ref: base_feet[ref].width * base_feet[ref].height,
        reverse=True,
    )
    rng = random.Random(seed)  # noqa: S311  # seeded layout search, not cryptography

    def attempt(
        sequence: list[str], randomize: bool
    ) -> tuple[dict[str, tuple[float, float]], dict[str, Foot]] | None:
        return _construct_attempt(
            spec,
            base_feet,
            anchors,
            clearance,
            sequence,
            exclude_nets=exclude_nets,
            rng=rng,
            deterministic=deterministic,
            randomize=randomize,
        )

    result = attempt(order, randomize=False)
    restart = 1
    while result is None and restart < MAX_CONSTRUCTION_ATTEMPTS:
        sequence = list(order)
        rng.shuffle(sequence)
        result = attempt(sequence, randomize=True)
        restart += 1
    if result is None:
        return None
    placed, local_feet = result
    if shifts:
        placed = _refine_shifts(
            spec,
            local_feet,
            placed,
            exclude_nets=exclude_nets,
            diversity=diversity,
            channel_mm=channel_mm,
            anchors=anchors,
        )
    return {
        ref: (x, y, local_feet[ref].rotation)
        for ref, (x, y) in placed.items()
        if ref not in anchors
    }


def _draw_outline(board: Any, module: Any, spec: PlacementSpec) -> None:
    for drawing in list(board.GetDrawings()):
        if drawing.GetLayer() == module.Edge_Cuts:
            board.RemoveNative(drawing)
    margin = spec.outline_margin
    shape = module.PCB_SHAPE(board)
    shape.SetShape(module.SHAPE_T_RECT)
    shape.SetStart(module.VECTOR2I_MM(-margin, -margin))
    shape.SetEnd(module.VECTOR2I_MM(spec.board_size[0] + margin, spec.board_size[1] + margin))
    shape.SetLayer(module.Edge_Cuts)
    shape.SetWidth(module.FromMM(0.1))
    board.Add(shape)


def redraw_outline(board_path: Path, spec: PlacementSpec, output: Path) -> Path:
    module = pcbnew()
    board = load_board(board_path)
    _draw_outline(board, module, spec)
    save_board(board, output)
    return output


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
    _draw_outline(board, module, spec)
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
        diversity = diversity_for(index, seed)
        moves = place_variant(
            spec,
            feet,
            seed,
            deterministic=index == 0,
            channel_mm=channel_mm,
            exclude_nets=exclude_nets,
            diversity=diversity,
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
        surrogate = _surrogate(
            placed,
            candidate_feet,
            exclude_nets=exclude_nets,
            diversity=diversity,
        )
        variants.append(
            Candidate(
                name=f"v{index}",
                seed=seed,
                moves=moves,
                hpwl=_hpwl(placed, candidate_feet, exclude_nets=exclude_nets),
                crossings=_crossings(placed, candidate_feet, exclude_nets=exclude_nets),
                bends=surrogate.bends,
                escapes=surrogate.escapes,
                layer_conflicts=surrogate.layer_conflicts,
                surrogate=round(surrogate.cost(DEFAULT_DIVERSITY), 6),
                diversity=diversity,
            )
        )
    if not variants:
        raise PlacementError("no hard-clean placement variant was generated")
    return variants


def current_placement_candidate(
    board_root: Path,
    board_path: Path,
    spec: PlacementSpec | None = None,
    name: str = "keep",
) -> Candidate:
    """Return the committed placement as a routing candidate.

    The committed placement is not a generated variant: its legality belongs to
    the promoted design and G5, not to the placement-search hard rules. Routing
    it as a candidate keeps the search from regressing the promoted board.
    """
    spec = spec if spec is not None else load_spec(board_root)
    feet = oriented_feet(spec, load_feet(board_path))
    anchors = _pinned(spec, feet)
    moves = {
        ref: (foot.x, foot.y, foot.rotation) for ref, foot in feet.items() if ref not in anchors
    }
    rotations = {ref: move[2] for ref, move in moves.items()}
    candidate_feet = oriented_feet(spec, feet, rotations)
    placed = {ref: (foot.x, foot.y) for ref, foot in candidate_feet.items()}
    exclude_nets = distribution_nets(board_root, spec)
    surrogate = _surrogate(
        placed, candidate_feet, exclude_nets=exclude_nets, diversity=DEFAULT_DIVERSITY
    )
    return Candidate(
        name=name,
        seed=-1,
        moves=moves,
        hpwl=_hpwl(placed, candidate_feet, exclude_nets=exclude_nets),
        crossings=_crossings(placed, candidate_feet, exclude_nets=exclude_nets),
        bends=surrogate.bends,
        escapes=surrogate.escapes,
        layer_conflicts=surrogate.layer_conflicts,
        surrogate=round(surrogate.cost(DEFAULT_DIVERSITY), 6),
        diversity=DEFAULT_DIVERSITY,
    )


def placement_candidates(
    board_root: Path,
    board_path: Path,
    count: int,
    seed_base: int = 0,
    spec: PlacementSpec | None = None,
) -> list[Candidate]:
    """Return the committed placement followed by generated search variants."""
    spec = spec if spec is not None else load_spec(board_root)
    keep = current_placement_candidate(board_root, board_path, spec)
    return [keep, *generate_variants(board_root, board_path, count, seed_base, spec=spec)]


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
    diversity = candidate.diversity or DEFAULT_DIVERSITY
    surrogate = _surrogate(placed, feet, exclude_nets=exclude_nets, diversity=diversity)
    return Score(
        hpwl=_hpwl(placed, feet, exclude_nets=exclude_nets),
        cohesion=_cohesion(spec, placed),
        decoupling=_decoupling(placed, feet),
        bends=surrogate.bends,
        escapes=surrogate.escapes,
        layer_conflicts=surrogate.layer_conflicts,
        surrogate=round(surrogate.cost(DEFAULT_DIVERSITY), 6),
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
        diversity = candidate.diversity or DEFAULT_DIVERSITY
        rows.append(
            {
                "name": candidate.name,
                "seed": candidate.seed,
                "hpwl": round(score.hpwl, 3),
                "crossings": candidate.crossings,
                "bends": score.bends,
                "escapes": round(score.escapes, 3),
                "layer_conflicts": score.layer_conflicts,
                "via_cost": diversity.via_cost,
                "layer_preference": diversity.layer_preference,
                "net_order": diversity.net_order,
                "pad_order": diversity.pad_order,
                "surrogate": round(score.surrogate, 3),
                "cohesion": round(score.cohesion, 3),
                "decoupling": round(score.decoupling, 3),
                "score": round(score.total, 3),
                "moves": {ref: list(move) for ref, move in sorted(candidate.moves.items())},
            }
        )
    rows.sort(key=lambda row: (cast(float, row["score"]), cast(int, row["crossings"])))
    return rows


__all__ = [
    "BEND_COST_MM",
    "DEFAULT_DIVERSITY",
    "ESCAPE_COST_MM",
    "SURROGATE_VERSION",
    "VIA_COST_MM",
    "Candidate",
    "DiversityConfig",
    "EscalationConfig",
    "Foot",
    "LoopConfig",
    "OrientationSearch",
    "PlacementError",
    "PlacementSpec",
    "PlacementSurrogate",
    "RoutingConfig",
    "Score",
    "apply_orientations",
    "current_placement_candidate",
    "distribution_nets",
    "diversity_for",
    "generate_variants",
    "load_feet",
    "load_spec",
    "oriented_feet",
    "place_variant",
    "placement_candidates",
    "placement_surrogate",
    "prepare_base",
    "ranked_report",
    "routing_channel_mm",
    "score_candidate",
    "search_moves",
    "validate_placement",
]
