"""Copperhead input adapter for Stage 3 schematic generation.

Reads the committed canonical circuit and drawing intent, validates the
deterministic date metadata (plan 019 RD-4) and writes the copperhead draft
repository inputs: the intent JSON, the symbol cache and the repository
configuration (plan 019 RD-6).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import cast

import yaml

from harness.common.paths import SCHEMATIC_PATH
from harness.gates.circuit import CanonicalCircuit, CircuitError, ResolvedPart, load_circuit
from harness.schemas.manifest import (
    SCHEMATIC_LAYOUT_SCHEMA,
    ManifestError,
    validate_document,
)
from harness.stages.schematic_placement import (
    SchematicPlacementError,
    validate_placement_plan,
)
from harness.stages.symbol_units import SymbolMergeError, merge_power_units

LAYOUT_PATH = Path("design") / "schematic_layout.yaml"
INTENT_PATH = Path("design") / "schematic.intent.json"
SYMBOL_CACHE_PATH = Path("sym-lib-cache") / "local.kicad_sym"
SUBSYSTEMS_PATH = Path("docs") / "SUBSYSTEMS.md"
CONFIG_PATH = Path(".copperhead") / "config.json"
_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class CopperheadInputError(Exception):
    """The committed board inputs cannot be converted to a copperhead intent."""


def _load_layout(board_root: Path) -> dict[str, object]:
    path = board_root / LAYOUT_PATH
    if not path.is_file():
        raise CopperheadInputError(f"stage3: {LAYOUT_PATH.as_posix()} is missing")
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError) as exc:
        raise CopperheadInputError(
            f"stage3: {LAYOUT_PATH.as_posix()} cannot be read: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise CopperheadInputError(f"stage3: {LAYOUT_PATH.as_posix()} must be a mapping")
    document = cast(dict[str, object], raw)
    try:
        validate_document(document, SCHEMATIC_LAYOUT_SCHEMA, LAYOUT_PATH.as_posix())
    except ManifestError as exc:
        raise CopperheadInputError(str(exc)) from exc
    return document


def load_layout(board_root: Path) -> dict[str, object]:
    return _load_layout(board_root)


def _layout_date(document: Mapping[str, object]) -> str:
    raw = document.get("date")
    if not isinstance(raw, str) or not raw:
        raise CopperheadInputError(
            f"stage3: {LAYOUT_PATH.as_posix()} date is missing; add date: YYYY-MM-DD"
        )
    if _DATE_PATTERN.fullmatch(raw) is None:
        raise CopperheadInputError(
            f"stage3: {LAYOUT_PATH.as_posix()} date '{raw}' must be YYYY-MM-DD"
        )
    try:
        date.fromisoformat(raw)
    except ValueError as exc:
        raise CopperheadInputError(
            f"stage3: {LAYOUT_PATH.as_posix()} date '{raw}' is not a valid calendar date"
        ) from exc
    return raw


def _layout_groups(sheets: object, parts: Mapping[str, ResolvedPart]) -> dict[str, list[str]]:
    if not isinstance(sheets, dict) or not sheets:
        raise CopperheadInputError(
            f"stage3: {LAYOUT_PATH.as_posix()} sheets must map a group to a non-empty ref list"
        )
    groups: dict[str, list[str]] = {}
    seen: dict[str, str] = {}
    for raw_group, raw_refs in cast(dict[object, object], sheets).items():
        if not isinstance(raw_group, str) or not raw_group:
            raise CopperheadInputError(
                f"stage3: {LAYOUT_PATH.as_posix()} sheets has an invalid group name"
            )
        if not isinstance(raw_refs, list):
            raise CopperheadInputError(
                f"stage3: {LAYOUT_PATH.as_posix()} sheet '{raw_group}' must be a list of refs"
            )
        refs: list[str] = []
        for entry in cast(list[object], raw_refs):
            if not isinstance(entry, str) or not entry:
                raise CopperheadInputError(
                    f"stage3: {LAYOUT_PATH.as_posix()} sheet '{raw_group}' has a non-string ref"
                )
            if entry in seen:
                raise CopperheadInputError(
                    f"stage3: part '{entry}' appears in sheets '{seen[entry]}' and '{raw_group}'"
                )
            if entry not in parts:
                raise CopperheadInputError(
                    f"stage3: {LAYOUT_PATH.as_posix()} sheet '{raw_group}' "
                    f"names unknown part '{entry}'"
                )
            seen[entry] = raw_group
            refs.append(entry)
        groups[raw_group] = refs
    missing = sorted(set(parts) - set(seen))
    if missing:
        raise CopperheadInputError(
            f"stage3: {LAYOUT_PATH.as_posix()} has no sheet group for parts: " + ", ".join(missing)
        )
    return groups


def _embedded_symbols(schematic_text: str) -> dict[str, str]:
    from harness.stages.circuit_source import (
        CircuitGenerationError,
        container_bounds,
        direct_symbol_blocks,
    )

    try:
        start, end = container_bounds(schematic_text, "lib_symbols")
        if start < 0:
            raise CopperheadInputError("stage3: schematic has no lib_symbols block")
        return dict(direct_symbol_blocks(schematic_text[start:end]))
    except CircuitGenerationError as exc:
        raise CopperheadInputError(f"stage3: {exc}") from exc


def _standalone_symbol(board_root: Path, symbol: str) -> str | None:
    from harness.stages.circuit_source import (
        CircuitGenerationError,
        container_bounds,
        direct_symbol_blocks,
    )

    short = symbol.rsplit(":", 1)[-1] if ":" in symbol else symbol
    path = board_root / "design" / f"{short}.kicad_sym"
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CopperheadInputError(
            f"stage3: standalone symbol snapshot '{path}' cannot be read: {exc}"
        ) from exc
    try:
        start, end = container_bounds(text, "kicad_symbol_lib")
        if start < 0:
            raise CopperheadInputError(
                f"stage3: standalone symbol snapshot '{path}' has no kicad_symbol_lib block"
            )
        blocks = dict(direct_symbol_blocks(text[start:end]))
    except CircuitGenerationError as exc:
        raise CopperheadInputError(
            f"stage3: standalone symbol snapshot '{path}' is malformed: {exc}"
        ) from exc
    block = blocks.get(symbol)
    if block is None:
        block = blocks.get(short)
    if block is None:
        raise CopperheadInputError(
            f"stage3: standalone symbol snapshot '{path}' has no symbol '{symbol}'"
        )
    return block


def _resolved_symbols(
    board_root: Path,
    required: set[str],
    embedded: Mapping[str, str],
) -> dict[str, str]:
    resolved: dict[str, str] = {}
    for symbol in sorted(required):
        standalone = _standalone_symbol(board_root, symbol)
        if standalone is not None:
            resolved[symbol] = standalone
            continue
        block = embedded.get(symbol)
        if block is None:
            raise CopperheadInputError(f"stage3: schematic has no embedded symbol '{symbol}'")
        resolved[symbol] = block
    return resolved


def _symbol_cache(required: set[str], symbols: Mapping[str, str]) -> str:
    blocks: list[str] = []
    names: list[str] = []
    for symbol in sorted(required):
        block = symbols.get(symbol)
        if block is None:
            raise CopperheadInputError(f"stage3: schematic has no embedded symbol '{symbol}'")
        short = symbol.rsplit(":", 1)[-1] if ":" in symbol else symbol
        old = f'(symbol "{symbol}"'
        if block.startswith(old):
            block = block.replace(old, f'(symbol "{short}"', 1)
        elif not block.startswith(f'(symbol "{short}"'):
            raise CopperheadInputError(f"stage3: symbol block '{symbol}' has an unexpected header")
        if short in names:
            raise CopperheadInputError(
                f"stage3: duplicate symbol cache name '{short}' for '{symbol}'"
            )
        names.append(short)
        blocks.append(block)
    cache = (
        '(kicad_symbol_lib\n\t(version 20241209)\n\t(generator "pcb-harness")\n'
        + "\n".join(blocks)
        + "\n)\n"
    )
    try:
        return merge_power_units(cache)
    except SymbolMergeError as exc:
        raise CopperheadInputError(str(exc)) from exc


def _intent(
    circuit: CanonicalCircuit,
    groups: Mapping[str, list[str]],
    date_text: str,
) -> dict[str, object]:
    group_of = {ref: group for group, refs in groups.items() for ref in refs}
    parts = [
        {
            "ref": ref,
            "libId": part.symbol,
            "value": part.value,
            "footprint": part.footprint,
            "group": group_of[ref],
        }
        for ref, part in sorted(circuit.parts.items())
    ]
    nets: list[dict[str, object]] = []
    for name, nodes in circuit.nets.items():
        entry: dict[str, object] = {
            "name": name,
            "pins": [f"{ref}.{pin}" for ref, pin in nodes],
        }
        if name in circuit.rails:
            entry["kind"] = "ground" if circuit.rails[name] == "gnd" else "power"
        nets.append(entry)
    no_connect = [f"{ref}.{pin}" for ref, pin in sorted(circuit.no_connects)]
    return {
        "version": 1,
        "parts": parts,
        "nets": nets,
        "noConnect": no_connect,
        "hints": {
            "groupOrder": list(groups),
            "paper": "A3",
            "date": date_text,
        },
    }


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def build_intent(board_root: Path, work_dir: Path) -> Path:
    """Write copperhead repository inputs for ``board_root`` into ``work_dir``."""
    board = board_root.resolve()
    layout = _load_layout(board)
    date_text = _layout_date(layout)
    repo_root = board.parents[1]
    try:
        circuit = load_circuit(repo_root, board)
    except CircuitError as exc:
        raise CopperheadInputError(str(exc)) from exc
    groups = _layout_groups(layout.get("sheets"), circuit.parts)
    try:
        validate_placement_plan(layout, groups, circuit)
    except SchematicPlacementError as exc:
        raise CopperheadInputError(str(exc)) from exc
    schematic_path = board / SCHEMATIC_PATH
    try:
        schematic_text = schematic_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CopperheadInputError(
            f"stage3: {SCHEMATIC_PATH.as_posix()} cannot be read: {exc}"
        ) from exc
    required = {part.symbol for part in circuit.parts.values()}
    embedded = _embedded_symbols(schematic_text)
    resolved = _resolved_symbols(board, required, embedded)
    cache_text = _symbol_cache(required, resolved)
    intent_text = json.dumps(_intent(circuit, groups, date_text), indent=2) + "\n"
    work = work_dir.resolve()
    _write(work / INTENT_PATH, intent_text)
    _write(work / SYMBOL_CACHE_PATH, cache_text)
    _write(
        work / SUBSYSTEMS_PATH,
        "# Subsystems\n\n" + "\n\n".join(f"## {group}" for group in groups) + "\n",
    )
    _write(
        work / CONFIG_PATH,
        json.dumps(
            {"schematic": "design/schematic.kicad_sch", "board": None, "docs": "docs/"},
            indent=2,
        )
        + "\n",
    )
    return work / INTENT_PATH


__all__ = [
    "CONFIG_PATH",
    "INTENT_PATH",
    "LAYOUT_PATH",
    "SUBSYSTEMS_PATH",
    "SYMBOL_CACHE_PATH",
    "CopperheadInputError",
    "build_intent",
]
