"""L5: routability-guarded cleanup of routed wire geometry.

The cleanup only replaces a net when every pin stays connected, so it can
straighten a one-grid step or collapse a redundant overlap without ever
breaking connectivity. These tests pin the transformation and the detection
metrics the SVG gate will use in L6.
"""

from __future__ import annotations

from itertools import pairwise

from diagen.engine import _clean_paths, _merge_runs, _segments
from diagen.geom import Drawing

from harness.render.schematic_metrics import measure_drawing


def _pins(*entries: tuple[tuple[int, int], str]) -> dict[tuple[int, int], tuple[str, str]]:
    return {point: (net, "L") for point, net in entries}


def _edges(*points: tuple[int, int]) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    return list(pairwise(points))


def test_step_is_straightened_to_one_bend() -> None:
    edges = _edges((0, 0), (3, 0), (3, 1), (5, 1))
    cleaned = _clean_paths({"N": edges}, _pins(((0, 0), "N"), ((5, 1), "N")), set(), {})
    assert sorted(_segments(cleaned["N"])) == [((0, 0), (5, 0)), ((5, 0), (5, 1))]


def test_pin_lead_of_one_grid_is_kept() -> None:
    edges = _edges((0, 0), (1, 0))
    cleaned = _clean_paths({"N": edges}, _pins(((0, 0), "N"), ((1, 0), "N")), set(), {})
    assert _segments(cleaned["N"]) == [((0, 0), (1, 0))]


def test_step_is_kept_when_the_new_span_is_blocked() -> None:
    edges = _edges((0, 0), (3, 0), (3, 1), (5, 1))
    foreign = _edges((1, 1), (2, 1)) + _edges((4, 0), (5, 0))
    cleaned = _clean_paths(
        {"N": edges, "X": foreign},
        _pins(((0, 0), "N"), ((5, 1), "N")),
        set(),
        {},
    )
    assert len(_segments(cleaned["N"])) == 3


def test_step_uses_the_other_bend_when_the_first_is_blocked() -> None:
    edges = _edges((0, 0), (3, 0), (3, 1), (5, 1))
    foreign = _edges((4, 0), (5, 0))
    cleaned = _clean_paths(
        {"N": edges, "X": foreign},
        _pins(((0, 0), "N"), ((5, 1), "N")),
        set(),
        {},
    )
    assert sorted(_segments(cleaned["N"])) == [((0, 0), (0, 1)), ((0, 1), (5, 1))]


def test_step_rewrite_may_pass_through_a_same_net_pin() -> None:
    edges = _edges((0, 0), (3, 0), (3, 1), (5, 1))
    pins = _pins(((0, 0), "N"), ((2, 0), "N"), ((5, 1), "N"))
    cleaned = _clean_paths({"N": edges}, pins, {(0, 1)}, {})
    assert sorted(_segments(cleaned["N"])) == [((0, 0), (5, 0)), ((5, 0), (5, 1))]


def test_one_grid_t_stem_is_lengthened_to_two_grids() -> None:
    edges = (
        _edges((2, 0), (6, 0))
        + _edges((3, 0), (3, 1))
        + _edges((3, 1), (1, 1))
        + _edges((1, 1), (1, 5))
        + _edges((1, 5), (2, 5))
    )
    cleaned = _clean_paths(
        {"N": edges},
        _pins(((2, 0), "N"), ((6, 0), "N"), ((2, 5), "N")),
        set(),
        {},
    )
    segments = sorted(_segments(cleaned["N"]))
    assert segments == [
        ((1, 2), (1, 5)),
        ((1, 2), (3, 2)),
        ((1, 5), (2, 5)),
        ((2, 0), (6, 0)),
        ((3, 0), (3, 2)),
    ]


def test_collinear_overlaps_merge_into_one_run() -> None:
    merged = _merge_runs([((0, 0), (3, 0)), ((2, 0), (5, 0))])
    assert merged == [((0, 0), (5, 0))]


def test_metrics_count_a_step_and_a_u_turn() -> None:
    step = Drawing(wires={"A": [[(0, 0), (3, 0)], [(3, 0), (3, 1)], [(3, 1), (5, 1)]]})
    metrics = measure_drawing(step)
    assert metrics.jogs == 1
    assert metrics.u_turns == 0

    u_turn = Drawing(wires={"A": [[(0, 0), (3, 0)], [(3, 0), (3, 1)], [(3, 1), (0, 1)]]})
    assert measure_drawing(u_turn).u_turns == 1


def test_metrics_separate_pin_leads_from_avoidable_short_segments() -> None:
    drawing = Drawing(
        wires={"A": [[(0, 0), (1, 0)]], "B": [[(3, 3), (4, 3)]]},
        pins=((0, 0), (1, 0)),
    )
    metrics = measure_drawing(drawing)
    assert metrics.pin_leads == 1
    assert metrics.avoidable_short_segments == 1


def test_metrics_count_same_net_parallel_overlap() -> None:
    drawing = Drawing(wires={"A": [[(0, 0), (4, 0)], [(2, 0), (6, 0)]]})
    assert measure_drawing(drawing).parallel_overlaps == 1
