from __future__ import annotations

import pytest

from harness.gates.connectivity import WireConnectivityError, check_wire_connectivity

LIB_SYMBOLS = """
  (lib_symbols
    (symbol "local:R"
      (property "Reference" "R")
      (property "Value" "R")
      (symbol "R_1_1"
        (pin passive line (at -5.08 0 0) (length 2.54) (name "A") (number "1"))
        (pin passive line (at 5.08 0 180) (length 2.54) (name "B") (number "2")))))
"""


def _placed(ref: str, x: float, y: float) -> str:
    return (
        f'(symbol (lib_id "local:R") (at {x} {y} 0) (unit 1)'
        f' (property "Reference" "{ref}") (property "Value" "10k"))'
    )


def _wire(start: tuple[float, float], end: tuple[float, float]) -> str:
    return (
        f"(wire (pts (xy {start[0]} {start[1]}) (xy {end[0]} {end[1]}))"
        " (stroke (width 0) (type solid)))"
    )


def _no_connect(x: float, y: float) -> str:
    return f"(no_connect (at {x} {y}))"


def _label(name: str, x: float, y: float) -> str:
    return f'(label "{name}" (at {x} {y} 0))'


def _schematic(*items: str) -> str:
    return "(kicad_sch\n" + LIB_SYMBOLS + "\n".join(items) + "\n)"


def test_wired_pins_pass() -> None:
    schematic = _schematic(
        _placed("R1", 100, 100),
        _placed("R2", 120, 100),
        _wire((105.08, 100), (114.92, 100)),
        _no_connect(94.92, 100),
        _no_connect(125.08, 100),
    )
    summary = check_wire_connectivity(schematic)
    assert summary.pins == 4
    assert summary.wires == 1
    assert summary.no_connects == 2


def test_floating_component_fails() -> None:
    schematic = _schematic(_placed("R1", 100, 100), _placed("R2", 120, 100))
    with pytest.raises(WireConnectivityError, match=r"R1\.1"):
        check_wire_connectivity(schematic)


def _labelled_pins(
    left_ref: str,
    left_x: float,
    right_ref: str,
    right_x: float,
    label_left: str = "N1",
    label_right: str = "N2",
) -> str:
    return _schematic(
        _placed(left_ref, left_x, 100),
        _placed(right_ref, right_x, 100),
        _wire((left_x - 5.08, 100), (left_x - 5.08, 80)),
        _label(label_left, left_x - 5.08, 80),
        _wire((left_x + 5.08, 100), (left_x + 5.08, 80)),
        _label(label_right, left_x + 5.08, 80),
        _wire((right_x - 5.08, 100), (right_x - 5.08, 80)),
        _label(label_left, right_x - 5.08, 80),
        _wire((right_x + 5.08, 100), (right_x + 5.08, 80)),
        _label(label_right, right_x + 5.08, 80),
    )


def test_matched_label_pairs_connect_across_groups() -> None:
    schematic = _labelled_pins("R1", 100, "R2", 140)
    summary = check_wire_connectivity(
        schematic,
        groups={"R1": "input", "R2": "output"},
    )
    assert summary.pins == 4
    assert summary.wires == 4
    assert summary.no_connects == 0


def test_matched_label_pairs_connect_within_a_group() -> None:
    schematic = _labelled_pins("R1", 100, "R2", 140)
    summary = check_wire_connectivity(
        schematic,
        groups={"R1": "input", "R2": "input"},
    )
    assert summary.pins == 4
    summary = check_wire_connectivity(schematic)
    assert summary.pins == 4


def test_annotation_label_on_wired_net_passes() -> None:
    schematic = _schematic(
        _placed("R1", 100, 100),
        _placed("R2", 120, 100),
        _wire((105.08, 100), (114.92, 100)),
        _no_connect(94.92, 100),
        _no_connect(125.08, 100),
        _label("N1", 110.0, 100.0),
    )
    summary = check_wire_connectivity(schematic, groups={"R1": "a", "R2": "b"})
    assert summary.no_connects == 2


def test_unmatched_label_on_floating_pin_fails() -> None:
    schematic = _schematic(
        _placed("R1", 100, 100),
        _placed("R2", 120, 100),
        _wire((94.92, 100), (94.92, 90)),
        _label("N1", 94.92, 90),
        _no_connect(105.08, 100),
        _wire((125.08, 100), (125.08, 90)),
        _label("N2", 125.08, 90),
    )
    with pytest.raises(WireConnectivityError, match="unmatched net label"):
        check_wire_connectivity(schematic)


def test_rail_labels_do_not_replace_wire_or_power_connectivity() -> None:
    schematic = _labelled_pins("R1", 100, "R2", 140, "+5V", "+5V")
    with pytest.raises(WireConnectivityError, match="rail net"):
        check_wire_connectivity(
            schematic,
            groups={"R1": "input", "R2": "output"},
            rails={"+5V"},
        )


def test_nc_label_exempts_pin() -> None:
    schematic = _schematic(
        _placed("R1", 100, 100),
        _placed("R2", 120, 100),
        _wire((105.08, 100), (114.92, 100)),
        _label("NC", 94.92, 100),
        _label("NC", 125.08, 100),
    )
    summary = check_wire_connectivity(schematic)
    assert summary.no_connects == 2


def test_component_connected_only_to_itself_fails() -> None:
    schematic = _schematic(
        _placed("R1", 100, 100),
        _wire((94.92, 100), (105.08, 100)),
    )
    with pytest.raises(WireConnectivityError, match=r"R1\.1"):
        check_wire_connectivity(schematic)


def test_wired_rails_pass_with_rails_declared() -> None:
    schematic = _schematic(
        _placed("R1", 100, 100),
        _placed("R2", 120, 100),
        _wire((105.08, 100), (114.92, 100)),
        _no_connect(94.92, 100),
        _no_connect(125.08, 100),
    )
    summary = check_wire_connectivity(schematic, rails={"+5V", "GND"})
    assert summary.no_connects == 2
