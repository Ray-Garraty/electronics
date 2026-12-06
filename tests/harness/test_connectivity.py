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


def test_labels_do_not_connect_pins() -> None:
    schematic = _schematic(
        _placed("R1", 100, 100),
        _placed("R2", 120, 100),
        _wire((94.92, 100), (94.92, 90)),
        _label("N1", 94.92, 90),
        _wire((105.08, 100), (105.08, 90)),
        _label("N2", 105.08, 90),
        _wire((114.92, 100), (114.92, 90)),
        _label("N1", 114.92, 90),
        _wire((125.08, 100), (125.08, 90)),
        _label("N2", 125.08, 90),
    )
    with pytest.raises(WireConnectivityError, match="Net labels are annotations"):
        check_wire_connectivity(schematic)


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
