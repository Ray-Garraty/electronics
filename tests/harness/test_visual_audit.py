"""Diagen committed-schematic snapshot (supersedes the V0 baseline).

The visual-fidelity plan is archived; diagen is now the layout engine. This
test pins the committed diagen render and schematic so an accidental change is
visible as ``baseline drift``. It is not a gate: the authoritative visual rules
are enforced by ``harness/gates/schematic_geometry.py`` (zero findings) and by
the G3 approval.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from harness.gates.sexpr import child_lists, first_child, parse, scalar
from tests.support.schematic_quality import audit_schematic, audit_svg

REPO = Path(__file__).parents[2]
BOARD = REPO / "boards" / "ph_orp_ise"
DESIGN = BOARD / "design"


def _read(path: Path) -> str:
    assert path.exists(), f"missing baseline artifact: {path}"
    return path.read_text(encoding="utf-8")


def _no_drift(field: str, actual: object, expected: object) -> None:
    assert actual == expected, (
        f"baseline drift: {field} is {actual!r}, snapshot expects {expected!r}; stop and report"
    )


def test_committed_baseline_snapshot() -> None:
    svg = audit_svg(_read(DESIGN / "schematic.svg"))
    schematic = audit_schematic(_read(DESIGN / "schematic.kicad_sch"))

    # The coarse property/pin bounding-box metric counts power-symbol pin
    # names, so part/text overlaps are advisory here; the geometry gate owns
    # the real body/label/wire collision rules.
    _no_drift("duplicate text", svg.duplicate_text, 0)
    _no_drift("duplicate paths", svg.duplicate_paths, 0)
    _no_drift("zero-length paths", svg.zero_length_paths, 0)
    _no_drift("rotated text", svg.rotated_text, 0)
    _no_drift("junction dots (SVG)", svg.junction_dots, 8)
    _no_drift("semantic pins", svg.semantic_pins, 57)
    _no_drift("semantic ports", svg.semantic_ports, 56)
    _no_drift("semantic bodies", svg.semantic_bodies, 21)
    _no_drift("font sizes", svg.font_sizes, (1.5, 1.7, 1.8, 2.0, 2.2, 3.0, 4.0))

    _no_drift("degree >= 3 nodes", schematic.degree3_nodes, 10)
    _no_drift("junction dots (.kicad_sch)", schematic.junction_dots, 10)
    _no_drift("missing junction dots", schematic.missing_junction_dots, 0)
    _no_drift("single-occurrence labels", schematic.single_occurrence_labels, 0)
    _no_drift("visible IC pin numbers", schematic.visible_pin_numbers, 7)
    _no_drift("capacitor lead gap mm", schematic.lead_gap_mm, pytest.approx(0.254))
    _no_drift("text overlaps", schematic.text_overlaps, 26)
    _no_drift("part overlaps", schematic.part_overlaps, 31)
    _no_drift("crossings", schematic.crossings, 2)
    _no_drift("wirelength mm", schematic.wirelength_mm, pytest.approx(584.2))


def test_committed_power_unit_snapshot() -> None:
    root = parse(_read(DESIGN / "schematic.kicad_sch"))
    lib_symbols = first_child(root, "lib_symbols")
    assert lib_symbols is not None
    sub_symbols: dict[str, tuple] = {}
    for symbol in child_lists(lib_symbols, "symbol"):
        if (scalar(symbol, 1) or "") != "local:TLC4502":
            continue
        for sub in child_lists(symbol, "symbol"):
            sub_symbols[scalar(sub, 1) or ""] = sub
    # The exporter folds the power-only unit into unit 1 so the rails hang on
    # the signal symbol instead of a detached power block.
    _no_drift("TLC4502 separate power unit", "TLC4502_3_1" in sub_symbols, False)
    assert "TLC4502_1_1" in sub_symbols
    kinds = [scalar(pin, 1) for pin in child_lists(sub_symbols["TLC4502_1_1"], "pin")]
    _no_drift("TLC4502_1_1 power pins", kinds.count("power_in"), 2)
    supply: dict[str, tuple[float, int]] = {}
    for pin in child_lists(sub_symbols["TLC4502_1_1"], "pin"):
        name = scalar(first_child(pin, "name") or (), 1)
        at = first_child(pin, "at")
        if name in {"V+", "V-"} and at is not None:
            supply[name] = (float(scalar(at, 2) or 0), int(scalar(at, 3) or 0))
    _no_drift("V+ above V-", supply["V+"][0] > supply["V-"][0], True)
    _no_drift("V+ points into body", supply["V+"][1], 270)
    _no_drift("V- points into body", supply["V-"][1], 90)


def test_u1_supply_pins_and_rails_face_the_right_way() -> None:
    svg = _read(DESIGN / "schematic.svg")
    pins = {
        match.group(1): (float(match.group(2)), float(match.group(3)))
        for match in re.finditer(
            r'<circle class="pin" data-ref="U1" data-pin="(\d+)" '
            r'cx="([^"]+)" cy="([^"]+)"',
            svg,
        )
    }
    assert pins["8"][1] < pins["4"][1]
    ports = {
        (float(match.group(3)), float(match.group(4))): (match.group(1), match.group(2))
        for match in re.finditer(
            r'<circle class="port" data-net="([^"]+)" data-kind="(\w+)" '
            r'cx="([^"]+)" cy="([^"]+)"',
            svg,
        )
    }
    assert ports[pins["8"]] == ("+5V", "pos")
    assert ports[pins["4"]] == ("GND", "gnd")
