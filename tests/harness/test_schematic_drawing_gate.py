"""L6: hard drawing-geometry gates on the shared metric core.

The operator fixed BEND-01 at 2 with no exceptions. These tests pin each gate's
failure mode and the committed board's configured exceptions.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

import pytest
import yaml

from harness.gates.schematic_drawing import (
    SchematicDrawingError,
    check_drawing_metrics,
    measure_schematic,
)
from harness.render.schematic_metrics import measure_geometry

REPO = Path(__file__).parents[2]
DESIGN = REPO / "boards" / "ph_orp_ise" / "design"
Point = tuple[float, float]
Box = tuple[float, float, float, float]
_BBOX: Box = (0.0, 0.0, 100.0, 100.0)


def _check(
    wires: Mapping[str, Iterable[Sequence[Point]]],
    pins: Iterable[Point] = (),
    bend_max: int = 2,
) -> None:
    check_drawing_metrics(measure_geometry(wires, pins, _BBOX), bend_max)


def test_clean_drawing_passes() -> None:
    _check({"A": [[(0, 0), (6, 0)]], "B": [[(0, 2), (6, 2)]]})


def test_bend_budget_is_hard_with_no_exceptions() -> None:
    wires = {"A": [[(0, 0), (2, 0)], [(2, 0), (2, 2)], [(2, 2), (4, 2)], [(4, 2), (4, 0)]]}
    with pytest.raises(SchematicDrawingError, match="BEND-01"):
        _check(wires)


def test_one_grid_step_fails_jog_gate() -> None:
    wires = {"A": [[(0, 0), (3, 0)], [(3, 0), (3, 1)], [(3, 1), (5, 1)]]}
    with pytest.raises(SchematicDrawingError, match="JOG-01"):
        _check(wires)


def test_collinear_different_nets_fail() -> None:
    wires = {"A": [[(0, 0), (4, 0)]], "B": [[(3, 0), (7, 0)]]}
    with pytest.raises(SchematicDrawingError, match="COLLIN-01"):
        _check(wires)


def test_avoidable_short_segment_fails() -> None:
    wires = {"A": [[(0, 0), (1, 0)]]}
    with pytest.raises(SchematicDrawingError, match="SEG-01"):
        _check(wires)


def test_aligned_pins_with_a_bend_fail_align_gate() -> None:
    wires = {
        "A": [
            [(0, 0), (2, 0)],
            [(2, 0), (2, 1)],
            [(2, 1), (4, 1)],
            [(4, 1), (4, 0)],
        ]
    }
    with pytest.raises(SchematicDrawingError, match=r"ALIGN-01|BEND-01|JOG-01"):
        _check(wires, pins=((0, 0), (4, 0)))


def test_board_drawing_gate_is_green_with_configured_exceptions() -> None:
    config = yaml.safe_load((DESIGN / "schematic_layout.yaml").read_text(encoding="utf-8"))
    quality = config["quality"]
    metrics = measure_schematic((DESIGN / "schematic.kicad_sch").read_text(encoding="utf-8"))
    summary = check_drawing_metrics(
        metrics,
        int(quality["bend_max"]),
        int(quality.get("align_max", 0)),
        dict(quality.get("bend_exceptions", {})),
    )
    assert summary.bends == metrics.bends
    assert metrics.avoidable_short_segments == 0
    assert metrics.jogs == 0
    assert metrics.u_turns == 0
    assert metrics.parallel_overlaps == 0
    assert metrics.collinear_pairs == 0
    assert metrics.align_offsets == 0
