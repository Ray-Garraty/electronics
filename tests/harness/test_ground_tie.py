from __future__ import annotations

import pytest

from harness.gates.invariants import Invariant, Invariants
from harness.gates.layout import LayoutError, _segments_intersect, check_layout_invariants
from harness.gates.pcb import Footprint, Pad, Pcb, Point, Segment


def _pad(reference: str, x: float, y: float = 0.0) -> Footprint:
    return Footprint(
        reference=reference,
        lib_id="local:TEST",
        position=Point(x, y),
        pads=(
            Pad(number="1", net="GND", position=Point(x, y), size=(1.0, 1.0), through_hole=False),
        ),
    )


def _segment(x1: float, y1: float, x2: float, y2: float) -> Segment:
    return Segment(
        start=Point(x1, y1),
        end=Point(x2, y2),
        width=0.2,
        layer="F.Cu",
        net="GND",
    )


def _pcb(segments: tuple[Segment, ...]) -> Pcb:
    return Pcb(
        footprints=(_pad("A1", 0.0), _pad("A2", 10.0)),
        segments=segments,
        vias=(),
        zones=(),
        outline=(),
    )


def _invariant(count: int, boundary: dict[str, object] | None = None) -> Invariants:
    target: dict[str, object] = {
        "net": "GND",
        "from": {"ref": "A1", "pin": "1"},
        "to": {"ref": "A2", "pin": "1"},
    }
    if boundary is not None:
        target["boundary"] = boundary
    return Invariants(
        schema_version=1,
        items=(
            Invariant(
                id="INV-TIE",
                ts_clause="TS §4.3",
                statement="one tie trace",
                phase="layout",
                check="single_ground_tie",
                target=target,
                params={"count": count},
            ),
        ),
    )


def test_single_ground_tie_accepts_one_path() -> None:
    pcb = _pcb((_segment(0.0, 0.0, 5.0, 0.0), _segment(5.0, 0.0, 10.0, 0.0)))
    assert check_layout_invariants(_invariant(1), pcb) == 1


def test_single_ground_tie_rejects_parallel_paths() -> None:
    pcb = _pcb(
        (
            _segment(0.0, 0.0, 5.0, 2.0),
            _segment(5.0, 2.0, 10.0, 0.0),
            _segment(0.0, 0.0, 5.0, -2.0),
            _segment(5.0, -2.0, 10.0, 0.0),
        )
    )
    with pytest.raises(LayoutError, match="expected 1 copper trace"):
        check_layout_invariants(_invariant(1), pcb)


def test_single_ground_tie_rejects_disconnected() -> None:
    pcb = _pcb((_segment(0.0, 0.0, 4.0, 0.0), _segment(10.0, 0.0, 10.0, 4.0)))
    with pytest.raises(LayoutError, match="expected 1 copper trace"):
        check_layout_invariants(_invariant(1), pcb)


def test_boundary_accepts_single_crossing_inside_range() -> None:
    pcb = _pcb((_segment(0.0, 0.0, 10.0, 0.0),))
    boundary: dict[str, object] = {"axis": "x", "coordinate": 5.0, "range": [-1.0, 1.0]}
    assert check_layout_invariants(_invariant(1, boundary), pcb) == 1


def test_collinear_separated_segments_do_not_intersect() -> None:
    assert not _segments_intersect(
        Point(0.0, 0.0), Point(4.0, 0.0), Point(6.0, 0.0), Point(10.0, 0.0)
    )
    assert _segments_intersect(Point(0.0, 0.0), Point(6.0, 0.0), Point(4.0, 0.0), Point(10.0, 0.0))


def test_boundary_rejects_two_crossings() -> None:
    pcb = Pcb(
        footprints=(_pad("A1", 0.0, 0.0), _pad("A2", 0.0, 2.0)),
        segments=(
            _segment(0.0, 0.0, 10.0, 0.0),
            _segment(10.0, 0.0, 10.0, 2.0),
            _segment(10.0, 2.0, 0.0, 2.0),
        ),
        vias=(),
        zones=(),
        outline=(),
    )
    boundary: dict[str, object] = {"axis": "x", "coordinate": 5.0, "range": [-1.0, 3.0]}
    with pytest.raises(LayoutError, match="found 2"):
        check_layout_invariants(_invariant(1, boundary), pcb)


def test_boundary_rejects_crossing_outside_range() -> None:
    pcb = _pcb((_segment(0.0, 0.0, 10.0, 0.0),))
    boundary: dict[str, object] = {"axis": "x", "coordinate": 5.0, "range": [5.0, 10.0]}
    with pytest.raises(LayoutError, match="outside range"):
        check_layout_invariants(_invariant(1, boundary), pcb)


def test_boundary_rejects_no_crossing() -> None:
    pcb = Pcb(
        footprints=(_pad("A1", 0.0, 0.0), _pad("A2", 0.0, 10.0)),
        segments=(_segment(0.0, 0.0, 0.0, 10.0),),
        vias=(),
        zones=(),
        outline=(),
    )
    boundary: dict[str, object] = {"axis": "x", "coordinate": 5.0, "range": [-1.0, 1.0]}
    with pytest.raises(LayoutError, match="found 0"):
        check_layout_invariants(_invariant(1, boundary), pcb)
