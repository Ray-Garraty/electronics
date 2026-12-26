from __future__ import annotations

from pathlib import Path

import pytest

from harness.gates.sexpr import child_lists, first_child, parse
from harness.gates.symbol_style import (
    CAPACITOR,
    COAX_CONNECTOR,
    DIODE,
    FUSE,
    IC,
    OPAMP,
    RESISTOR,
    SWITCH,
    THYRISTOR,
    TRANSISTOR,
    ZENER,
    SymbolStyleError,
    check_board_symbols,
    check_symbol,
)

FIXTURES = Path(__file__).parents[1] / "fixtures" / "schematics"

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
    return f'(symbol "local:D" (pin_numbers (hide yes)) (symbol "D_0_1" {body}))'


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


def _coax(
    *,
    screen: bool = True,
    centre_pin: bool = True,
    concentric: bool = True,
    centre_lead: bool = True,
    shield_lead: bool = True,
) -> str:
    stroke = "(stroke (width 0.254) (type default))"
    parts: list[str] = []
    if screen:
        parts.append(f"(circle (center 0 0) (radius 2.54) {stroke} (fill (type none)))")
    cx = 0 if concentric else 1.5
    if centre_pin:
        parts.append(f"(circle (center {cx} 0) (radius 0.508) {stroke} (fill (type outline)))")
    if centre_lead:
        parts.append(
            f"(polyline (pts (xy {cx + 0.508} 0) (xy 7.62 0)) {stroke} (fill (type none)))"
        )
    if shield_lead:
        parts.append(
            f"(polyline (pts (xy 0 2.54) (xy 0 3.81) (xy -7.62 3.81)) {stroke} (fill (type none)))"
        )
    return f'(symbol "local:BNC" (symbol "BNC_0_1" {" ".join(parts)}))'


def test_coaxial_connector_with_screen_and_centre_dot_passes() -> None:
    check_symbol(parse(_coax()), COAX_CONNECTOR, "J2")


def test_coaxial_connector_requires_screen_circle() -> None:
    with pytest.raises(SymbolStyleError, match="circular screen"):
        check_symbol(parse(_coax(screen=False)), COAX_CONNECTOR, "J2")


def test_coaxial_connector_requires_filled_centre_dot() -> None:
    with pytest.raises(SymbolStyleError, match="filled centre-pin dot"):
        check_symbol(parse(_coax(centre_pin=False)), COAX_CONNECTOR, "J2")


def test_coaxial_connector_requires_concentric_dot() -> None:
    with pytest.raises(SymbolStyleError, match="concentric"):
        check_symbol(parse(_coax(concentric=False)), COAX_CONNECTOR, "J2")


def test_coaxial_connector_centre_lead_must_start_on_inner_circle() -> None:
    with pytest.raises(SymbolStyleError, match="centre lead"):
        check_symbol(parse(_coax(centre_lead=False)), COAX_CONNECTOR, "J2")


def test_coaxial_connector_shield_lead_must_start_on_outer_circle() -> None:
    with pytest.raises(SymbolStyleError, match="shield lead"):
        check_symbol(parse(_coax(shield_lead=False)), COAX_CONNECTOR, "J2")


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
        "ref,variant,rationale\nC1,demo_cap,demo\n",
        encoding="utf-8",
    )
    (board / "bom" / "candidates.csv").write_text(
        "block,variant,vendor,sku,price_rub,stock,rationale\n"
        "cap_100n,demo_cap,on-hand,on-hand,0,1,demo\n",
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


def _lib_symbol(name: str):
    root = parse((FIXTURES / name).read_text(encoding="utf-8"))
    lib = first_child(root, "lib_symbols")
    assert lib is not None
    symbols = child_lists(lib, "symbol")
    assert symbols
    return symbols[0]


def test_ic_pin_numbers_hidden_fixture_fails() -> None:
    with pytest.raises(SymbolStyleError, match="visible"):
        check_symbol(_lib_symbol("ic_pin_numbers_hidden.kicad_sch"), IC, "U1")


def test_ic_pin_numbers_visible_fixture_passes() -> None:
    check_symbol(_lib_symbol("ic_pin_numbers_visible.kicad_sch"), IC, "U1")


def test_passive_pin_numbers_visible_fixture_fails() -> None:
    with pytest.raises(SymbolStyleError, match="hidden"):
        check_symbol(_lib_symbol("passive_pin_numbers_visible.kicad_sch"), RESISTOR, "R1")


def test_capacitor_lead_gap_fixture_fails() -> None:
    with pytest.raises(SymbolStyleError, match=r"gap|lead"):
        check_symbol(_lib_symbol("cap_lead_gap.kicad_sch"), CAPACITOR, "C1")


def test_unclassified_symbol_lead_gap_fails() -> None:
    with pytest.raises(SymbolStyleError, match=r"gap|lead"):
        check_symbol(_lib_symbol("cap_lead_gap.kicad_sch"), "unknown", "U1")


def test_pin_name_outside_body_fixture_fails() -> None:
    with pytest.raises(SymbolStyleError, match="pin name"):
        check_symbol(_lib_symbol("pin_name_outside_body.kicad_sch"), IC, "U1")


def test_polarity_outside_triangle_fixture_fails() -> None:
    with pytest.raises(SymbolStyleError, match=r"polarity|triangle"):
        check_symbol(_lib_symbol("polarity_outside_triangle.kicad_sch"), OPAMP, "U1")


def _opamp_with_supply(positive_y: float, negative_y: float) -> str:
    def supply(pin_name: str, number: str, y: float) -> str:
        angle = 270 if y > 0 else 90
        return (
            f"(pin power_in line (at -2.54 {y} {angle}) (length 3.81)"
            f' (name "{pin_name}" (effects (font (size 1.27 1.27))))'
            f' (number "{number}" (effects (font (size 1.27 1.27)))))'
        )

    return (
        '(symbol "test:OPAMP"'
        ' (symbol "OPAMP_0_1"'
        " (polyline (pts (xy -5.08 5.08) (xy 5.08 0) (xy -5.08 -5.08) (xy -5.08 5.08))"
        " (stroke (width 0.254) (type default)) (fill (type none)))"
        ' (text "+" (at -4 2.54 0) (effects (font (size 1.27 1.27))))'
        ' (text "-" (at -4 -2.54 0) (effects (font (size 1.27 1.27)))))'
        ' (symbol "OPAMP_1_1"'
        " (pin input line (at -7.62 2.54 0) (length 2.54)"
        ' (name "+" (effects (font (size 1.27 1.27))))'
        ' (number "3" (effects (font (size 1.27 1.27)))))'
        " (pin input line (at -7.62 -2.54 0) (length 2.54)"
        ' (name "-" (effects (font (size 1.27 1.27))))'
        ' (number "2" (effects (font (size 1.27 1.27)))))'
        " (pin output line (at 7.62 0 180) (length 2.54)"
        ' (name "~" (effects (font (size 1.27 1.27))))'
        ' (number "1" (effects (font (size 1.27 1.27)))))'
        f" {supply('V+', '8', positive_y)}"
        f" {supply('V-', '4', negative_y)}))"
    )


def test_opamp_supply_pins_positive_above_negative_passes() -> None:
    check_symbol(parse(_opamp_with_supply(7.62, -7.62)), OPAMP, "U1")


def test_opamp_supply_pins_inverted_fail() -> None:
    with pytest.raises(SymbolStyleError, match="supply pin orientation is inverted"):
        check_symbol(parse(_opamp_with_supply(-7.62, 7.62)), OPAMP, "U1")


def _fuse(through: bool = True, hidden: bool = True, rectangular: bool = True) -> str:
    pin_numbers = "(pin_numbers (hide yes))" if hidden else ""
    body = ""
    if rectangular:
        body += (
            "(rectangle (start -0.762 -2.54) (end 0.762 2.54)"
            " (stroke (width 0.254) (type default)) (fill (type none)))"
        )
    if through:
        body += f"(polyline (pts (xy 0 2.54) (xy 0 -2.54)) {_PLATE_STROKE})"
    pins = (
        '(symbol "FUSE_1_1"'
        ' (pin passive line (at 0 3.81 270) (length 1.27) (name "~") (number "1"))'
        ' (pin passive line (at 0 -3.81 90) (length 1.27) (name "~") (number "2")))'
    )
    return f'(symbol "local:FUSE" {pin_numbers} (symbol "FUSE_0_1" {body}) {pins})'


def test_iec_fuse_passes() -> None:
    check_symbol(parse(_fuse()), FUSE, "F1")


def test_bare_rectangle_fuse_fails() -> None:
    with pytest.raises(SymbolStyleError, match="through-line"):
        check_symbol(parse(_fuse(through=False)), FUSE, "F1")


def test_fuse_pin_numbers_must_be_hidden() -> None:
    with pytest.raises(SymbolStyleError, match="pin numbering must be hidden"):
        check_symbol(parse(_fuse(hidden=False)), FUSE, "F1")


def _switch(rectangular: bool = False, hidden: bool = True) -> str:
    pin_numbers = "(pin_numbers (hide yes))" if hidden else ""
    stroke = "(stroke (width 0.254) (type default))"
    body = (
        f"(circle (center -2.032 0) (radius 0.508) {stroke} (fill (type none)))"
        f"(circle (center 2.032 0) (radius 0.508) {stroke} (fill (type none)))"
        f"(polyline (pts (xy -2.54 1.27) (xy 2.54 1.27)) {stroke} (fill (type none)))"
    )
    if rectangular:
        body += (
            "(rectangle (start -2.54 -2.54) (end 2.54 2.54)"
            " (stroke (width 0.254) (type default)) (fill (type none)))"
        )
    pins = (
        '(symbol "SW_1_1"'
        ' (pin passive line (at -5.08 0 0) (length 2.54) (name "1") (number "1"))'
        ' (pin passive line (at 5.08 0 180) (length 2.54) (name "2") (number "2")))'
    )
    return f'(symbol "local:SW" {pin_numbers} (symbol "SW_0_1" {body}) {pins})'


def test_pushbutton_switch_passes() -> None:
    check_symbol(parse(_switch()), SWITCH, "SW1")


def test_rectangular_switch_fails() -> None:
    with pytest.raises(SymbolStyleError, match="rectangle"):
        check_symbol(parse(_switch(rectangular=True)), SWITCH, "SW1")


def test_switch_pin_numbers_must_be_hidden() -> None:
    with pytest.raises(SymbolStyleError, match="pin numbering must be hidden"):
        check_symbol(parse(_switch(hidden=False)), SWITCH, "SW1")


def _transistor(rectangular: bool = False, hidden: bool = True) -> str:
    pin_numbers = "(pin_numbers (hide yes))" if hidden else ""
    stroke = "(stroke (width 0.254) (type default))"
    body = (
        f"(polyline (pts (xy -2.54 0) (xy 0.254 0)) {stroke} (fill (type none)))"
        f"(polyline (pts (xy 0.254 1.905) (xy 0.254 -1.905)) {stroke} (fill (type none)))"
        f"(polyline (pts (xy 2.54 2.54) (xy 2.54 -2.54)) {stroke} (fill (type none)))"
    )
    if rectangular:
        body += (
            "(rectangle (start -3.81 -3.81) (end 3.81 3.81)"
            " (stroke (width 0.254) (type default)) (fill (type none)))"
        )
    pins = (
        '(symbol "NMOS_1_1"'
        ' (pin input line (at -5.08 0 0) (length 2.54) (name "G") (number "1"))'
        ' (pin passive line (at 2.54 -5.08 90) (length 2.54) (name "S") (number "2"))'
        ' (pin passive line (at 2.54 5.08 270) (length 2.54) (name "D") (number "3")))'
    )
    return f'(symbol "local:NMOS" {pin_numbers} (symbol "NMOS_0_1" {body}) {pins})'


def test_mosfet_transistor_passes() -> None:
    check_symbol(parse(_transistor()), TRANSISTOR, "Q1")


def test_rectangular_transistor_fails() -> None:
    with pytest.raises(SymbolStyleError, match="rectangle"):
        check_symbol(parse(_transistor(rectangular=True)), TRANSISTOR, "Q1")


def test_transistor_pin_numbers_must_be_hidden() -> None:
    with pytest.raises(SymbolStyleError, match="pin numbers must be hidden"):
        check_symbol(parse(_transistor(hidden=False)), TRANSISTOR, "Q1")


def _thyristor(rectangular: bool = False) -> str:
    stroke = "(stroke (width 0.254) (type default))"
    body = (
        f"(polyline (pts (xy -1.27 1.27) (xy 1.27 1.27) (xy 0 -1.27) (xy -1.27 1.27)) {stroke})"
        f"(polyline (pts (xy -1.27 -1.27) (xy 1.27 -1.27)) {stroke})"
        f"(polyline (pts (xy 0 1.27) (xy 0 -1.27)) {stroke})"
        f"(polyline (pts (xy -1.27 -2.54) (xy -0.635 -1.27)) {stroke})"
    )
    if rectangular:
        body += (
            "(rectangle (start -3.81 -3.81) (end 3.81 3.81)"
            " (stroke (width 0.254) (type default)) (fill (type none)))"
        )
    pins = (
        '(symbol "SCR_1_1"'
        ' (pin passive line (at 0 -3.81 90) (length 2.54) (name "K") (number "1"))'
        ' (pin input line (at -3.81 -2.54 0) (length 2.54) (name "G") (number "2"))'
        ' (pin passive line (at 0 3.81 270) (length 2.54) (name "A") (number "3")))'
    )
    return f'(symbol "local:SCR" (symbol "SCR_0_1" {body}) {pins})'


def test_scr_thyristor_passes() -> None:
    check_symbol(parse(_thyristor()), THYRISTOR, "Q3")


def test_rectangular_thyristor_fails() -> None:
    with pytest.raises(SymbolStyleError, match="rectangle"):
        check_symbol(parse(_thyristor(rectangular=True)), THYRISTOR, "Q3")


def _zener(rectangular: bool = False) -> str:
    stroke = "(stroke (width 0.254) (type default))"
    body = (
        f"(polyline (pts (xy -1.27 0) (xy 1.27 1.27) (xy 1.27 -1.27) (xy -1.27 0)) {stroke})"
        f"(polyline (pts (xy -1.27 -1.27) (xy -1.27 1.27)) {stroke})"
    )
    if rectangular:
        body += (
            "(rectangle (start -2.54 -2.54) (end 2.54 2.54)"
            " (stroke (width 0.254) (type default)) (fill (type none)))"
        )
    pins = (
        '(symbol "ZENER3_1_1"'
        ' (pin passive line (at -3.81 0 0) (length 2.54) (name "~") (number "1"))'
        ' (pin passive line (at 3.81 0 180) (length 2.54) (name "~") (number "2")))'
    )
    return f'(symbol "local:ZENER3" (pin_numbers (hide yes)) (symbol "ZENER3_0_1" {body}) {pins})'


def test_zener_diode_passes() -> None:
    check_symbol(parse(_zener()), ZENER, "D4")


def test_rectangular_zener_fails() -> None:
    with pytest.raises(SymbolStyleError, match="rectangle"):
        check_symbol(parse(_zener(rectangular=True)), ZENER, "D4")
