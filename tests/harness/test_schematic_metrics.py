"""L0: advisory drawing metrics in the shared geometry core.

These tests pin the engine-agnostic metric behaviour; the core measures wires,
pins and a bounding box in grid units and never raises on a defect. Board gate
values live in ``tests/harness/test_copperhead_drawing_gate.py``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from harness.render.schematic_metrics import (
    format_metrics_table,
    measure_geometry,
)

Point = tuple[float, float]
Box = tuple[float, float, float, float]
_BBOX: Box = (0.0, 0.0, 100.0, 100.0)


def _measure(
    wires: Mapping[str, Iterable[Sequence[Point]]],
    pins: Iterable[Point] = (),
) -> object:
    return measure_geometry(wires, pins, _BBOX)


def test_straight_net_has_no_bends() -> None:
    metrics = _measure({"A": [[(0, 0), (4, 0)]]})
    assert metrics.bends == 0
    assert metrics.nets[0].straight
    assert metrics.straight_ratio == 1.0


def test_right_angle_corner_counts_one_bend() -> None:
    metrics = _measure({"A": [[(0, 0), (4, 0)], [(4, 0), (4, 3)]]})
    assert metrics.bends == 1
    assert metrics.nets[0].straight is False
    assert metrics.nets[0].segments == 2


def test_tee_junction_is_not_a_bend() -> None:
    metrics = _measure({"A": [[(0, 0), (8, 0)], [(4, 0), (4, 3)]]})
    assert metrics.bends == 0


def test_crossing_wires_of_different_nets_are_counted() -> None:
    metrics = _measure({"A": [[(0, 2), (6, 2)]], "B": [[(3, 0), (3, 4)]]})
    assert metrics.crossings == 1
    assert metrics.bends == 0


def test_collinear_different_nets_are_counted() -> None:
    metrics = _measure({"A": [[(0, 0), (4, 0)]], "B": [[(3, 0), (7, 0)]]})
    assert metrics.collinear_pairs == 1


def test_parallel_nets_kept_apart_are_not_collinear() -> None:
    metrics = _measure({"A": [[(0, 0), (4, 0)]], "B": [[(0, 2), (4, 2)]]})
    assert metrics.collinear_pairs == 0


def test_metrics_table_is_evidence_only() -> None:
    table = format_metrics_table(_measure({"A": [[(0, 0), (6, 0)]]}))
    assert "| bends | 0 |" in table
    assert "| A | 1 | 0 |" in table


def test_split_collinear_wire_pieces_merge_into_one_run() -> None:
    metrics = _measure({"A": [[(0, 0), (2, 0)], [(2, 0), (4, 0)]]})
    assert metrics.segments == 1
    assert metrics.bends == 0
    assert metrics.nets[0].straight


def test_tapped_rail_trunk_counts_only_end_corners_as_bends() -> None:
    metrics = _measure(
        {
            "RAIL": [
                [(0, 0), (2, 0)],
                [(2, 0), (4, 0)],
                [(4, 0), (6, 0)],
                [(0, 0), (0, -1)],
                [(2, 0), (2, -1)],
                [(4, 0), (4, -1)],
                [(6, 0), (6, -1)],
            ]
        }
    )
    assert metrics.bends_of("RAIL") == 2


def test_pin_lead_one_grid_offset_is_not_a_jog_or_short_segment() -> None:
    metrics = _measure(
        {"A": [[(0, 0), (2, 0)], [(2, 0), (2, 1)], [(2, 1), (4, 1)]]},
        pins=((0, 0), (4, 1)),
    )
    assert metrics.jogs == 0
    assert metrics.avoidable_short_segments == 0


def test_label_bridged_collinear_pins_are_not_an_alignment_offset() -> None:
    metrics = _measure(
        {"A": [[(0, 0), (2, 0)], [(4, 0), (6, 0)]]},
        pins=((0, 0), (6, 0)),
    )
    assert metrics.align_offsets == 0


def test_wired_collinear_pins_with_a_bend_are_an_alignment_offset() -> None:
    metrics = _measure(
        {
            "A": [
                [(0, 0), (2, 0)],
                [(2, 0), (2, 1)],
                [(2, 1), (4, 1)],
                [(4, 1), (4, 0)],
            ]
        },
        pins=((0, 0), (4, 0)),
    )
    assert metrics.align_offsets == 1
