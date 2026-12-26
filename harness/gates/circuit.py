"""Board-agnostic canonical circuit model and loader.

The per-board ``design/circuit.yaml`` is the authored topology source
(``README.md`` Stage 3, plan C1). This module validates it, resolves every part
against the component catalog or the board's local-part snapshots, and produces a
deterministic normalized model. The model is the input to netlist and schematic
generation (C3); it holds no board id, no copper and no coordinates.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import cast

import yaml

from harness.gates.catalog import CatalogError, Variant, load_variant
from harness.gates.netlist import Netlist, PinKey, normalize_net_name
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
from harness.schemas.manifest import CIRCUIT_SCHEMA, ManifestError, validate_document

CIRCUIT_RELPATH = Path("design") / "circuit.yaml"
BOARD_MANIFEST = "board.yaml"
SCHEMATIC_RELPATH = Path("design") / "schematic.kicad_sch"
SYMBOL_SUFFIX = ".kicad_sym"
PARAMS_FILENAME = "params.yaml"


class CircuitError(Exception):
    """The canonical circuit file cannot be parsed, resolved or validated."""


@dataclass(frozen=True)
class ResolvedPart:
    """A part with catalog/board facts resolved and a normalized pin map."""

    ref: str
    variant_id: str | None
    value: str
    symbol: str
    footprint: str
    pin_map: Mapping[str, str]

    @property
    def pins(self) -> frozenset[str]:
        return frozenset(self.pin_map)


@dataclass(frozen=True)
class CanonicalCircuit:
    """Deterministic topology model derived from ``design/circuit.yaml``."""

    schema_version: int
    title: str
    parts: Mapping[str, ResolvedPart]
    nets: Mapping[str, tuple[PinKey, ...]]
    no_connects: frozenset[PinKey]
    rails: Mapping[str, str]

    def component_pins(self) -> dict[str, frozenset[str]]:
        return {ref: part.pins for ref, part in self.parts.items()}

    def to_netlist(self) -> Netlist:
        """Return the normalized component/net partition for generation."""
        return Netlist(
            components=MappingProxyType(self.component_pins()),
            nets=MappingProxyType({name: frozenset(nodes) for name, nodes in self.nets.items()}),
        )


def _load_yaml(path: Path) -> object:
    if not path.is_file():
        raise CircuitError(f"circuit: {path} is missing; author the canonical circuit source")
    try:
        return cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as exc:
        raise CircuitError(f"circuit: {path} is not valid YAML: {exc}") from exc
    except OSError as exc:
        raise CircuitError(f"circuit: {path} cannot be read: {exc}") from exc


def _load_document(path: Path) -> dict[str, object]:
    raw = _load_yaml(path)
    if not isinstance(raw, dict):
        raise CircuitError(f"circuit: {path} must contain a mapping")
    return cast(dict[str, object], raw)


def _local_parts(board_root: Path) -> frozenset[str]:
    path = board_root / BOARD_MANIFEST
    if not path.is_file():
        raise CircuitError(f"circuit: {path} is missing; create the board manifest")
    document = _load_document(path)
    raw = document.get("local_parts", [])
    if not isinstance(raw, list):
        raise CircuitError(f"circuit: {path} has invalid local_parts")
    refs: list[str] = []
    for entry in cast(list[object], raw):
        if not isinstance(entry, str) or not entry:
            raise CircuitError(f"circuit: {path} has an invalid local_parts entry")
        refs.append(entry)
    return frozenset(refs)


def _catalog_value(repo_root: Path, variant: Variant) -> str:
    path = repo_root / "lib" / "components" / variant.id / PARAMS_FILENAME
    if path.is_file():
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            raise CircuitError(
                f"circuit: catalog parameters '{path}' cannot be read: {exc}"
            ) from exc
        if isinstance(raw, list):
            for entry in cast(list[object], raw):
                if not isinstance(entry, dict):
                    continue
                record = cast(dict[str, object], entry)
                value = record.get("raw")
                if record.get("id") == "value" and isinstance(value, str):
                    return value
    return variant.symbol.rsplit(":", 1)[-1]


def _symbol_pin_numbers(node: Node) -> frozenset[str]:
    pins: set[str] = set()
    for pin in iter_lists(node, "pin"):
        number = child_value(pin, "number")
        if number is None:
            raise CircuitError("circuit: a local symbol has a pin without a number")
        pins.add(number)
    if not pins:
        raise CircuitError("circuit: a local symbol has no pins")
    return frozenset(pins)


def _find_symbol(node: Node, symbol: str, source: Path) -> frozenset[str] | None:
    wanted = {symbol, symbol.rsplit(":", 1)[-1]}
    for entry in child_lists(node, "symbol"):
        name = scalar(entry)
        if name in wanted:
            return _symbol_pin_numbers(entry)
    return None


def _local_symbol_pins(board_root: Path, symbol: str) -> frozenset[str]:
    design = board_root / "design"
    snapshot = design / f"{symbol.rsplit(':', 1)[-1]}{SYMBOL_SUFFIX}"
    if snapshot.is_file():
        root = _parse_snapshot(snapshot)
        pins = _find_symbol(root, symbol, snapshot)
        if pins is not None:
            return pins
    schematic = board_root / SCHEMATIC_RELPATH
    if schematic.is_file():
        root = _parse_snapshot(schematic)
        lib_symbols = first_child(root, "lib_symbols")
        if lib_symbols is not None:
            pins = _find_symbol(lib_symbols, symbol, schematic)
            if pins is not None:
                return pins
    raise CircuitError(
        f"circuit: local part symbol '{symbol}' has no snapshot under "
        f"{design} or {schematic}; add the embedded symbol snapshot"
    )


def _parse_snapshot(path: Path) -> Node:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CircuitError(f"circuit: symbol snapshot '{path}' cannot be read: {exc}") from exc
    try:
        root = parse(text)
    except SexprError as exc:
        raise CircuitError(
            f"circuit: symbol snapshot '{path}' is not valid S-expression: {exc}"
        ) from exc
    if head(root) not in {"kicad_symbol_lib", "kicad_sch"}:
        raise CircuitError(f"circuit: symbol snapshot '{path}' has an unknown root")
    return root


def _pin_key(ref: str, pin: object, label: str) -> PinKey:
    if isinstance(pin, bool):
        raise CircuitError(f"circuit: {label} pin must be a string or integer")
    if isinstance(pin, int):
        return ref, str(pin)
    if isinstance(pin, str) and pin:
        return ref, pin
    raise CircuitError(f"circuit: {label} pin must be a non-empty string or integer")


def _numeric_key(pin: str) -> tuple[int, object]:
    return (0, int(pin)) if pin.isdigit() else (1, pin)


def _resolve_part(
    repo_root: Path,
    board_root: Path,
    ref: str,
    declaration: object,
    local_parts: frozenset[str],
) -> ResolvedPart:
    if isinstance(declaration, str):
        variant_id = declaration
        override = None
        local = ref in local_parts
    elif isinstance(declaration, dict):
        record = cast(dict[str, object], declaration)
        if record.get("local") is True:
            return _resolve_local(board_root, ref, record, local_parts)
        variant_id = record.get("variant")
        if not isinstance(variant_id, str) or not variant_id:
            raise CircuitError(f"circuit: part '{ref}' has no variant or local declaration")
        override = record.get("value")
        local = ref in local_parts
    else:
        raise CircuitError(f"circuit: part '{ref}' must be a variant id or a declaration")
    if local:
        raise CircuitError(
            f"circuit: part '{ref}' is declared in board.yaml local_parts but names a "
            "catalog variant; choose one"
        )
    try:
        variant = load_variant(repo_root, variant_id)
    except CatalogError as exc:
        raise CircuitError(f"circuit: part '{ref}': {exc}") from exc
    value = override if isinstance(override, str) else _catalog_value(repo_root, variant)
    return ResolvedPart(
        ref=ref,
        variant_id=variant_id,
        value=value,
        symbol=variant.symbol,
        footprint=variant.footprint,
        pin_map=MappingProxyType(
            dict(sorted(variant.pin_map.items(), key=lambda kv: _numeric_key(kv[0])))
        ),
    )


def _resolve_local(
    board_root: Path,
    ref: str,
    record: Mapping[str, object],
    local_parts: frozenset[str],
) -> ResolvedPart:
    if ref not in local_parts:
        raise CircuitError(f"circuit: local part '{ref}' is not declared in board.yaml local_parts")
    symbol = record.get("symbol")
    footprint = record.get("footprint")
    value = record.get("value")
    if not isinstance(symbol, str) or not isinstance(footprint, str) or not isinstance(value, str):
        raise CircuitError(f"circuit: local part '{ref}' needs value, symbol and footprint")
    pins = _local_symbol_pins(board_root, symbol)
    pin_map = {number: number for number in sorted(pins, key=_numeric_key)}
    return ResolvedPart(
        ref=ref,
        variant_id=None,
        value=value,
        symbol=symbol,
        footprint=footprint,
        pin_map=MappingProxyType(pin_map),
    )


def _resolve_parts(
    repo_root: Path,
    board_root: Path,
    raw_parts: Mapping[str, object],
    local_parts: frozenset[str],
) -> dict[str, ResolvedPart]:
    parts: dict[str, ResolvedPart] = {}
    for ref in sorted(raw_parts):
        parts[ref] = _resolve_part(repo_root, board_root, ref, raw_parts[ref], local_parts)
    return parts


def _normalized_nets(
    raw_nets: Mapping[str, object],
    parts: Mapping[str, ResolvedPart],
) -> tuple[dict[str, tuple[PinKey, ...]], dict[PinKey, str]]:
    nets: dict[str, set[PinKey]] = {}
    net_of_pin: dict[PinKey, str] = {}
    for name, raw_nodes in raw_nets.items():
        normalized = normalize_net_name(name)
        if not normalized:
            raise CircuitError("circuit: a net has an empty name")
        if normalized in nets:
            raise CircuitError(f"circuit: net '{normalized}' is declared more than once")
        if not isinstance(raw_nodes, list):
            raise CircuitError(f"circuit: net '{name}' must be a list of pins")
        nodes = nets.setdefault(normalized, set())
        for entry in cast(list[object], raw_nodes):
            if not isinstance(entry, dict):
                raise CircuitError(f"circuit: net '{name}' has a malformed pin reference")
            record = cast(dict[str, object], entry)
            ref = record.get("ref")
            if not isinstance(ref, str) or not ref:
                raise CircuitError(f"circuit: net '{name}' has a pin reference without a ref")
            key = _pin_key(ref, record.get("pin"), f"net '{name}'")
            _require_pin(parts, key, f"net '{name}'")
            if key in net_of_pin:
                raise CircuitError(
                    f"circuit: {key[0]} pin {key[1]} is in nets '{net_of_pin[key]}' "
                    f"and '{normalized}'"
                )
            net_of_pin[key] = normalized
            nodes.add(key)
    return (
        {name: tuple(sorted(nodes)) for name, nodes in sorted(nets.items())},
        net_of_pin,
    )


def _require_pin(parts: Mapping[str, ResolvedPart], key: PinKey, label: str) -> None:
    ref, pin = key
    part = parts.get(ref)
    if part is None:
        raise CircuitError(f"circuit: {label} names '{ref}', which is not a declared part")
    if pin not in part.pin_map:
        raise CircuitError(
            f"circuit: {label} names {ref} pin '{pin}', which is not in its pin map "
            f"{sorted(part.pin_map, key=_numeric_key)}"
        )


def _no_connects(
    raw: object,
    parts: Mapping[str, ResolvedPart],
    net_of_pin: Mapping[PinKey, str],
) -> frozenset[PinKey]:
    if raw is None:
        return frozenset()
    if not isinstance(raw, list):
        raise CircuitError("circuit: no_connect must be a list")
    pins: set[PinKey] = set()
    for entry in cast(list[object], raw):
        if not isinstance(entry, dict):
            raise CircuitError("circuit: no_connect has a malformed entry")
        record = cast(dict[str, object], entry)
        ref = record.get("ref")
        if not isinstance(ref, str) or not ref:
            raise CircuitError("circuit: no_connect entry has no ref")
        key = _pin_key(ref, record.get("pin"), "no_connect")
        _require_pin(parts, key, "no_connect")
        if key in net_of_pin:
            raise CircuitError(
                f"circuit: {key[0]} pin {key[1]} is both in net '{net_of_pin[key]}' "
                "and marked no-connect"
            )
        if key in pins:
            raise CircuitError(f"circuit: {key[0]} pin {key[1]} is marked no-connect twice")
        pins.add(key)
    return frozenset(pins)


def _accounted(
    parts: Mapping[str, ResolvedPart],
    net_of_pin: Mapping[PinKey, str],
    no_connects: frozenset[PinKey],
) -> None:
    for ref, part in parts.items():
        for pin in part.pin_map:
            key = (ref, pin)
            if key not in net_of_pin and key not in no_connects:
                raise CircuitError(
                    f"circuit: {ref} pin {pin} is neither in a net nor marked no-connect"
                )


def _rails(raw: object, nets: Mapping[str, tuple[PinKey, ...]]) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise CircuitError("circuit: rails must be a mapping")
    result: dict[str, str] = {}
    for name, kind in cast(dict[object, object], raw).items():
        if not isinstance(name, str) or not isinstance(kind, str):
            raise CircuitError("circuit: rails entries must map a net name to a kind")
        normalized = normalize_net_name(name)
        if normalized not in nets:
            raise CircuitError(f"circuit: rail '{name}' is not a declared net")
        result[normalized] = kind
    return dict(sorted(result.items()))


def _build_circuit(
    repo_root: Path,
    board_root: Path,
    document: Mapping[str, object],
    source: str,
    local_parts: frozenset[str] | None,
) -> CanonicalCircuit:
    try:
        validate_document(cast(dict[str, object], document), CIRCUIT_SCHEMA, source)
    except ManifestError as exc:
        raise CircuitError(f"circuit: {exc}") from exc
    schema_version = document["schema_version"]
    title = document.get("title", "")
    if not isinstance(schema_version, int) or isinstance(schema_version, bool):
        raise CircuitError("circuit: schema_version must be an integer")
    if not isinstance(title, str):
        raise CircuitError("circuit: title must be a string")
    raw_parts = document["parts"]
    raw_nets = document["nets"]
    if not isinstance(raw_parts, dict) or not isinstance(raw_nets, dict):
        raise CircuitError("circuit: parts and nets must be mappings")
    resolved_local = local_parts if local_parts is not None else _local_parts(board_root)
    parts = _resolve_parts(
        repo_root,
        board_root,
        cast(dict[str, object], raw_parts),
        resolved_local,
    )
    if not parts:
        raise CircuitError("circuit: the circuit declares no parts")
    nets, net_of_pin = _normalized_nets(cast(dict[str, object], raw_nets), parts)
    if not nets:
        raise CircuitError("circuit: the circuit declares no nets")
    no_connects = _no_connects(document.get("no_connect"), parts, net_of_pin)
    _accounted(parts, net_of_pin, no_connects)
    rails = _rails(document.get("rails"), nets)
    return CanonicalCircuit(
        schema_version=schema_version,
        title=title,
        parts=MappingProxyType(parts),
        nets=MappingProxyType(nets),
        no_connects=no_connects,
        rails=MappingProxyType(rails),
    )


def load_circuit_document(
    repo_root: Path,
    board_root: Path,
    document: Mapping[str, object],
    *,
    source: str = "design/circuit.yaml",
    local_parts: frozenset[str] | None = None,
) -> CanonicalCircuit:
    """Validate an in-memory ``circuit.yaml`` document without reading the file.

    ``local_parts`` overrides ``board.yaml: local_parts`` so an edit command can
    validate a prospective local-part declaration before writing it.
    """
    return _build_circuit(repo_root, board_root, document, source, local_parts)


def load_circuit(repo_root: Path, board_root: Path) -> CanonicalCircuit:
    """Load and validate ``design/circuit.yaml`` into a deterministic model."""
    path = board_root / CIRCUIT_RELPATH
    document = _load_document(path)
    return _build_circuit(repo_root, board_root, document, str(path), None)


def _catalog_part_value(repo_root: Path, ref: str, variant_id: str) -> str:
    try:
        variant = load_variant(repo_root, variant_id)
    except CatalogError as exc:
        raise CircuitError(f"circuit: part '{ref}': {exc}") from exc
    return _catalog_value(repo_root, variant)


def _declaration_value(repo_root: Path, ref: str, declaration: object) -> str | None:
    if isinstance(declaration, str):
        return _catalog_part_value(repo_root, ref, declaration)
    if not isinstance(declaration, dict):
        return None
    record = cast(dict[str, object], declaration)
    override = record.get("value")
    if isinstance(override, str) and override:
        return override
    if record.get("local") is True:
        return None
    variant_id = record.get("variant")
    if isinstance(variant_id, str) and variant_id:
        return _catalog_part_value(repo_root, ref, variant_id)
    return None


def circuit_values(repo_root: Path, board_root: Path) -> dict[str, str]:
    """Return ref -> nominal value from ``design/circuit.yaml`` without pin validation.

    G6 needs nominal values for BOM grouping, but it must not depend on the full
    circuit gate having re-run. Catalog values come from the catalog parameters;
    local parts use their declared value.
    """
    document = _load_document(board_root / CIRCUIT_RELPATH)
    raw = document.get("parts")
    if not isinstance(raw, dict):
        raise CircuitError("circuit: 'parts' must be a mapping")
    parts = cast(dict[str, object], raw)
    values: dict[str, str] = {}
    for ref, declaration in parts.items():
        value = _declaration_value(repo_root, ref, declaration)
        if value is not None:
            values[ref] = value
    return values


def generation_netlist(circuit: CanonicalCircuit) -> Netlist:
    """The model as a netlist, with no-connect pins as unconnected nets."""
    nets: dict[str, frozenset[PinKey]] = {
        name: frozenset(nodes) for name, nodes in circuit.nets.items()
    }
    for ref, pin in sorted(circuit.no_connects):
        nets[f"unconnected-({ref}-{pin})"] = frozenset({(ref, pin)})
    return Netlist(
        components=MappingProxyType(circuit.component_pins()),
        nets=MappingProxyType(nets),
    )


__all__ = [
    "CIRCUIT_RELPATH",
    "CanonicalCircuit",
    "CircuitError",
    "ResolvedPart",
    "circuit_values",
    "generation_netlist",
    "load_circuit",
    "load_circuit_document",
]
