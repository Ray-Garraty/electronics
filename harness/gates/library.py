from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from harness.gates.bom import BomError, load_selected
from harness.gates.catalog import CatalogError, Variant, load_variant
from harness.gates.sexpr import (
    Node,
    SexprError,
    child_lists,
    child_value,
    first_child,
    head,
    iter_lists,
    parse,
    scalar,
)

GATE = "G-Lib"
SCHEMATIC_PATH = Path("design") / "schematic.kicad_sch"


class LibraryError(Exception):
    """A placed schematic symbol does not match the approved catalog variant."""


@dataclass(frozen=True)
class PlacedPart:
    reference: str
    lib_id: str
    footprint: str
    unit: int


@dataclass(frozen=True)
class Schematic:
    parts: tuple[PlacedPart, ...]
    lib_pins: Mapping[str, frozenset[str]]


@dataclass(frozen=True)
class GLibResult:
    placed: int
    selected: int
    local: int
    variants: Mapping[str, Variant]


def _property(node: Node, name: str) -> str:
    for entry in child_lists(node, "property"):
        if scalar(entry) == name:
            value = scalar(entry, 2)
            return value if value is not None else ""
    return ""


def _unit(node: Node) -> int:
    raw = child_value(node, "unit")
    if raw is None:
        return 1
    try:
        return int(raw)
    except ValueError as exc:
        raise LibraryError(f"{GATE}: placed symbol has non-integer unit '{raw}'") from exc


def _symbol_pins(node: Node, lib_id: str) -> frozenset[str]:
    pins: set[str] = set()
    for pin in iter_lists(node, "pin"):
        number = child_value(pin, "number")
        if number is None:
            raise LibraryError(f"{GATE}: embedded symbol '{lib_id}' has a pin without a number")
        pins.add(number)
    return frozenset(pins)


def _load_lib_symbols(root: Node) -> dict[str, frozenset[str]]:
    lib_pins: dict[str, frozenset[str]] = {}
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        return lib_pins
    for symbol in child_lists(lib_symbols, "symbol"):
        lib_id = scalar(symbol)
        if not lib_id:
            raise LibraryError(f"{GATE}: lib_symbols has a symbol without a name")
        lib_pins[lib_id] = _symbol_pins(symbol, lib_id)
    return lib_pins


def _placed_parts(root: Node) -> tuple[PlacedPart, ...]:
    parts: list[PlacedPart] = []
    for symbol in child_lists(root, "symbol"):
        lib_id = child_value(symbol, "lib_id")
        reference = _property(symbol, "Reference")
        if not reference or reference.startswith("#"):
            continue
        if not lib_id:
            raise LibraryError(
                f"{GATE}: placed part '{reference}' has no lib_id; embed a catalog symbol"
            )
        parts.append(
            PlacedPart(
                reference=reference,
                lib_id=lib_id,
                footprint=_property(symbol, "Footprint"),
                unit=_unit(symbol),
            )
        )
    return tuple(parts)


def _parse_file(path: Path) -> Node:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise LibraryError(f"{GATE}: schematic '{path}' cannot be read: {exc}") from exc
    try:
        root = parse(text)
    except SexprError as exc:
        raise LibraryError(f"{GATE}: schematic '{path}' is not valid S-expression: {exc}") from exc
    if head(root) != "kicad_sch":
        raise LibraryError(f"{GATE}: schematic '{path}' must start with a 'kicad_sch' list")
    return root


def _sheet_files(root: Node, parent: Path) -> tuple[Path, ...]:
    files: list[Path] = []
    for sheet in child_lists(root, "sheet"):
        name = _property(sheet, "Sheetfile")
        if not name:
            raise LibraryError(f"{GATE}: sheet in '{parent}' has no Sheetfile property")
        path = (parent.parent / name).resolve()
        if not path.is_file():
            raise LibraryError(f"{GATE}: sheet file '{name}' referenced by '{parent}' is missing")
        files.append(path)
    return tuple(files)


def _merge_lib_pins(
    target: dict[str, frozenset[str]],
    source: Mapping[str, frozenset[str]],
    path: Path,
) -> None:
    for lib_id, pins in source.items():
        existing = target.get(lib_id)
        if existing is not None and existing != pins:
            raise LibraryError(
                f"{GATE}: embedded symbol '{lib_id}' differs between sheets; "
                f"the snapshot in '{path}' is inconsistent"
            )
        target[lib_id] = pins


def _load_tree(path: Path, seen: set[Path]) -> Schematic:
    resolved = path.resolve()
    if resolved in seen:
        raise LibraryError(
            f"{GATE}: sheet '{path}' is included more than once or forms a cycle; "
            "the harness requires a single instantiation of each sheet file"
        )
    seen.add(resolved)
    root = _parse_file(resolved)
    parts = _placed_parts(root)
    lib_pins = _load_lib_symbols(root)
    for sheet_path in _sheet_files(root, resolved):
        child = _load_tree(sheet_path, seen)
        parts = parts + child.parts
        _merge_lib_pins(lib_pins, child.lib_pins, sheet_path)
    return Schematic(parts=parts, lib_pins=lib_pins)


def load_schematic(board_root: Path) -> Schematic:
    path = board_root / SCHEMATIC_PATH
    if not path.is_file():
        raise LibraryError(
            f"{GATE}: design/schematic.kicad_sch is missing; author the Stage 3 schematic"
        )
    schematic = _load_tree(path, set())
    if not schematic.parts:
        raise LibraryError(f"{GATE}: design/schematic.kicad_sch has no placed parts")
    return schematic


def _selected_map(board_root: Path) -> dict[str, str]:
    try:
        rows = load_selected(board_root)
    except BomError as exc:
        raise LibraryError(f"{GATE}: {exc}") from exc
    return {row.ref: row.variant for row in rows}


def _check_variant(part: PlacedPart, variant: Variant, pins: frozenset[str]) -> None:
    if part.lib_id != variant.symbol:
        raise LibraryError(
            f"{GATE}: {part.reference} uses symbol '{part.lib_id}', but variant "
            f"'{variant.id}' requires '{variant.symbol}'"
        )
    if part.footprint != variant.footprint:
        raise LibraryError(
            f"{GATE}: {part.reference} uses footprint '{part.footprint}', but variant "
            f"'{variant.id}' requires '{variant.footprint}'"
        )
    if pins != frozenset(variant.pin_map):
        raise LibraryError(
            f"{GATE}: {part.reference} embeds pins {sorted(pins)} but variant "
            f"'{variant.id}' pin_map covers {sorted(variant.pin_map)}"
        )


def _placed_by_ref(parts: tuple[PlacedPart, ...]) -> dict[str, list[PlacedPart]]:
    grouped: dict[str, list[PlacedPart]] = {}
    for part in parts:
        grouped.setdefault(part.reference, []).append(part)
    return grouped


def _check_placement_set(
    placed: Mapping[str, list[PlacedPart]],
    selected: Mapping[str, str],
    local: set[str],
) -> None:
    overlap = sorted(local & set(selected))
    if overlap:
        raise LibraryError(
            f"{GATE}: {', '.join(overlap)} is both BOM-selected and declared in "
            "board.yaml local_parts; choose one"
        )
    for ref in sorted(selected):
        if ref not in placed:
            raise LibraryError(
                f"{GATE}: BOM-selected part '{ref}' is not placed in design/schematic.kicad_sch"
            )
    for ref in sorted(placed):
        if ref not in selected and ref not in local:
            raise LibraryError(
                f"{GATE}: placed part '{ref}' is neither in bom/selected.csv nor in "
                "board.yaml local_parts"
            )


def _check_selected(
    repo_root: Path,
    schematic: Schematic,
    placed: Mapping[str, list[PlacedPart]],
    selected: Mapping[str, str],
) -> dict[str, Variant]:
    variants: dict[str, Variant] = {}
    for ref in sorted(selected):
        variant_id = selected[ref]
        try:
            variant = load_variant(repo_root, variant_id)
        except CatalogError as exc:
            raise LibraryError(f"{GATE}: {exc}") from exc
        variants[variant_id] = variant
        for part in placed[ref]:
            pins = schematic.lib_pins.get(part.lib_id)
            if pins is None:
                raise LibraryError(
                    f"{GATE}: {part.reference} references symbol '{part.lib_id}', which is "
                    "not embedded in lib_symbols; the schematic is not a self-contained snapshot"
                )
            _check_variant(part, variant, pins)
    return variants


def _check_local(
    schematic: Schematic,
    placed: Mapping[str, list[PlacedPart]],
    local: set[str],
) -> None:
    for ref in sorted(local):
        for part in placed.get(ref, []):
            if part.lib_id not in schematic.lib_pins:
                raise LibraryError(
                    f"{GATE}: local part '{ref}' references symbol '{part.lib_id}', which is "
                    "not embedded in lib_symbols"
                )


def check_g_lib(
    repo_root: Path,
    board_root: Path,
    local_parts: tuple[str, ...],
) -> GLibResult:
    schematic = load_schematic(board_root)
    selected = _selected_map(board_root)
    local = set(local_parts)
    placed = _placed_by_ref(schematic.parts)
    _check_placement_set(placed, selected, local)
    variants = _check_selected(repo_root, schematic, placed, selected)
    _check_local(schematic, placed, local)
    return GLibResult(
        placed=len(schematic.parts),
        selected=len(selected),
        local=len(local),
        variants=variants,
    )


__all__ = [
    "GATE",
    "SCHEMATIC_PATH",
    "GLibResult",
    "LibraryError",
    "PlacedPart",
    "Schematic",
    "check_g_lib",
    "load_schematic",
]
