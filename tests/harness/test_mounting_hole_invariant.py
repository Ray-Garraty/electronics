from __future__ import annotations

import pytest

from harness.gates.invariants import Invariant, Invariants
from harness.gates.layout import LayoutError, check_layout_invariants
from harness.gates.pcb import Footprint, Pad, Pcb, Point, Segment, Via

INV = Invariant(
    id="INV-022",
    ts_clause="TS §4.1",
    statement="Mounting holes stay clear of parts and copper.",
    phase="layout",
    check="mounting_hole_clearance",
    target={},
    params={"min_clearance_mm": 1.0},
)


def _hole() -> Footprint:
    return Footprint(
        reference="#H1",
        lib_id="MountingHole",
        position=Point(2.0, 2.0),
        pads=(Pad("", "", Point(2.0, 2.0), (3.0, 3.0), True),),
        value="MountingHole",
        bbox=(0.5, 0.5, 3.5, 3.5),
    )


def _pcb(
    part_bbox: tuple[float, float, float, float] = (20.0, 20.0, 21.0, 21.0),
    *,
    pads: tuple[Pad, ...] = (),
    segments: tuple[Segment, ...] = (),
    vias: tuple[Via, ...] = (),
) -> Pcb:
    part = Footprint(
        reference="R1",
        lib_id="R_0603",
        position=Point(0.0, 0.0),
        pads=pads,
        value="10k",
        bbox=part_bbox,
    )
    return Pcb(footprints=(_hole(), part), segments=segments, vias=vias, zones=(), outline=())


def _invariants() -> Invariants:
    return Invariants(schema_version=1, items=(INV,))


def test_clear_of_mounting_hole_passes() -> None:
    assert check_layout_invariants(_invariants(), _pcb()) == 1


def test_overlapping_courtyard_fails() -> None:
    with pytest.raises(LayoutError, match="closer than 1 mm to a mounting hole"):
        check_layout_invariants(_invariants(), _pcb((1.0, 1.0, 3.0, 3.0)))


def test_near_track_fails() -> None:
    segment = Segment(Point(0.0, 4.0), Point(4.0, 4.0), 0.2, "F.Cu", "+5V")
    with pytest.raises(LayoutError, match="track"):
        check_layout_invariants(_invariants(), _pcb(segments=(segment,)))


def test_far_track_passes() -> None:
    segment = Segment(Point(0.0, 6.0), Point(4.0, 6.0), 0.2, "F.Cu", "+5V")
    assert check_layout_invariants(_invariants(), _pcb(segments=(segment,))) == 1


def test_near_pad_fails() -> None:
    pad = Pad("1", "+5V", Point(2.0, 4.0), (1.0, 1.0), False)
    with pytest.raises(LayoutError, match=r"pad R1\.1"):
        check_layout_invariants(_invariants(), _pcb(pads=(pad,)))


def test_near_via_fails() -> None:
    via = Via(Point(2.0, 4.0), 0.8, "+5V")
    with pytest.raises(LayoutError, match="via"):
        check_layout_invariants(_invariants(), _pcb(vias=(via,)))
