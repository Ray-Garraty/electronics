"""L0: advisory drawing metrics reproduce the frozen §4.1 baseline.

The helper measures the resolved ``Drawing`` (the same object the KiCad
exporter and the SVG renderer consume). It never raises on a defect and never
decides a gate; these tests pin the numbers recorded in
``docs/plans/archive/schematic-layout-bends.md`` §4.1 so a later phase can compare
before/after.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from diagen import build_with_layout
from diagen.geom import Drawing

from harness.gates.netlist import parse_netlist
from harness.render.schematic_metrics import (
    format_metrics_table,
    measure_drawing,
)
from harness.stages.diagen_adapter import build_diagen_circuit

REPO = Path(__file__).parents[2]
DESIGN = REPO / "boards" / "ph_orp_ise" / "design"


@lru_cache(maxsize=1)
def _baseline() -> Drawing:
    netlist = parse_netlist((DESIGN / "netlist.net").read_text(encoding="utf-8"))
    schematic = (DESIGN / "schematic.kicad_sch").read_text(encoding="utf-8")
    config = yaml.safe_load((DESIGN / "schematic_layout.yaml").read_text(encoding="utf-8"))
    circuit, _table = build_diagen_circuit(netlist, schematic, config)
    drawing, report, _layout = build_with_layout(circuit)
    assert report.ok, report.text()
    return drawing


def _segment(net: str, start: tuple[float, float], end: tuple[float, float]) -> Drawing:
    return Drawing(wires={net: [[start, end]]})


def test_baseline_layout_and_bend_totals_match_the_frozen_evidence() -> None:
    metrics = measure_drawing(_baseline())
    assert metrics.layout_units == (174.4295, 100.1773)
    assert metrics.extent_mm == (147.32, 105.41)
    assert metrics.bends == 17
    assert metrics.crossings == 1
    assert metrics.segments == 35


def test_baseline_per_net_bends_match_the_frozen_evidence() -> None:
    metrics = measure_drawing(_baseline())
    expected = {
        "AIN0": 0,
        "AIN1": 2,
        "SCL": 3,
        "SDA": 1,
        "VG": 6,
        "VG_REF": 0,
        "VIN_BUF": 0,
        "VIN_ELEC": 0,
        "VOUT_A": 4,
        "VREF_2V5": 1,
    }
    assert {item.net: item.bends for item in metrics.nets} == expected
    assert sum(expected.values()) == 17


def test_straight_net_has_no_bends() -> None:
    metrics = measure_drawing(_segment("A", (0, 0), (4, 0)))
    assert metrics.bends == 0
    assert metrics.nets[0].straight
    assert metrics.straight_ratio == 1.0


def test_right_angle_corner_counts_one_bend() -> None:
    drawing = Drawing(wires={"A": [[(0, 0), (4, 0)], [(4, 0), (4, 3)]]})
    metrics = measure_drawing(drawing)
    assert metrics.bends == 1
    assert metrics.nets[0].straight is False
    assert metrics.nets[0].segments == 2


def test_tee_junction_is_not_a_bend() -> None:
    drawing = Drawing(
        wires={"A": [[(0, 0), (8, 0)], [(4, 0), (4, 3)]]},
    )
    metrics = measure_drawing(drawing)
    assert metrics.bends == 0


def test_crossing_wires_of_different_nets_are_counted() -> None:
    drawing = Drawing(
        wires={
            "A": [[(0, 2), (6, 2)]],
            "B": [[(3, 0), (3, 4)]],
        }
    )
    metrics = measure_drawing(drawing)
    assert metrics.crossings == 1
    assert metrics.bends == 0


def test_collinear_different_nets_are_counted() -> None:
    drawing = Drawing(
        wires={
            "A": [[(0, 0), (4, 0)]],
            "B": [[(3, 0), (7, 0)]],
        }
    )
    metrics = measure_drawing(drawing)
    assert metrics.collinear_pairs == 1


def test_parallel_nets_kept_apart_are_not_collinear() -> None:
    drawing = Drawing(
        wires={
            "A": [[(0, 0), (4, 0)]],
            "B": [[(0, 2), (4, 2)]],
        }
    )
    metrics = measure_drawing(drawing)
    assert metrics.collinear_pairs == 0


def test_metrics_table_is_evidence_only() -> None:
    table = format_metrics_table(measure_drawing(_baseline()))
    assert "| bends | 17 |" in table
    assert "| VG | 10 | 6 |" in table
