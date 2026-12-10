from __future__ import annotations

import pytest

from harness.gates.invariants import Invariant, Invariants
from harness.gates.layout import LayoutError, check_layout_invariants
from harness.gates.pcb import Footprint, Pad, Pcb, Point, Segment


def _pad(reference: str, x: float) -> Footprint:
    return Footprint(
        reference=reference,
        lib_id="local:TEST",
        position=Point(x, 0.0),
        pads=(
            Pad(number="1", net="GND", position=Point(x, 0.0), size=(1.0, 1.0), through_hole=False),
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


def _invariant(count: int) -> Invariants:
    return Invariants(
        schema_version=1,
        items=(
            Invariant(
                id="INV-TIE",
                ts_clause="TS §4.3",
                statement="one tie trace",
                phase="layout",
                check="single_ground_tie",
                target={
                    "net": "GND",
                    "from": {"ref": "A1", "pin": "1"},
                    "to": {"ref": "A2", "pin": "1"},
                },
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
