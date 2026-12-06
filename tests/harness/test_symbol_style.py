from __future__ import annotations

from pathlib import Path

import pytest

from harness.gates.sexpr import parse
from harness.gates.symbol_style import (
    CAPACITOR,
    DIODE,
    RESISTOR,
    SymbolStyleError,
    check_board_symbols,
    check_symbol,
)

_PLATE_STROKE = "(stroke (width 0.508) (type default)) (fill (type none))"


def _plate(x: float) -> str:
    return f"(polyline (pts (xy {x} -2.032) (xy {x} 2.032)) {_PLATE_STROKE})"


def _capacitor(rectangular: bool = False, hidden: bool = True) -> str:
    pin_numbers = "(pin_numbers (hide yes))" if hidden else ""
    body = (
        "(rectangle (start -1.016 -2.54) (end 1.016 2.54)"
        " (stroke (width 0.254) (type default)) (fill (type none)))"
        if rectangular
        else _plate(-0.762) + _plate(0.762)
    )
    return f'(symbol "local:C" {pin_numbers} (symbol "C_0_1" {body}))'


def _resistor(rectangular: bool = True, hidden: bool = True) -> str:
    pin_numbers = "(pin_numbers (hide yes))" if hidden else ""
    body = (
        "(rectangle (start -2.54 1.016) (end 2.54 -1.016)"
        " (stroke (width 0.254) (type default)) (fill (type none)))"
        if rectangular
        else f"(polyline (pts (xy -2.54 0) (xy 2.54 0)) {_PLATE_STROKE})"
    )
    return f'(symbol "local:R" {pin_numbers} (symbol "R_0_1" {body}))'


def _resistor_body() -> str:
    return (
        "(rectangle (start -2.54 1.016) (end 2.54 -1.016)"
        " (stroke (width 0.254) (type default)) (fill (type none)))"
    )


def _diode(rectangular: bool = False) -> str:
    body = (
        "(rectangle (start -3.81 2.54) (end 3.81 -2.54)"
        " (stroke (width 0.254) (type default)) (fill (type none)))"
        if rectangular
        else (
            "(polyline (pts (xy -1.27 1.27) (xy -1.27 -1.27) (xy 1.27 0) (xy -1.27 1.27))"
            f" {_PLATE_STROKE})"
        )
    )
    return f'(symbol "local:D" (symbol "D_0_1" {body}))'


def test_rectangular_capacitor_fails() -> None:
    with pytest.raises(SymbolStyleError, match="capacitor is drawn as a rectangle"):
        check_symbol(parse(_capacitor(rectangular=True)), CAPACITOR, "C1")


def test_two_plate_capacitor_passes() -> None:
    check_symbol(parse(_capacitor()), CAPACITOR, "C1")


def test_capacitor_pin_numbers_must_be_hidden() -> None:
    with pytest.raises(SymbolStyleError, match="pin numbering must be hidden"):
        check_symbol(parse(_capacitor(hidden=False)), CAPACITOR, "C1")


def test_rectangular_resistor_passes() -> None:
    check_symbol(parse(_resistor()), RESISTOR, "R1")


def test_non_rectangular_resistor_fails() -> None:
    with pytest.raises(SymbolStyleError, match="resistor must be drawn as a rectangle"):
        check_symbol(parse(_resistor(rectangular=False)), RESISTOR, "R1")


def test_resistor_pin_numbers_must_be_hidden() -> None:
    with pytest.raises(SymbolStyleError, match="pin numbering must be hidden"):
        check_symbol(parse(_resistor(hidden=False)), RESISTOR, "R1")


def test_rectangular_diode_fails() -> None:
    with pytest.raises(SymbolStyleError, match="diode is drawn as a rectangle"):
        check_symbol(parse(_diode(rectangular=True)), DIODE, "D1")


def test_triangle_diode_passes() -> None:
    check_symbol(parse(_diode()), DIODE, "D1")


def _with_pins(body: str, names: tuple[str, str]) -> str:
    pins = (
        '(symbol "P_1_1"'
        f' (pin passive line (at -5.08 0 0) (length 2.54) (name "{names[0]}") (number "1"))'
        f' (pin passive line (at 5.08 0 180) (length 2.54) (name "{names[1]}") (number "2")))'
    )
    return f'(symbol "local:P" (pin_numbers (hide yes)) (symbol "P_0_1" {body}) {pins})'


def test_numeric_resistor_pin_names_fail() -> None:
    symbol = parse(_with_pins(_resistor_body(), ("1", "2")))
    with pytest.raises(SymbolStyleError, match="pin numbering must be hidden"):
        check_symbol(symbol, RESISTOR, "R1")


def test_numeric_capacitor_pin_names_fail() -> None:
    symbol = parse(_with_pins(_plate(-0.762) + _plate(0.762), ("1", "2")))
    with pytest.raises(SymbolStyleError, match="pin numbering must be hidden"):
        check_symbol(symbol, CAPACITOR, "C1")


def test_unnamed_passive_pin_names_pass() -> None:
    check_symbol(parse(_with_pins(_resistor_body(), ("~", "~"))), RESISTOR, "R1")


def _workspace(tmp_path: Path, cap_symbol: str, extra: str = "") -> Path:
    board = tmp_path / "boards" / "demo"
    design = board / "design"
    design.mkdir(parents=True)
    (board / "bom").mkdir()
    (board / "bom" / "selected.csv").write_text(
        "ref,variant,block,vendor,sku,price_rub,stock,rationale\n"
        "C1,demo_cap,cap_100n,on-hand,on-hand,0,1,demo\n",
        encoding="utf-8",
    )
    schematic = (
        "(kicad_sch\n"
        f"  (lib_symbols {cap_symbol})\n"
        '  (symbol (lib_id "local:C") (property "Reference" "C1"))\n'
        f"{extra}\n"
        ")\n"
    )
    (design / "schematic.kicad_sch").write_text(schematic, encoding="utf-8")
    return board


def test_board_check_rejects_rectangular_capacitor(tmp_path: Path) -> None:
    board = _workspace(tmp_path, _capacitor(rectangular=True))
    with pytest.raises(SymbolStyleError, match="C1"):
        check_board_symbols(board)


def test_board_check_accepts_two_plate_capacitor(tmp_path: Path) -> None:
    board = _workspace(tmp_path, _capacitor())
    check_board_symbols(board)


def test_ground_net_requires_power_symbol(tmp_path: Path) -> None:
    board = _workspace(
        tmp_path,
        _capacitor(),
        extra='  (label "AGND" (at 0 0 0))',
    )
    with pytest.raises(SymbolStyleError, match="plain label"):
        check_board_symbols(board)
