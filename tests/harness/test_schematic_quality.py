from __future__ import annotations

from pathlib import Path

import pytest

from harness.gates.sexpr import parse
from tests.support.schematic_quality import (
    audit_svg_geometry,
    measure_schematic,
    measure_svg,
)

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


def _geometry_svg(extra: str = "") -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" '
        'viewBox="0 0 420 297" font-family="sans-serif">'
        "<title>t</title><desc>d</desc>"
        '<rect class="frame" x="20" y="10" width="390" height="277" fill="none" stroke="#000000"/>'
        '<rect class="body" data-ref="U1" x="100" y="100" width="20" height="10" '
        'fill="none" stroke="#000000"/>'
        '<line class="wire" data-net="N1" x1="60" y1="105" x2="100" y2="105" '
        'stroke="#006b2d"/>'
        '<text class="reference" x="80" y="95" font-size="2" fill="#000000" '
        'text-anchor="start">U1</text>'
        '<text class="net" x="70" y="101" font-size="2" fill="#006b2d" '
        'text-anchor="start">N1</text>'
        '<rect class="region" x="50" y="70" width="100" height="60" fill="none" '
        'stroke="#123a6b"/>'
        '<text class="head" x="55" y="80" font-size="3" fill="#123a6b" '
        'text-anchor="start">BLOCK</text>'
        f"{extra}"
        "<metadata>{}</metadata></svg>"
    )


def test_geometry_audit_clean_svg_has_zero_defects() -> None:
    metrics = audit_svg_geometry(_geometry_svg(), ["N1"])
    assert metrics.viewbox == (0.0, 0.0, 420.0, 297.0)
    assert metrics.physical_mm == (420.0, 297.0)
    assert metrics.overflow_items == 0
    assert metrics.text_length_attributes == 0
    assert metrics.length_adjust_attributes == 0
    assert metrics.hidden_text == 0
    assert metrics.stroked_text_groups == 0
    assert metrics.rotated_text == 0
    assert metrics.text_below_minimum == 0
    assert metrics.duplicate_text == 0
    assert metrics.duplicate_paths == 0
    assert metrics.zero_length_paths == 0
    assert metrics.text_text_overlaps == 0
    assert metrics.text_body_collisions == 0
    assert metrics.text_wire_collisions == 0
    assert metrics.wire_body_collisions == 0
    assert metrics.label_count == 1
    assert metrics.label_label_overlaps == 0
    assert metrics.label_wire_collisions == 0
    assert metrics.labels_off_sheet == 0
    assert metrics.labels_missing_from_sidecar == 0
    assert metrics.label_texts_not_in_sidecar == 0
    assert metrics.block_frames == 1
    assert metrics.block_frame_overlaps == 0
    assert metrics.block_frames_outside_inner == 0
    assert metrics.block_heading_count == 1
    assert metrics.block_headings_outside_frames == 0
    assert dict(metrics.semantic_counts)["body"] == 1
    assert dict(metrics.semantic_counts)["wire"] == 1
    assert metrics.semantic_missing_data == 0
    assert metrics.has_title
    assert metrics.has_desc
    assert metrics.has_metadata


def test_geometry_audit_checks_canvas_size_and_viewbox() -> None:
    wrong = _geometry_svg().replace('viewBox="0 0 420 297"', 'viewBox="0 0 400 297"')
    wrong = wrong.replace('width="420mm" height="297mm"', 'width="400mm" height="297mm"')
    metrics = audit_svg_geometry(wrong, ["N1"])
    assert metrics.viewbox == (0.0, 0.0, 400.0, 297.0)
    assert metrics.physical_mm == (400.0, 297.0)


@pytest.mark.parametrize(
    "extra",
    [
        '<line class="note" x1="60" y1="5" x2="100" y2="5" stroke="#000000"/>',
        '<rect x="415" y="20" width="10" height="10"/>',
    ],
)
def test_geometry_audit_counts_overflow_items(extra: str) -> None:
    metrics = audit_svg_geometry(_geometry_svg(extra), ["N1"])
    assert metrics.overflow_items >= 1


def test_geometry_audit_counts_text_length_and_length_adjust() -> None:
    extra = (
        '<text class="note" x="300" y="200" font-size="2" textLength="3" '
        'lengthAdjust="spacing">A</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(extra), ["N1"])
    assert metrics.text_length_attributes == 1
    assert metrics.length_adjust_attributes == 1


@pytest.mark.parametrize("attribute", ['opacity="0"', 'visibility="hidden"', 'display="none"'])
def test_geometry_audit_counts_hidden_text(attribute: str) -> None:
    extra = f'<text class="note" x="300" y="200" font-size="2" {attribute}>hi</text>'
    metrics = audit_svg_geometry(_geometry_svg(extra), ["N1"])
    assert metrics.hidden_text == 1


def test_geometry_audit_counts_stroked_text_groups() -> None:
    metrics = audit_svg_geometry(_geometry_svg('<g class="stroked-text"></g>'), ["N1"])
    assert metrics.stroked_text_groups == 1


def test_geometry_audit_counts_rotated_text() -> None:
    extra = (
        '<text class="note" x="300" y="200" font-size="2" transform="rotate(90 300 200)">R</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(extra), ["N1"])
    assert metrics.rotated_text == 1


def test_geometry_audit_counts_text_below_minimum() -> None:
    extra = (
        '<text class="note" x="300" y="200" font-size="0.8">tiny</text>'
        '<text class="note" x="300" y="220" font-size="0">zero</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(extra), ["N1"])
    assert metrics.text_below_minimum == 2


def test_geometry_audit_counts_duplicate_text_and_paths_and_zero_paths() -> None:
    text = '<text class="note" x="300" y="200" font-size="2">DUP</text>'
    path = '<path class="sym" d="M 300 240 L 320 240" fill="none" stroke="#000000"/>'
    zero = '<path class="sym" d="M 300 260 L 300 260" fill="none" stroke="#000000"/>'
    metrics = audit_svg_geometry(_geometry_svg(text + text + path + path + zero), ["N1"])
    assert metrics.duplicate_text == 1
    assert metrics.duplicate_paths == 1
    assert metrics.zero_length_paths == 1


def test_geometry_audit_detects_each_spec_12_defect_class() -> None:
    overlap_text = (
        '<text class="value" x="80" y="95" font-size="2" fill="#000000" '
        'text-anchor="start">10k</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(overlap_text), ["N1"])
    assert metrics.text_text_overlaps >= 1

    through_wire = (
        '<text class="value" x="70" y="106" font-size="2" fill="#000000" '
        'text-anchor="start">BAD</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(through_wire), ["N1"])
    assert metrics.text_wire_collisions >= 1

    in_body = (
        '<text class="value" x="105" y="106" font-size="2" fill="#000000" '
        'text-anchor="start">BAD</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(in_body), ["N1"])
    assert metrics.text_body_collisions >= 1

    through_body = '<rect class="body" x="70" y="102" width="10" height="6"/>'
    metrics = audit_svg_geometry(_geometry_svg(through_body), ["N1"])
    assert metrics.wire_body_collisions >= 1

    frame_overlap = (
        '<rect class="region" x="120" y="80" width="60" height="40" '
        'fill="none" stroke="#123a6b"/>'
        '<text class="head" x="250" y="240" font-size="3" fill="#123a6b" '
        'text-anchor="start">OUTSIDE</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(frame_overlap), ["N1"])
    assert metrics.block_frame_overlaps >= 1
    assert metrics.block_headings_outside_frames == 1

    missing_label = audit_svg_geometry(_geometry_svg(), ["OTHER"])
    assert missing_label.labels_missing_from_sidecar == 1
    assert missing_label.label_texts_not_in_sidecar == 1


def test_geometry_audit_uses_bold_text_width_from_visual_rules() -> None:
    extra = (
        '<text class="value" x="100" y="260" font-size="2" font-weight="bold" '
        'text-anchor="start">HEADINGX</text>'
        '<text class="value" x="109.8" y="260" font-size="2" text-anchor="start">B</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(extra), ["N1"])
    assert metrics.text_text_overlaps >= 1


def test_geometry_audit_excludes_pin_name_contained_in_its_body() -> None:
    contained = (
        '<rect class="body" data-ref="U2" x="200" y="200" width="30" height="10"/>'
        '<text class="pin-name" x="205" y="206" font-size="1.7" '
        'text-anchor="start">IN</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(contained), ["N1"])
    assert metrics.text_body_collisions == 0

    overflowing = (
        '<rect class="body" data-ref="U2" x="200" y="200" width="30" height="10"/>'
        '<text class="pin-name" x="227" y="206" font-size="1.7" '
        'text-anchor="start">LONG</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(overflowing), ["N1"])
    assert metrics.text_body_collisions >= 1


def test_geometry_audit_counts_label_overlaps_and_wire_collisions() -> None:
    overlap = (
        '<text class="net" x="71" y="101" font-size="2" fill="#006b2d" '
        'text-anchor="start">N2</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(overlap), ["N1"])
    assert metrics.label_label_overlaps >= 1

    wire = '<line class="wire" data-net="N2" x1="65" y1="100" x2="80" y2="100" stroke="#006b2d"/>'
    metrics = audit_svg_geometry(_geometry_svg(wire), ["N1"])
    assert metrics.label_wire_collisions >= 1


def test_geometry_audit_counts_labels_off_sheet() -> None:
    extra = (
        '<text class="net" x="450" y="200" font-size="2" fill="#006b2d" '
        'text-anchor="start">FAR</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(extra), ["N1"])
    assert metrics.labels_off_sheet == 1


def test_geometry_audit_label_sidecar_mismatch_is_directional() -> None:
    only_sidecar = audit_svg_geometry(_geometry_svg(), ["N1", "EXTRA"])
    assert only_sidecar.labels_missing_from_sidecar == 1
    assert only_sidecar.label_texts_not_in_sidecar == 0

    only_svg = audit_svg_geometry(_geometry_svg(), ["OTHER"])
    assert only_svg.labels_missing_from_sidecar == 1
    assert only_svg.label_texts_not_in_sidecar == 1

    no_sidecar = audit_svg_geometry(_geometry_svg(), None)
    assert no_sidecar.labels_missing_from_sidecar == 0
    assert no_sidecar.label_texts_not_in_sidecar == 0


def test_geometry_audit_checks_block_frame_and_heading_containment() -> None:
    outside = (
        '<rect class="region" x="405" y="50" width="20" height="20" fill="none" stroke="#123a6b"/>'
    )
    metrics = audit_svg_geometry(_geometry_svg(outside), ["N1"])
    assert metrics.block_frames_outside_inner >= 1

    edge = (
        '<text class="head" x="145" y="75" font-size="3" fill="#123a6b" '
        'text-anchor="start">END</text>'
    )
    metrics = audit_svg_geometry(_geometry_svg(edge), ["N1"])
    assert metrics.block_headings_outside_frames == 1


def test_geometry_audit_counts_semantic_objects_and_requires_data() -> None:
    full = (
        '<circle class="pin" data-ref="U1" data-pin="1" cx="100" cy="105" '
        'r="0" fill="none"/>'
        '<circle class="port" data-net="N1" data-kind="net" cx="60" cy="105" '
        'r="0" fill="none"/>'
        '<circle class="dot" cx="60" cy="105" r="0.5" fill="#006b2d"/>'
        '<polyline class="sym" points="200,200 210,200" fill="none" stroke="#000000"/>'
    )
    metrics = audit_svg_geometry(_geometry_svg(full), ["N1"])
    counts = dict(metrics.semantic_counts)
    assert counts == {
        "body": 1,
        "pin": 1,
        "port": 1,
        "dot": 1,
        "wire": 1,
        "sym": 1,
    }
    assert metrics.semantic_missing_data == 0
    assert set(metrics.semantic_data_keys) == {
        "data-ref",
        "data-pin",
        "data-net",
        "data-kind",
    }


@pytest.mark.parametrize(
    "extra",
    [
        '<rect class="body" x="200" y="200" width="10" height="10"/>',
        '<circle class="pin" data-ref="U1" cx="100" cy="105" r="0"/>',
        '<circle class="port" data-net="N1" cx="60" cy="105" r="0"/>',
        '<line class="wire" x1="60" y1="105" x2="100" y2="105"/>',
        '<rect class="body" data-ref="" x="200" y="200" width="10" height="10"/>',
    ],
)
def test_geometry_audit_flags_missing_semantic_data(extra: str) -> None:
    metrics = audit_svg_geometry(_geometry_svg(extra), ["N1"])
    assert metrics.semantic_missing_data == 1


def test_geometry_audit_detects_missing_metadata_elements() -> None:
    stripped = (
        _geometry_svg()
        .replace("<title>t</title>", "")
        .replace("<desc>d</desc>", "")
        .replace("<metadata>{}</metadata>", "")
    )
    metrics = audit_svg_geometry(stripped, ["N1"])
    assert not metrics.has_title
    assert not metrics.has_desc
    assert not metrics.has_metadata
