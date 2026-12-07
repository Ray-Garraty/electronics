from __future__ import annotations

from pathlib import Path

import pytest

from harness.gates.schematic_geometry import (
    GATE,
    GeometrySummary,
    SchematicGeometryError,
    check_schematic_geometry,
)

FIXTURES = Path(__file__).parents[1] / "fixtures" / "schematics"


def _schematic(name: str) -> str:
    return (FIXTURES / f"{name}.kicad_sch").read_text(encoding="utf-8")


def _check(text: str) -> GeometrySummary:
    return check_schematic_geometry(text)


NEGATIVE_CASES = [
    ("label_overlap", "§6: labels"),
    ("wire_through_body", "§4: wire"),
    ("off_sheet_label", "§6: label"),
    ("diagonal_wire", "§4: diagonal wire"),
    ("dangling_wire", "§4: dangling wire"),
    ("stacked_labels", "§6: stacked labels"),
    ("bad_junction", "§4: junction"),
    ("zero_length_wire", "§4:"),
    ("text_text_overlap", "§6:"),
    ("text_wire_overlap", "§4:"),
    ("text_body_overlap", "§6:"),
    ("degree3_no_dot", "§4:"),
    ("connected_crossing_no_dot", "§4:"),
    ("single_label", "§4:"),
    ("symbol_overlap", "§6:"),
    ("rotated_label", "§6:"),
]


POSITIVE_CASES = [
    "clean",
    "unconnected_crossing",
]


@pytest.mark.parametrize("name", POSITIVE_CASES)
def test_positive_fixture_passes(name: str) -> None:
    _check(_schematic(name))


@pytest.mark.parametrize(("name", "clause"), NEGATIVE_CASES)
def test_negative_fixture_fails_with_its_spec_clause(name: str, clause: str) -> None:
    with pytest.raises(SchematicGeometryError) as failure:
        _check(_schematic(name))
    assert failure.value.args[0].startswith(f"{GATE}: schematic geometry")
    assert clause in str(failure.value)


def test_clean_fixture_passes_without_false_positives() -> None:
    summary = _check(_schematic("clean"))
    assert summary == GeometrySummary(pins=2, wires=2, junctions=0, labels=2, power_symbols=0)


OFF_GRID = """(kicad_sch
  (version 20250114)
  (paper "A4")
  (lib_symbols)
  (wire (pts (xy 12.7 12.7) (xy 13.0 12.7)) (stroke (width 0) (type default)))
  (global_label "A" (at 12.7 12.7 180))
  (global_label "B" (at 13.0 12.7 0)))
"""


def test_off_grid_wire_endpoint_is_rejected() -> None:
    with pytest.raises(SchematicGeometryError, match="§2: wire endpoint"):
        _check(OFF_GRID)


MISSING_JUNCTION = """(kicad_sch
  (version 20250114)
  (paper "A4")
  (lib_symbols)
  (wire (pts (xy 12.7 12.7) (xy 25.4 12.7)) (stroke (width 0) (type default)))
  (wire (pts (xy 19.05 12.7) (xy 19.05 20.32)) (stroke (width 0) (type default)))
  (global_label "A" (at 12.7 12.7 180))
  (global_label "B" (at 25.4 12.7 0))
  (global_label "C" (at 19.05 20.32 0)))
"""


def test_missing_junction_at_t_node_is_rejected() -> None:
    with pytest.raises(SchematicGeometryError, match="§4: T-node"):
        _check(MISSING_JUNCTION)


OVERLAPPING_WIRES = """(kicad_sch
  (version 20250114)
  (paper "A4")
  (lib_symbols)
  (wire (pts (xy 12.7 12.7) (xy 25.4 12.7)) (stroke (width 0) (type default)))
  (wire (pts (xy 19.05 12.7) (xy 31.75 12.7)) (stroke (width 0) (type default)))
  (junction (at 19.05 12.7))
  (junction (at 25.4 12.7))
  (global_label "A" (at 12.7 12.7 180))
  (global_label "B" (at 31.75 12.7 0)))
"""


def test_overlapping_parallel_wires_are_rejected() -> None:
    with pytest.raises(SchematicGeometryError, match="§4: overlapping parallel wires"):
        _check(OVERLAPPING_WIRES)


WIRE_THROUGH_PIN = """(kicad_sch
  (version 20250114)
  (paper "A4")
  (lib_symbols
    (symbol "test:BOX"
      (property "Reference" "U")
      (symbol "BOX_0_1"
        (rectangle (start -2.54 -2.54) (end 2.54 2.54)
          (stroke (width 0) (type default)) (fill (type none))))
      (symbol "BOX_1_1"
        (pin passive line (at 6.35 0 0) (length 2.54)
          (name "A" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27))))))))
  (symbol
    (lib_id "test:BOX")
    (at 12.7 12.7 0)
    (unit 1)
    (property "Reference" "U1")
    (property "Value" "BOX"))
  (wire (pts (xy 16.51 12.7) (xy 21.59 12.7)) (stroke (width 0) (type default)))
  (global_label "A" (at 16.51 12.7 180))
  (global_label "B" (at 21.59 12.7 0)))
"""


def test_wire_through_a_foreign_pin_is_rejected() -> None:
    with pytest.raises(SchematicGeometryError, match=r"§4: wire .* passes through pin U1\.1"):
        _check(WIRE_THROUGH_PIN)


FLOATING_POWER = """(kicad_sch
  (version 20250114)
  (paper "A4")
  (lib_symbols
    (symbol "power:GND"
      (power)
      (symbol "GND_1_1"
        (pin power_in line (at 0 0 270) (length 0)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27))))))))
  (symbol
    (lib_id "power:GND")
    (at 12.7 12.7 0)
    (unit 1)
    (property "Reference" "#PWR01")
    (property "Value" "GND")))
"""


def test_unbound_power_symbol_is_rejected() -> None:
    with pytest.raises(SchematicGeometryError, match="§5: power symbol #PWR01"):
        _check(FLOATING_POWER)


SINGLE_LABEL = """(kicad_sch
  (version 20250114)
  (paper "A4")
  (lib_symbols)
  (label "LONELY" (at 12.7 12.7 0)))
"""


def test_single_occurrence_local_label_is_rejected() -> None:
    with pytest.raises(SchematicGeometryError, match="§4: label 'LONELY' occurs once"):
        _check(SINGLE_LABEL)


LABEL_THROUGH_BODY = """(kicad_sch
  (version 20250114)
  (paper "A4")
  (lib_symbols
    (symbol "test:BOX"
      (property "Reference" "U")
      (symbol "BOX_0_1"
        (rectangle (start -5.08 -5.08) (end 5.08 5.08)
          (stroke (width 0) (type default)) (fill (type none))))))
  (symbol
    (lib_id "test:BOX")
    (at 50.8 50.8 0)
    (unit 1)
    (property "Reference" "U1")
    (property "Value" "BOX"))
  (global_label "CLOSE" (at 50.8 50.8 0)))
"""


def test_label_inside_a_symbol_body_is_rejected() -> None:
    with pytest.raises(SchematicGeometryError, match="§6: label 'CLOSE' intersects"):
        _check(LABEL_THROUGH_BODY)


WIRED_SINGLE_LABEL = """(kicad_sch
  (version 20250114)
  (paper "A4")
  (lib_symbols
    (symbol "test:BOX"
      (property "Reference" "U")
      (symbol "BOX_0_1"
        (rectangle (start -5.08 -5.08) (end 5.08 5.08)
          (stroke (width 0) (type default)) (fill (type none))))
      (symbol "BOX_1_1"
        (pin passive line (at -7.62 0 0) (length 2.54)
          (name "A" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27)))))
        (pin passive line (at 7.62 0 180) (length 2.54)
          (name "B" (effects (font (size 1.27 1.27))))
          (number "2" (effects (font (size 1.27 1.27))))))))
  (symbol
    (lib_id "test:BOX")
    (at 101.6 101.6 0)
    (unit 1)
    (property "Reference" "U1")
    (property "Value" "BOX"))
  (wire (pts (xy 93.98 101.6) (xy 88.9 101.6)) (stroke (width 0) (type default)))
  (wire (pts (xy 88.9 101.6) (xy 88.9 114.3)) (stroke (width 0) (type default)))
  (wire (pts (xy 88.9 114.3) (xy 114.3 114.3)) (stroke (width 0) (type default)))
  (wire (pts (xy 114.3 114.3) (xy 114.3 101.6)) (stroke (width 0) (type default)))
  (wire (pts (xy 114.3 101.6) (xy 109.22 101.6)) (stroke (width 0) (type default)))
  (label "NET" (at 93.98 101.6 180) (effects (font (size 1.27 1.27)) (justify right))))
"""


def test_single_label_on_a_wired_net_is_rejected() -> None:
    with pytest.raises(SchematicGeometryError, match="§4:"):
        _check(WIRED_SINGLE_LABEL)
