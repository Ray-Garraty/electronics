from __future__ import annotations

import pytest

from harness.gates.invariants import Invariant, Invariants
from harness.gates.layout import LayoutError, check_layout_invariants
from harness.gates.pcb import Footprint, Pad, Pcb, Point

INV = Invariant(
    id="INV-022",
    ts_clause="TS §4.1",
    statement="No component courtyard overlaps a mounting hole.",
    phase="layout",
    check="mounting_hole_clearance",
    target={},
    params={"min_clearance_mm": 0.0},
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


def _pcb(part_bbox: tuple[float, float, float, float]) -> Pcb:
    part = Footprint(
        reference="R1",
        lib_id="R_0603",
        position=Point(0.0, 0.0),
        pads=(),
        value="10k",
        bbox=part_bbox,
    )
    return Pcb(footprints=(_hole(), part), segments=(), vias=(), zones=(), outline=())


def test_clear_of_mounting_hole_passes() -> None:
    invariants = Invariants(schema_version=1, items=(INV,))
    assert check_layout_invariants(invariants, _pcb((10.0, 10.0, 11.0, 11.0))) == 1


def test_overlapping_mounting_hole_fails() -> None:
    invariants = Invariants(schema_version=1, items=(INV,))
    with pytest.raises(LayoutError, match="overlapping a mounting hole"):
        check_layout_invariants(invariants, _pcb((1.0, 1.0, 3.0, 3.0)))
