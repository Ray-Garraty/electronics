"""Frozen visual-fidelity baseline (plan V0).

This is test-only evidence. It measures the committed render and the candidate
against the defect inventory in ``docs/plans/schematic-visual-fidelity.md``
Section 4. Any divergence is reported as ``baseline drift``; it is not a gate.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from schematizer.quality import score_files

from harness.gates.sexpr import child_lists, first_child, parse, scalar
from tests.support.schematic_quality import audit_schematic, audit_svg

REPO = Path(__file__).parents[2]
BOARD = REPO / "boards" / "ph_orp_ise"
DESIGN = BOARD / "design"
CANDIDATE = BOARD / "output" / "schematizer"


def _read(path: Path) -> str:
    assert path.exists(), f"missing baseline artifact: {path}"
    return path.read_text(encoding="utf-8")


def _no_drift(field: str, actual: object, expected: object) -> None:
    assert actual == expected, (
        f"baseline drift: {field} is {actual!r}, plan Section 4 freezes {expected!r}; "
        "stop and report"
    )


def test_committed_baseline_snapshot() -> None:
    svg = audit_svg(_read(DESIGN / "schematic.svg"))
    schematic = audit_schematic(_read(DESIGN / "schematic.kicad_sch"))

    # Phase V3 removed the doubled ink and zero-length paths and emits one dot
    # at every connected node; the pre-V3 numbers live in the plan's §4 snapshot.
    _no_drift("duplicate text", svg.duplicate_text, 0)
    _no_drift("duplicate paths", svg.duplicate_paths, 0)
    _no_drift("zero-length paths", svg.zero_length_paths, 0)
    _no_drift("junction dots (SVG)", svg.junction_dots, 21)
    _no_drift("semantic pins", svg.semantic_pins, 65)
    _no_drift("semantic ports", svg.semantic_ports, 47)
    _no_drift("semantic bodies", svg.semantic_bodies, 25)
    _no_drift("font sizes", svg.font_sizes, (1.6933, 3.5))

    # The plan prose says 18; the D-V3 definition (wire ends + component pins)
    # over the frozen artifact is the plan's own operator cross-check of 21. A
    # count of 18 is not reproducible from the committed schematic.
    _no_drift("degree >= 3 nodes", schematic.degree3_nodes, 21)
    _no_drift("junction dots (.kicad_sch)", schematic.junction_dots, 0)
    _no_drift("missing junction dots", schematic.missing_junction_dots, 21)
    _no_drift("single-occurrence labels", schematic.single_occurrence_labels, 10)
    _no_drift("visible IC pin numbers", schematic.visible_pin_numbers, 0)
    _no_drift("capacitor lead gap mm", schematic.lead_gap_mm, pytest.approx(1.778))
    _no_drift("text overlaps", schematic.text_overlaps, 10)
    _no_drift("part overlaps", schematic.part_overlaps, 9)
    _no_drift("crossings", schematic.crossings, 5)
    _no_drift("wirelength mm", schematic.wirelength_mm, pytest.approx(585.47))


def test_committed_power_unit_snapshot() -> None:
    root = parse(_read(DESIGN / "schematic.kicad_sch"))
    lib_symbols = first_child(root, "lib_symbols")
    assert lib_symbols is not None
    power_unit = None
    for symbol in child_lists(lib_symbols, "symbol"):
        if (scalar(symbol, 1) or "") != "local:TLC4502":
            continue
        for sub in child_lists(symbol, "symbol"):
            if (scalar(sub, 1) or "") == "TLC4502_3_1":
                power_unit = sub
    assert power_unit is not None
    pins = child_lists(power_unit, "pin")
    graphics = [
        child
        for child in power_unit[1:]
        if isinstance(child, tuple) and child[0] in {"polyline", "rectangle", "circle", "arc"}
    ]
    _no_drift("TLC4502_3_1 pins", len(pins), 2)
    _no_drift("TLC4502_3_1 graphics", len(graphics), 0)


def test_candidate_baseline_snapshot() -> None:
    # Phase V6 normalizes the candidate `.kicad_sch` (junctions, pin-number
    # visibility, functional J1 pin names) and selects the most readable seed.
    # The engine's own SVG is an intermediate; the committed readable SVG is
    # produced from the promoted schematic in Stage 3.
    svg = audit_svg(_read(CANDIDATE / "svg" / "ph_orp_ise.svg"))
    schematic = audit_schematic(_read(CANDIDATE / "kicad" / "ph_orp_ise.kicad_sch"))
    scores = score_files(str(CANDIDATE / "kicad"))

    _no_drift("candidate junction dots", svg.junction_dots, 0)
    _no_drift("candidate visible IC pin numbers", schematic.visible_pin_numbers, 8)
    _no_drift("candidate part overlaps", scores["part_overlaps"], 0)
    _no_drift("candidate text overlaps", scores["text_overlaps"], 20)
    _no_drift("candidate crossings", scores["crossings"], 0)
    _no_drift("candidate wirelength mm", scores["wirelength"], pytest.approx(218.44))
