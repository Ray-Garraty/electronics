from __future__ import annotations

from harness.gates.sexpr import Node, child_lists, child_value, first_child, parse, scalar
from harness.stages.symbol_units import merge_power_units

OPAMP = """(kicad_sch
  (version 20250114)
  (lib_symbols
    (symbol "local:OPAMP"
      (symbol "OPAMP_1_1"
        (pin input line (at -7.62 2.54 0) (length 2.54)
          (name "+" (effects (font (size 1.27 1.27))))
          (number "3" (effects (font (size 1.27 1.27)))))
        (pin input line (at -7.62 -2.54 0) (length 2.54)
          (name "-" (effects (font (size 1.27 1.27))))
          (number "2" (effects (font (size 1.27 1.27)))))
        (pin output line (at 7.62 0 180) (length 2.54)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27))))))
      (symbol "OPAMP_2_1"
        (pin input line (at -7.62 2.54 0) (length 2.54)
          (name "+" (effects (font (size 1.27 1.27))))
          (number "5" (effects (font (size 1.27 1.27))))))
      (symbol "OPAMP_3_1"
        (pin power_in line (at -2.54 7.62 270) (length 3.81)
          (name "V+" (effects (font (size 1.27 1.27))))
          (number "8" (effects (font (size 1.27 1.27)))))
        (pin power_in line (at -2.54 -7.62 90) (length 3.81)
          (name "V-" (effects (font (size 1.27 1.27))))
          (number "4" (effects (font (size 1.27 1.27))))))))
  (symbol (lib_id "local:OPAMP") (unit 1))
  (symbol (lib_id "local:OPAMP") (unit 3)))
"""


def _lib_symbol(merged: str) -> Node:
    root = parse(merged)
    lib = first_child(root, "lib_symbols")
    assert lib is not None
    symbols = child_lists(lib, "symbol")
    assert len(symbols) == 1
    return symbols[0]


def _unit(symbol: Node, name: str) -> Node:
    for sub in child_lists(symbol, "symbol"):
        if scalar(sub, 1) == name:
            return sub
    raise AssertionError(f"missing sub-symbol {name}")


def _pin(unit: Node, number: str) -> Node:
    for pin in child_lists(unit, "pin"):
        if child_value(pin, "number") == number:
            return pin
    raise AssertionError(f"missing pin {number}")


def _pin_at(pin: Node) -> tuple[float, float, int]:
    at = first_child(pin, "at")
    assert at is not None
    return float(scalar(at, 1) or 0), float(scalar(at, 2) or 0), int(scalar(at, 3) or 0)


def test_merged_power_unit_keeps_supply_pins_in_place() -> None:
    merged = merge_power_units(OPAMP)
    symbol = _lib_symbol(merged)
    assert [scalar(sub, 1) for sub in child_lists(symbol, "symbol")] == [
        "OPAMP_1_1",
        "OPAMP_2_1",
    ]
    unit = _unit(symbol, "OPAMP_1_1")
    assert _pin_at(_pin(unit, "8")) == (-2.54, 7.62, 270)
    assert _pin_at(_pin(unit, "4")) == (-2.54, -7.62, 90)


def test_merged_power_unit_drops_the_removed_unit_instance() -> None:
    merged = merge_power_units(OPAMP)
    root = parse(merged)
    placed = child_lists(root, "symbol")
    assert len(placed) == 1
    assert child_value(placed[0], "lib_id") == "local:OPAMP"


def _cache_from_schematic(text: str) -> str:
    start = text.index('    (symbol "local:OPAMP"')
    end = text.index("\n  (symbol (lib_id", start)
    inner = text[start:end]
    assert inner.endswith(")")
    symbol = inner[:-1].replace('"local:OPAMP"', '"OPAMP"', 1)
    return f"(kicad_symbol_lib\n  (version 20241209)\n{symbol}\n)\n"


def test_merge_power_units_accepts_kicad_symbol_lib_cache() -> None:
    merged = merge_power_units(_cache_from_schematic(OPAMP))
    root = parse(merged)
    assert merged.startswith("(kicad_symbol_lib")
    symbols = [symbol for symbol in child_lists(root, "symbol") if scalar(symbol, 1) == "OPAMP"]
    assert len(symbols) == 1
    assert [scalar(sub, 1) for sub in child_lists(symbols[0], "symbol")] == [
        "OPAMP_1_1",
        "OPAMP_2_1",
    ]
