"""DG3: netlist adapter and KiCad symbol importer.

The tests use the active board as the end-to-end fixture and a small synthetic
schematic for the fail-closed grid rule.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from diagen import build as build_drawing
from diagen import parse as parse_diagen
from diagen.geom import Circle

from harness.gates.netlist import parse_netlist
from harness.stages.diagen_adapter import (
    DiagenAdapterError,
    build_diagen_circuit,
    to_diagen_text,
)

REPO = Path(__file__).parents[2]
DESIGN = REPO / "boards" / "ph_orp_ise" / "design"


def _board() -> tuple[object, object]:
    netlist = parse_netlist((DESIGN / "netlist.net").read_text(encoding="utf-8"))
    schematic = (DESIGN / "schematic.kicad_sch").read_text(encoding="utf-8")
    return build_diagen_circuit(netlist, schematic, {})


def test_every_component_and_pin_maps() -> None:
    netlist = parse_netlist((DESIGN / "netlist.net").read_text(encoding="utf-8"))
    _, table = _board()

    assert table.pins_by_reference() == {ref: set(pins) for ref, pins in netlist.components.items()}
    assert len({entry.reference for entry in table.symbols.values()}) == len(netlist.components)
    assert len(netlist.nets) == 14


def test_every_symbol_imports_without_off_grid_pins() -> None:
    circuit, table = _board()
    assert set(table.symbols) == {component.id for component in circuit.components}
    for entry in table.symbols.values():
        assert entry.symbol.prims, entry.component_id
        for pin in entry.symbol.pins.values():
            assert isinstance(pin.x, int)
            assert isinstance(pin.y, int)
            assert pin.lib_id == entry.lib_id
            assert pin.number
            assert pin.unit >= 0


def test_power_ground_net_tie_bnc_and_nc_import() -> None:
    _, table = _board()

    assert table.rails["+5V"] == "pos"
    assert table.rails["+3V3"] == "pos"
    assert table.rails["GND"] == "gnd"
    assert ("U3", "2") in table.no_connects
    assert not any(entry.logical_type == "net_tie" for entry in table.symbols.values())

    bnc = next(entry for entry in table.symbols.values() if entry.reference == "J2")
    circles = [prim for prim in bnc.symbol.prims if isinstance(prim, Circle)]
    assert len(circles) >= 2
    assert circles[0].c == circles[1].c
    assert circles[0].r != circles[1].r


def test_emitted_netlist_reparses_and_matches() -> None:
    netlist = parse_netlist((DESIGN / "netlist.net").read_text(encoding="utf-8"))
    circuit, _ = _board()
    text = to_diagen_text(circuit)

    reparsed = parse_diagen(text)
    assert {component.id: component.pins for component in reparsed.components} == {
        component.id: component.pins for component in circuit.components
    }

    _, report = build_drawing(reparsed)
    assert report.ok, report.text()
    assert reparsed.title
    assert netlist.nets


def test_zener_with_hidden_nc_pin_maps_as_two_terminal() -> None:
    design = REPO / "boards" / "ecotitr_main" / "design"
    netlist = parse_netlist((design / "netlist.net").read_text(encoding="utf-8"))
    schematic = (design / "schematic.kicad_sch").read_text(encoding="utf-8")
    circuit, table = build_diagen_circuit(netlist, schematic, {})

    entry = table.symbols["D4"]
    assert entry.logical_type == "zener"
    assert entry.symbol.two_terminal
    assert entry.symbol.pins["a"].number == "1"
    assert entry.symbol.pins["b"].number == "3"
    assert set(entry.pins) == {"a", "b", "2"}
    assert ("D4", "2") in table.no_connects
    component = next(component for component in circuit.components if component.id == "D4")
    assert component.pins == {"a": "CROWBAR_GATE", "b": "+3V3"}


def test_off_grid_pin_fails_closed() -> None:
    netlist = parse_netlist(
        '(export (version "E") (components (comp (ref "R1"))) '
        '(nets (net (name "N1") (node (ref "R1") (pin "1"))) '
        '(net (name "N2") (node (ref "R1") (pin "2")))))'
    )
    schematic = """(kicad_sch
      (version 1) (generator test)
      (lib_symbols
        (symbol "local:R"
          (symbol "R_0_1" (rectangle (start -0.5 -2) (end 0.5 2)))
          (symbol "R_1_1"
            (pin passive line (at 0 0.5 90) (length 1) (name "~") (number "1"))
            (pin passive line (at 0 -0.5 270) (length 1) (name "~") (number "2")))))
      (symbol (lib_id "local:R") (unit "1")
        (property "Reference" "R1") (property "Value" "1k")))"""
    with pytest.raises(DiagenAdapterError, match=r"off the 1\.27 mm grid"):
        build_diagen_circuit(netlist, schematic, {})
