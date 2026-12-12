"""L6: hard drawing-geometry gates on the resolved diagen schema.

The operator fixed BEND-01 at 2 with no exceptions. These tests pin each gate's
failure mode and record that the current board still exceeds the strict bend
budget on its two documented deviation nets.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pytest
import yaml
from diagen.engine import build_with_layout
from diagen.geom import Drawing

from harness.gates.netlist import parse_netlist
from harness.gates.schematic_drawing import (
    SchematicDrawingError,
    check_drawing_metrics,
)
from harness.render.schematic_metrics import measure_drawing
from harness.stages.diagen_adapter import build_diagen_circuit

REPO = Path(__file__).parents[2]
DESIGN = REPO / "boards" / "ph_orp_ise" / "design"


def _check(drawing: Drawing, bend_max: int = 2) -> None:
    check_drawing_metrics(measure_drawing(drawing), bend_max)


def test_clean_drawing_passes() -> None:
    _check(Drawing(wires={"A": [[(0, 0), (6, 0)]], "B": [[(0, 2), (6, 2)]]}))


def test_bend_budget_is_hard_with_no_exceptions() -> None:
    drawing = Drawing(
        wires={"A": [[(0, 0), (2, 0)], [(2, 0), (2, 2)], [(2, 2), (4, 2)], [(4, 2), (4, 0)]]}
    )
    with pytest.raises(SchematicDrawingError, match="BEND-01"):
        _check(drawing)


def test_one_grid_step_fails_jog_gate() -> None:
    drawing = Drawing(wires={"A": [[(0, 0), (3, 0)], [(3, 0), (3, 1)], [(3, 1), (5, 1)]]})
    with pytest.raises(SchematicDrawingError, match="JOG-01"):
        _check(drawing)


def test_collinear_different_nets_fail() -> None:
    drawing = Drawing(wires={"A": [[(0, 0), (4, 0)]], "B": [[(3, 0), (7, 0)]]})
    with pytest.raises(SchematicDrawingError, match="COLLIN-01"):
        _check(drawing)


def test_avoidable_short_segment_fails() -> None:
    drawing = Drawing(wires={"A": [[(0, 0), (1, 0)]]})
    with pytest.raises(SchematicDrawingError, match="SEG-01"):
        _check(drawing)


def test_aligned_pins_with_a_bend_fail_align_gate() -> None:
    drawing = Drawing(
        wires={
            "A": [
                [(0, 0), (2, 0)],
                [(2, 0), (2, 1)],
                [(2, 1), (4, 1)],
                [(4, 1), (4, 0)],
            ]
        },
        pins=((0, 0), (4, 0)),
    )
    with pytest.raises(SchematicDrawingError, match=r"ALIGN-01|BEND-01|JOG-01"):
        _check(drawing)


@lru_cache(maxsize=1)
def _board_metrics():
    config = yaml.safe_load((DESIGN / "schematic_layout.yaml").read_text(encoding="utf-8"))
    netlist = parse_netlist((DESIGN / "netlist.net").read_text(encoding="utf-8"))
    schematic = (DESIGN / "schematic.kicad_sch").read_text(encoding="utf-8")
    circuit, _ = build_diagen_circuit(netlist, schematic, config)
    drawing, report, _ = build_with_layout(circuit)
    assert report.ok, report.text()
    return measure_drawing(drawing), int(config["quality"]["bend_max"])


def test_board_strict_bend_gate_reports_documented_deviations() -> None:
    metrics, bend_max = _board_metrics()
    assert bend_max == 2
    with pytest.raises(SchematicDrawingError) as caught:
        check_drawing_metrics(metrics, bend_max)
    message = str(caught.value)
    assert "BEND-01" in message
    assert "VG" in message
    assert "VOUT_A" in message


def test_board_non_bend_gates_are_green() -> None:
    metrics, _ = _board_metrics()
    assert metrics.avoidable_short_segments == 0
    assert metrics.jogs == 0
    assert metrics.u_turns == 0
    assert metrics.parallel_overlaps == 0
    assert metrics.collinear_pairs == 0
    assert metrics.align_offsets == 0
