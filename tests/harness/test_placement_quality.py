"""Bend/via-aware placement surrogate tests (plan pcb-routing-quality Phase Q4)."""

from __future__ import annotations

from harness.layout.placement import (
    DEFAULT_DIVERSITY,
    Candidate,
    DiversityConfig,
    Foot,
    Group,
    LoopConfig,
    PlacementSpec,
    diversity_for,
    place_variant,
    placement_surrogate,
    score_candidate,
    validate_placement,
)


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


def _point_foot(ref: str, net: str) -> Foot:
    return Foot(
        ref=ref,
        width=0.2,
        height=0.2,
        rotation=0.0,
        pads=((net, 0.0, 0.0),),
        pad_x0=-0.1,
        pad_x1=0.1,
        pad_y0=-0.1,
        pad_y1=0.1,
    )


def _resistor(net_left: str = "N1", net_right: str = "N2") -> Foot:
    return Foot(
        ref="R1",
        width=4.0,
        height=1.0,
        rotation=0.0,
        pads=((net_left, -2.0, 0.0), (net_right, 2.0, 0.0)),
        pad_x0=-2.5,
        pad_x1=2.5,
        pad_y0=-0.5,
        pad_y1=0.5,
    )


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
        fixed=(("A", (0.0, 5.0, 0.0)), ("B", (10.0, 5.0, 0.0))),
    )


def _flip_feet(rotation: float) -> dict[str, Foot]:
    return {
        "A": _point_foot("A", "N1"),
        "B": _point_foot("B", "N2"),
        "R1": _resistor().rotated(rotation),
    }


def test_surrogate_prefers_c4_class_flip_that_escapes_outward() -> None:
    placed = {"A": (0.0, 5.0), "B": (10.0, 5.0), "R1": (5.0, 5.0)}
    good = placement_surrogate(placed, _flip_feet(0.0))
    flipped = placement_surrogate(placed, _flip_feet(180.0))
    assert good.escapes == 0.0
    assert flipped.escapes > good.escapes
    assert good.cost(DEFAULT_DIVERSITY) < flipped.cost(DEFAULT_DIVERSITY)


def test_surrogate_counts_layer_conflicts_from_crossing_graph() -> None:
    feet = {
        "A": _point_foot("A", "N1"),
        "B": _point_foot("B", "N1"),
        "C": _point_foot("C", "N2"),
        "D": _point_foot("D", "N2"),
    }
    crossing = placement_surrogate(
        {"A": (0.0, 0.0), "B": (10.0, 10.0), "C": (0.0, 10.0), "D": (10.0, 0.0)}, feet
    )
    clear = placement_surrogate(
        {"A": (0.0, 0.0), "B": (10.0, 10.0), "C": (0.0, 10.0), "D": (10.0, 12.0)}, feet
    )
    assert crossing.layer_conflicts == 1
    assert clear.layer_conflicts == 0
    assert crossing.cost(DEFAULT_DIVERSITY) > clear.cost(DEFAULT_DIVERSITY)


def test_higher_via_cost_penalises_conflicts_more() -> None:
    feet = {
        "A": _point_foot("A", "N1"),
        "B": _point_foot("B", "N1"),
        "C": _point_foot("C", "N2"),
        "D": _point_foot("D", "N2"),
    }
    placed = {"A": (0.0, 0.0), "B": (10.0, 10.0), "C": (0.0, 10.0), "D": (10.0, 0.0)}
    surrogate = placement_surrogate(placed, feet)
    cheap = surrogate.cost(DiversityConfig(via_cost=2.0))
    dear = surrogate.cost(DiversityConfig(via_cost=8.0))
    assert dear > cheap


def test_diversity_is_reproducible_from_seed_and_index() -> None:
    assert diversity_for(0, 0) == DEFAULT_DIVERSITY
    assert diversity_for(4, 11) == diversity_for(4, 11)


def test_place_variant_is_deterministic_for_a_seed_and_config() -> None:
    spec = _flip_spec()
    feet = _flip_feet(0.0)
    diversity = diversity_for(3, 3)
    first = place_variant(spec, feet, seed=3, deterministic=False, diversity=diversity)
    second = place_variant(spec, feet, seed=3, deterministic=False, diversity=diversity)
    assert first == second
    assert first is not None


def _two_part_spec() -> PlacementSpec:
    return PlacementSpec(
        board_size=(16.0, 8.0),
        edge_clearance=0.5,
        courtyard_clearance=0.3,
        grid=1.0,
        anchors=(),
        holes=(),
        zones={"all": (2.0, 1.0, 14.0, 7.0)},
        groups=(Group("g", "all", ("R1", "R2")),),
        ring=None,
        tie=None,
        loop=_loop(),
    )


def _two_pin(ref: str, net_a: str, net_b: str) -> Foot:
    return Foot(
        ref=ref,
        width=2.0,
        height=1.0,
        rotation=0.0,
        pads=((net_a, -1.0, 0.0), (net_b, 1.0, 0.0)),
        pad_x0=-1.5,
        pad_x1=1.5,
        pad_y0=-0.5,
        pad_y1=0.5,
    )


def test_local_shifts_never_accept_an_overlap() -> None:
    spec = _two_part_spec()
    feet = {"R1": _two_pin("R1", "N1", "N1"), "R2": _two_pin("R2", "N1", "N1")}
    for seed in range(6):
        moves = place_variant(
            spec,
            feet,
            seed=seed,
            deterministic=seed == 0,
            diversity=diversity_for(seed, seed),
        )
        assert moves is not None
        placed = {ref: (move[0], move[1]) for ref, move in moves.items()}
        assert validate_placement(spec, placed, feet) == []


def test_score_candidate_reports_surrogate_components() -> None:
    spec = _flip_spec()
    feet = _flip_feet(0.0)
    candidate = Candidate(
        name="v0",
        seed=0,
        moves={"R1": (5.0, 5.0, 0.0)},
        hpwl=0.0,
        crossings=0,
    )
    score = score_candidate(spec, feet, candidate)
    assert score.surrogate >= 0.0
    assert score.bends >= 0
    assert score.layer_conflicts >= 0
