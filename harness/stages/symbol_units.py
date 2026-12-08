"""Merge a multi-unit part's power-only unit into its first unit.

KiCad symbols often carry the supply pins in a separate unit (for example
``TLC4502`` unit 3 holds ``V+``/``V-``). The drawing contract puts those pins on
the signal unit so the rails hang directly on the symbol, instead of a detached
power block. The transform is textual and deterministic: whole balanced
S-expression blocks are moved, never retyped.
"""

from __future__ import annotations

import re

_GATE = "Stage 3"
_UNIT = re.compile(r"_(\d+)_(\d+)$")


class SymbolMergeError(Exception):
    """The embedded symbols cannot be merged without breaking the drawing."""


def _match_paren(source: str, start: int) -> int:
    depth = 0
    quoted = False
    escaped = False
    for index in range(start, len(source)):
        character = source[index]
        if quoted:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
            continue
        if character == '"':
            quoted = True
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return index + 1
    raise SymbolMergeError(f"{_GATE}: unterminated S-expression block")


def _sub_symbols(block: str) -> list[tuple[str, int, int]]:
    found: list[tuple[str, int, int]] = []
    for match in re.finditer(r'\(symbol\s+"([^"]+)"', block):
        start = match.start()
        end = _match_paren(block, start)
        found.append((match.group(1), start, end))
    return found


def _pin_kinds(block: str) -> list[str]:
    return re.findall(r"\(pin\s+(\w+)", block)


def _flip_vertical(block: str) -> str:
    """Mirror the copied power pins across the host unit's horizontal axis."""

    def flip(match: re.Match[str]) -> str:
        x, y, angle = match.group(1), float(match.group(2)), match.group(3)
        rotated = {"90": "270", "270": "90"}.get(angle, angle)
        return f"(at {x} {-y:g} {rotated})"

    return re.sub(r"\(at\s+([-0-9.]+)\s+([-0-9.]+)\s+(\d+)\)", flip, block)


def _find_power_unit(by_unit: dict[int, tuple[str, int, int]], lib_block: str) -> int | None:
    for unit, (_name, start, end) in by_unit.items():
        if unit in (0, 1):
            continue
        kinds = _pin_kinds(lib_block[start:end])
        if kinds and all(kind in ("power_in", "power_out") for kind in kinds):
            return unit
    return None


def _merge_library(lib_block: str) -> tuple[str, int | None]:
    subs = _sub_symbols(lib_block)
    if len(subs) < 2:
        return lib_block, None
    by_unit: dict[int, tuple[str, int, int]] = {}
    for name, start, end in subs:
        match = _UNIT.search(name)
        if match:
            by_unit[int(match.group(1))] = (name, start, end)
    if 1 not in by_unit:
        return lib_block, None
    power_unit = _find_power_unit(by_unit, lib_block)
    if power_unit is None:
        return lib_block, None
    power_name, pstart, pend = by_unit[power_unit]
    power_text = lib_block[pstart:pend]
    header_end = power_text.find("\n")
    if header_end < 0:
        raise SymbolMergeError(f"{_GATE}: power unit has no body")
    inner = power_text[header_end + 1 : -1].rstrip()
    inner = _flip_vertical(inner)
    _, ustart, uend = by_unit[1]
    unit_text = lib_block[ustart:uend]
    merged_unit = unit_text[:-1].rstrip() + "\n" + inner + "\n      )"
    updated = lib_block[:ustart] + merged_unit + lib_block[uend:]
    for name, start, end in _sub_symbols(updated):
        if name == power_name:
            return updated[:start] + updated[end:], power_unit
    raise SymbolMergeError(f"{_GATE}: merged power unit '{power_name}' disappeared")


def _remove_power_instances(text: str, power_units: dict[str, int]) -> str:
    lib_symbols_start = text.find("(lib_symbols")
    lib_end = _match_paren(text, lib_symbols_start)
    out = [text[:lib_end]]
    tail = text[lib_end:]
    index = 0
    while True:
        match = re.search(r"\(symbol\b", tail[index:])
        if match is None:
            out.append(tail[index:])
            break
        start = index + match.start()
        end = _match_paren(tail, start)
        block = tail[start:end]
        lib = re.search(r'\(lib_id\s+"([^"]+)"', block)
        unit = re.search(r"\(unit\s+(\d+)\)", block)
        drop = (
            lib is not None
            and unit is not None
            and power_units.get(lib.group(1)) == int(unit.group(1))
        )
        if not drop:
            out.append(tail[index:start])
            out.append(block)
        index = end
    return "".join(out)


def merge_power_units(text: str) -> str:
    """Move every power-only unit into unit 1 of the same embedded symbol."""
    start = text.find("(lib_symbols")
    if start < 0:
        return text
    end = _match_paren(text, start)
    block = text[start:end]
    power_units: dict[str, int] = {}
    rebuilt: list[str] = []
    cursor = 0
    for match in re.finditer(r'\(symbol\s+"([^"]+)"', block):
        if match.start() < cursor:
            continue
        name = match.group(1)
        symbol_start = match.start()
        symbol_end = _match_paren(block, symbol_start)
        symbol_text = block[symbol_start:symbol_end]
        merged, power_unit = _merge_library(symbol_text)
        rebuilt.append(block[cursor:symbol_start])
        rebuilt.append(merged)
        cursor = symbol_end
        if power_unit is not None:
            power_units[name] = power_unit
    rebuilt.append(block[cursor:])
    merged_block = "".join(rebuilt)
    if not power_units:
        return text
    result = text[:start] + merged_block + text[end:]
    return _remove_power_instances(result, power_units)
