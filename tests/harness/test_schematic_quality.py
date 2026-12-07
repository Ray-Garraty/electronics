from __future__ import annotations

from pathlib import Path

import pytest

from harness.gates.sexpr import parse
from tests.support.schematic_quality import measure_schematic, measure_svg

FIXTURES = Path(__file__).parents[1] / "fixtures" / "schematics"

SCHEMATIC_CASES = [
    ("label_overlap", "labels", "overlaps"),
    ("wire_through_body", "wires", "through_bodies"),
    ("off_sheet_label", "labels", "off_sheet"),
    ("diagonal_wire", "wires", "diagonal"),
    ("dangling_wire", "wires", "dangling_ends"),
    ("stacked_labels", "labels", "stacked"),
    ("bad_junction", "junctions", "bad"),
]


def _schematic(name: str) -> str:
    return (FIXTURES / f"{name}.kicad_sch").read_text(encoding="utf-8")


@pytest.mark.parametrize(("name", "section", "field"), SCHEMATIC_CASES)
def test_negative_fixture_reports_its_defect(name: str, section: str, field: str) -> None:
    metrics = measure_schematic(_schematic(name))
    assert getattr(getattr(metrics, section), field) >= 1


def test_text_below_minimum_fixture_reports_small_text() -> None:
    metrics = measure_svg((FIXTURES / "text_below_minimum.svg").read_text(encoding="utf-8"))
    assert metrics.text_below_minimum == 1
    assert metrics.font_size_min == pytest.approx(0.8)


def test_clean_fixture_reports_no_violations() -> None:
    metrics = measure_schematic(_schematic("clean"))
    assert metrics.wires.diagonal == 0
    assert metrics.wires.grid_violations == 0
    assert metrics.wires.dangling_ends == 0
    assert metrics.wires.crossings == 0
    assert metrics.wires.through_bodies == 0
    assert metrics.labels.overlaps == 0
    assert metrics.labels.off_sheet == 0
    assert metrics.labels.stacked == 0
    assert metrics.junctions.bad == 0
    assert metrics.junctions.missing == 0
    assert metrics.wires.total_length_mm == pytest.approx(10.16)


def test_clean_fixture_is_parseable_and_keeps_its_pins() -> None:
    root = parse(_schematic("clean"))
    assert root[0] == "kicad_sch"
    metrics = measure_schematic(_schematic("clean"))
    assert metrics.paper_mm == (297.0, 210.0)
    assert metrics.wires.segments == 2


def test_svg_metrics_count_text_length_and_hidden_text() -> None:
    raw = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        '<text x="1" y="2" textLength="3" lengthAdjust="spacingAndGlyphs" '
        'font-size="1.27" font-family="sans-serif">R1</text>'
        '<text x="1" y="4" opacity="0" font-size="1.27">hidden</text>'
        '<g class="stroked-text"></g>'
        "</svg>"
    )
    metrics = measure_svg(raw)
    assert metrics.text_elements == 2
    assert metrics.text_length_attributes == 1
    assert metrics.length_adjust_attributes == 1
    assert metrics.hidden_text == 1
    assert metrics.stroked_text_groups == 1
    assert metrics.sans_serif
    assert metrics.viewbox == (0.0, 0.0, 10.0, 10.0)
