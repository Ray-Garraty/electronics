from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from harness.layout.placement import (
    Anchor,
    Candidate,
    Foot,
    Group,
    LoopConfig,
    MountingHole,
    OrientationSearch,
    PlacementError,
    PlacementSpec,
    Ring,
    Tie,
    distribution_nets,
    generate_variants,
    load_feet,
    load_spec,
    oriented_feet,
    place_variant,
    ranked_report,
    routing_channel_mm,
    score_candidate,
    search_moves,
    validate_placement,
)

REPO_ROOT = Path(__file__).parents[2]
FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"


def _loop() -> LoopConfig:
    return LoopConfig(
        max_variants=1,
        attempts_per_variant=1,
        passes=(5,),
        selections=("sequential",),
        max_runtime_s=60.0,
        threads=1,
        seed_base=0,
        allow_vias=False,
        allow_bcu=False,
        allow_jumpers=False,
    )


def _foot(ref: str, width: float, height: float, pads: int = 1, rotation: float = 0.0) -> Foot:
    return Foot(
        ref=ref,
        width=width,
        height=height,
        rotation=rotation,
        pads=tuple((f"N{index}", 0.0, 0.0) for index in range(pads)),
        pad_x0=-width / 2,
        pad_x1=width / 2,
        pad_y0=-height / 2,
        pad_y1=height / 2,
    )


def _feet() -> dict[str, Foot]:
    return {
        "A": _foot("A", 2.0, 2.0),
        "R1": _foot("R1", 2.0, 2.0, pads=2),
        "R2": _foot("R2", 2.0, 2.0, pads=2),
        "R3": _foot("R3", 2.0, 2.0),
        "T": _foot("T", 1.0, 1.0, pads=2),
    }


def _spec(
    anchors: tuple[Anchor, ...] | None = None,
    ring: Ring | None = None,
) -> PlacementSpec:
    return PlacementSpec(
        board_size=(20.0, 20.0),
        edge_clearance=0.5,
        courtyard_clearance=0.3,
        grid=1.0,
        anchors=anchors if anchors is not None else (Anchor("A", "left", 0.5),),
        holes=(MountingHole(5.0, 5.0, 1.0),),
        zones={
            "left": (1.0, 1.0, 9.0, 19.0),
            "right": (11.0, 1.0, 19.0, 19.0),
            "tieband": (9.0, 1.0, 11.0, 19.0),
        },
        groups=(
            Group("g1", "left", ("R1", "R2")),
            Group("g2", "right", ("R3",)),
            Group("tie", "tieband", ("T",)),
        ),
        ring=ring if ring is not None else Ring("left", frozenset({"R1", "R2"}), 0.2),
        tie=Tie("T", ("AGND", "DGND")),
        loop=_loop(),
    )


def _placed() -> dict[str, tuple[float, float]]:
    return {
        "A": (1.5, 10.0),
        "R1": (4.0, 10.0),
        "R2": (7.0, 10.0),
        "R3": (15.0, 10.0),
        "T": (10.0, 10.0),
    }


def test_valid_placement_has_no_violations() -> None:
    assert validate_placement(_spec(), _placed(), _feet()) == []


def test_pad_edge_clearance_is_hard() -> None:
    placed = dict(_placed())
    placed["R3"] = (0.2, 10.0)
    violations = validate_placement(_spec(), placed, _feet())
    assert any("edge clearance" in item for item in violations)


def test_zone_membership_is_hard() -> None:
    placed = dict(_placed())
    placed["R3"] = (5.0, 10.0)
    violations = validate_placement(_spec(), placed, _feet())
    assert any("outside zone 'right'" in item for item in violations)


def test_courtyard_clearance_is_hard() -> None:
    placed = dict(_placed())
    placed["R2"] = (4.0, 10.0)
    violations = validate_placement(_spec(), placed, _feet())
    assert any("courtyard overlap" in item for item in violations)


def test_mounting_hole_keepout_is_hard() -> None:
    placed = dict(_placed())
    placed["R1"] = (5.0, 5.0)
    violations = validate_placement(_spec(), placed, _feet())
    assert any("mounting-hole keepout" in item for item in violations)


def test_ring_corridor_is_reserved() -> None:
    placed = dict(_placed())
    placed["R3"] = (4.0, 10.0)
    violations = validate_placement(_spec(), placed, _feet())
    assert any("outside ring allowed set" in item for item in violations)


def test_single_tie_point_boundary_is_reserved() -> None:
    placed = dict(_placed())
    placed["R1"] = (10.0, 10.0)
    violations = validate_placement(_spec(), placed, _feet())
    assert any("single tie-point boundary" in item for item in violations)


def test_missing_anchor_fails_closed() -> None:
    feet = _feet()
    del feet["A"]
    with pytest.raises(PlacementError):
        place_variant(_spec(), feet, seed=0, deterministic=True)


def test_unsupported_anchor_edge_fails_closed() -> None:
    spec = _spec(anchors=(Anchor("A", "top", 0.5),))
    with pytest.raises(PlacementError):
        place_variant(spec, _feet(), seed=0, deterministic=True)


def test_place_variant_returns_none_when_infeasible() -> None:
    spec = _spec()
    spec = replace(
        spec,
        zones={
            "left": (1.0, 1.0, 2.0, 2.0),
            "right": (1.0, 1.0, 2.0, 2.0),
            "tieband": (1.0, 1.0, 2.0, 2.0),
        },
    )
    assert place_variant(spec, _feet(), seed=0, deterministic=True) is None


def test_seeded_variant_is_reproducible() -> None:
    first = place_variant(_spec(), _feet(), seed=3, deterministic=False)
    second = place_variant(_spec(), _feet(), seed=3, deterministic=False)
    assert first == second
    assert first is not None


def test_place_variant_honours_orientations() -> None:
    spec = replace(_spec(), orientations=(("R1", 180.0),))
    moves = place_variant(spec, _feet(), seed=0, deterministic=True)
    assert moves is not None
    assert moves["R1"][2] == 180.0


def _asymmetric_foot(rotation: float = 0.0) -> Foot:
    return Foot(
        ref="R1",
        width=4.0,
        height=2.0,
        rotation=rotation,
        pads=(("A", -1.5, 0.0), ("B", 1.5, 0.0)),
        pad_x0=-2.0,
        pad_x1=2.0,
        pad_y0=-1.0,
        pad_y1=1.0,
        center_x=0.5,
        center_y=0.0,
    )


def _narrow_spec(orientation: float | None) -> PlacementSpec:
    return PlacementSpec(
        board_size=(20.0, 20.0),
        edge_clearance=0.5,
        courtyard_clearance=0.3,
        grid=1.0,
        anchors=(),
        holes=(),
        zones={"narrow": (0.0, 0.0, 3.0, 10.0)},
        groups=(Group("g", "narrow", ("R1",)),),
        ring=None,
        tie=None,
        loop=_loop(),
        orientations=(("R1", orientation),) if orientation is not None else (),
    )


def test_foot_rotated_swaps_axes_and_offsets() -> None:
    rotated = _asymmetric_foot().rotated(90.0)
    assert rotated.rotation == 90.0
    assert (rotated.width, rotated.height) == (2.0, 4.0)
    assert rotated.pads == (("A", 0.0, 1.5), ("B", 0.0, -1.5))
    assert (rotated.pad_x0, rotated.pad_x1) == (-1.0, 1.0)
    assert (rotated.pad_y0, rotated.pad_y1) == (-2.0, 2.0)
    assert (rotated.center_x, rotated.center_y) == (0.0, -0.5)


def test_foot_rotated_negates_offsets_at_one_eighty() -> None:
    rotated = _asymmetric_foot().rotated(180.0)
    assert rotated.rotation == 180.0
    assert (rotated.width, rotated.height) == (4.0, 2.0)
    assert rotated.pads == (("A", 1.5, 0.0), ("B", -1.5, 0.0))
    assert (rotated.pad_x0, rotated.pad_x1) == (-2.0, 2.0)
    assert (rotated.pad_y0, rotated.pad_y1) == (-1.0, 1.0)
    assert (rotated.center_x, rotated.center_y) == (-0.5, 0.0)


def test_oriented_feet_applies_fixed_rotation() -> None:
    spec = replace(
        _spec(),
        fixed=(("R1", (4.0, 10.0, 90.0)),),
        orientations=(),
    )
    oriented = oriented_feet(spec, {"R1": _asymmetric_foot()})
    assert oriented["R1"].rotation == 90.0
    assert (oriented["R1"].width, oriented["R1"].height) == (2.0, 4.0)


def test_oriented_feet_normalises_rotation_modulo_360() -> None:
    spec = replace(_spec(), orientations=(("R1", 270.0),))
    oriented = oriented_feet(spec, {"R1": _asymmetric_foot(rotation=-90.0)})
    assert oriented["R1"].rotation == 270.0
    assert (oriented["R1"].width, oriented["R1"].height) == (4.0, 2.0)


def test_place_variant_uses_oriented_footprint_geometry() -> None:
    moves = place_variant(
        _narrow_spec(90.0), {"R1": _asymmetric_foot()}, seed=0, deterministic=True
    )
    assert moves is not None
    assert moves["R1"][2] == 90.0


def test_validate_placement_uses_oriented_footprint_geometry() -> None:
    violations = validate_placement(
        _narrow_spec(90.0), {"R1": (1.5, 2.5)}, {"R1": _asymmetric_foot()}
    )
    assert violations == []


def test_validate_placement_honours_candidate_rotations() -> None:
    violations = validate_placement(
        _narrow_spec(None),
        {"R1": (1.5, 2.5)},
        {"R1": _asymmetric_foot()},
        rotations={"R1": 90.0},
    )
    assert violations == []


def _flip_spec() -> PlacementSpec:
    return PlacementSpec(
        board_size=(20.0, 20.0),
        edge_clearance=0.5,
        courtyard_clearance=0.3,
        grid=1.0,
        anchors=(),
        holes=(),
        zones={"all": (0.0, 0.0, 20.0, 20.0)},
        groups=(Group("g", "all", ("R1",)),),
        ring=None,
        tie=None,
        loop=_loop(),
    )


def _flip_feet() -> dict[str, Foot]:
    return {
        "A": Foot("A", 1.0, 1.0, 0.0, (("N1", 0.0, 0.0),), -0.5, 0.5, -0.5, 0.5),
        "B": Foot("B", 1.0, 1.0, 0.0, (("N2", 0.0, 0.0),), -0.5, 0.5, -0.5, 0.5),
        "R1": Foot(
            "R1",
            4.0,
            1.0,
            0.0,
            (("N1", -2.0, 0.0), ("N2", 2.0, 0.0)),
            -2.5,
            2.5,
            -0.5,
            0.5,
        ),
    }


def test_place_variant_flips_symmetric_two_pin_to_shorten_nets() -> None:
    spec = replace(
        _flip_spec(),
        fixed=(("A", (19.0, 10.0, 0.0)), ("B", (1.0, 10.0, 0.0))),
    )
    moves = place_variant(spec, _flip_feet(), seed=0, deterministic=True)
    assert moves is not None
    assert moves["R1"][2] == 180.0


def test_place_variant_does_not_flip_non_flippable_part() -> None:
    feet = _flip_feet()
    feet["R1"] = Foot(
        "R1",
        4.0,
        1.0,
        0.0,
        (("N1", -2.0, 0.0), ("N1", 2.0, 0.0)),
        -2.5,
        2.5,
        -0.5,
        0.5,
    )
    spec = replace(
        _flip_spec(),
        fixed=(("A", (19.0, 10.0, 0.0)), ("B", (1.0, 10.0, 0.0))),
    )
    moves = place_variant(spec, feet, seed=0, deterministic=True)
    assert moves is not None
    assert moves["R1"][2] == 0.0


def _two_part_spec() -> PlacementSpec:
    return PlacementSpec(
        board_size=(20.0, 20.0),
        edge_clearance=0.5,
        courtyard_clearance=0.0,
        grid=1.0,
        anchors=(),
        holes=(),
        zones={"all": (0.0, 0.0, 6.0, 4.0)},
        groups=(Group("g", "all", ("R1", "R2")),),
        ring=None,
        tie=None,
        loop=_loop(),
    )


def test_place_variant_reserves_routing_channel() -> None:
    feet = {"R1": _foot("R1", 2.0, 2.0), "R2": _foot("R2", 2.0, 2.0)}
    assert place_variant(_two_part_spec(), feet, seed=0, deterministic=True) is not None
    assert place_variant(_two_part_spec(), feet, seed=0, deterministic=True, channel_mm=3.0) is None


def test_score_candidate_excludes_distribution_nets() -> None:
    feet = {
        "A": Foot("A", 1.0, 1.0, 0.0, (("GND", 0.0, 0.0), ("SIG", 0.0, 0.0)), -0.5, 0.5, -0.5, 0.5),
        "B": Foot("B", 1.0, 1.0, 0.0, (("GND", 0.0, 0.0),), -0.5, 0.5, -0.5, 0.5),
    }
    spec = replace(_two_part_spec(), zones={"all": (0.0, 0.0, 20.0, 20.0)})
    candidate = Candidate(
        name="v0",
        seed=0,
        moves={"A": (1.0, 1.0, 0.0), "B": (19.0, 19.0, 0.0)},
        hpwl=0.0,
        crossings=0,
    )
    with_rail = score_candidate(spec, feet, candidate)
    without_rail = score_candidate(spec, feet, candidate, exclude_nets=frozenset({"GND"}))
    assert without_rail.hpwl < with_rail.hpwl


def _real_board() -> tuple[Path, Path]:
    specs = sorted((REPO_ROOT / "boards").glob("*/design/placement.yaml"))
    if not specs:
        pytest.skip("no committed placement spec")
    root = specs[0].parents[1]
    board = root / "design" / "board.kicad_pcb"
    if not board.is_file():
        pytest.skip("no committed board")
    return root, board


def test_committed_board_generates_hard_clean_variants() -> None:
    root, board = _real_board()
    spec = load_spec(root)
    feet = load_feet(board)
    channel_mm = routing_channel_mm(root, spec)
    variants = generate_variants(root, board, 8, 0)
    assert variants
    for candidate in variants:
        rotations = {ref: move[2] for ref, move in candidate.moves.items()}
        placed = {ref: (move[0], move[1]) for ref, move in candidate.moves.items()}
        assert (
            validate_placement(
                spec,
                placed,
                feet,
                rotations=rotations,
                channel_mm=channel_mm,
            )
            == []
        ), candidate.name


def test_ranked_report_and_search_moves_agree() -> None:
    root, board = _real_board()
    spec = load_spec(root)
    feet = load_feet(board)
    variants = generate_variants(root, board, 4, 0)
    report = ranked_report(spec, feet, variants, exclude_nets=distribution_nets(root, spec))
    assert len(report) == len(variants)
    scores = [item["score"] for item in report]
    assert scores == sorted(scores)
    moves = search_moves(variants)
    assert set(moves) == {candidate.name for candidate in variants}
    assert all(isinstance(value, list) for value in moves[variants[0].name].values())


def test_infeasible_spec_fails_closed() -> None:
    root, board = _real_board()
    spec = load_spec(root)
    infeasible = replace(spec, zones=dict.fromkeys(spec.zones, (0.0, 0.0, 0.5, 0.5)))
    with pytest.raises(PlacementError):
        generate_variants(root, board, 1, 0, spec=infeasible)


def _write_placement(
    path: Path,
    orientation_search: str = "",
    routing: str = "",
    hard_rules: str = "[]",
) -> None:
    (path / "design").mkdir(parents=True, exist_ok=True)
    (path / "design" / "placement.yaml").write_text(
        "schema_version: 1\n"
        "board_size_mm: [20, 20]\n"
        "edge_clearance_mm: 0.5\n"
        "courtyard_clearance_mm: 0.2\n"
        "grid_mm: 1.0\n"
        f"hard_rules: {hard_rules}\n"
        "anchors: {}\n"
        "mounting_holes: {radius_mm: 1.0, positions: []}\n"
        "zones: {all: [0, 0, 20, 20]}\n"
        "groups: {}\n"
        f"{routing}"
        f"{orientation_search}"
        "loop:\n"
        "  max_variants: 1\n"
        "  attempts_per_variant: 1\n"
        "  passes: [5]\n"
        "  selections: [sequential]\n"
        "  max_runtime_s: 60\n"
        "  threads: 1\n",
        encoding="utf-8",
    )


def _hard_rule_board(tmp_path: Path, hard_rules: str = "[INV-001]") -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    board = root / BOARD
    _write_placement(board, hard_rules=hard_rules)
    return board


def test_load_spec_resolves_hard_rules_from_invariants(tmp_path: Path) -> None:
    board = _hard_rule_board(tmp_path)
    spec = load_spec(board)
    assert [(rule.id, rule.source, rule.statement) for rule in spec.hard_rules] == [
        ("INV-001", "TS §1.1", "AIN0 carries the ADC non-inverting input")
    ]


def test_hard_rule_text_drift_resolves_from_invariants(tmp_path: Path) -> None:
    board = _hard_rule_board(tmp_path)
    path = board / "spec" / "invariants.yaml"
    text = path.read_text(encoding="utf-8").replace(
        "AIN0 carries the ADC non-inverting input", "Drifted invariant wording"
    )
    path.write_text(text, encoding="utf-8")
    spec = load_spec(board)
    assert spec.hard_rules[0].statement == "Drifted invariant wording"


def test_load_spec_rejects_unknown_hard_rule_id(tmp_path: Path) -> None:
    board = _hard_rule_board(tmp_path, hard_rules="[INV-999]")
    with pytest.raises(PlacementError, match="INV-999"):
        load_spec(board)


def test_load_spec_reads_routing(tmp_path: Path) -> None:
    _write_placement(tmp_path, routing="routing: {channel_tracks: 1, exclude_rails: true}\n")
    spec = load_spec(tmp_path)
    assert spec.routing.channel_tracks == 1
    assert spec.routing.exclude_rails is True


def test_load_spec_reads_orientation_search(tmp_path: Path) -> None:
    _write_placement(
        tmp_path,
        "orientation_search: {refs: [U1, U3], step_deg: 90, objective: vias_then_length}\n",
    )
    spec = load_spec(tmp_path)
    assert spec.orientation_search == OrientationSearch(
        refs=("U1", "U3"), step_deg=90.0, objective="vias_then_length"
    )


def test_load_spec_rejects_bad_orientation_step(tmp_path: Path) -> None:
    _write_placement(tmp_path, "orientation_search: {refs: [U1], step_deg: 45}\n")
    with pytest.raises(PlacementError):
        load_spec(tmp_path)


def test_load_spec_rejects_a_document_missing_a_required_schema_key(tmp_path: Path) -> None:
    _write_placement(tmp_path)
    path = tmp_path / "design" / "placement.yaml"
    text = path.read_text(encoding="utf-8").replace("zones: {all: [0, 0, 20, 20]}\n", "")
    path.write_text(text, encoding="utf-8")
    with pytest.raises(PlacementError, match="zones"):
        load_spec(tmp_path)
