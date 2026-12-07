"""Generic-netlist adapter and layout driver for the schematizer engine.

The schematic source of truth remains ``design/schematic.kicad_sch`` and its
canonical netlist. This module translates those committed inputs into the
tool-neutral JSON netlist that ``schematizer`` consumes, so its placement and
routing engine can produce a candidate drawing. Promotion to the committed
schematic is an explicit operation (``promote_board``) that re-verifies the
exported netlist before replacing the file.
"""

from __future__ import annotations

import importlib
import itertools
import json
import re
import shutil
import tempfile
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, cast

import yaml

from harness.gates.connectivity import close_point, library_pins, placed_pins, wires
from harness.gates.netlist import Netlist, parse_netlist
from harness.gates.schematic import (
    SCHEMATIC_PATH,
    body_boxes_for,
    export_netlist,
    schematic_components,
    schematic_title,
)
from harness.gates.schematic_geometry import (
    SchematicGeometryError,
    check_schematic_geometry,
    geometry_findings,
)
from harness.gates.sexpr import (
    Node,
    SexprError,
    child_lists,
    child_value,
    first_child,
    head,
    parse,
    scalar,
)
from harness.gates.symbol_style import (
    SymbolStyleError,
    check_candidate_symbols,
    symbol_kinds_by_lib,
)
from harness.resolve.context import Context
from harness.schemas.manifest import SCHEMATIC_LAYOUT_SCHEMA, validation_errors

SCHEMA_NAME = "skidl-generic-netlist"
SCHEMA_VERSION = 1
LAYOUT_CONFIG = Path("design") / "schematic_layout.yaml"
_KICAD_SYMBOL_DIRS = (
    Path("/usr/share/kicad/symbols"),
    Path("/usr/local/share/kicad/symbols"),
    Path.home() / ".local" / "share" / "kicad" / "symbols",
)
_FUNC = {
    "input": 1,
    "output": 2,
    "bidirectional": 3,
    "tri_state": 4,
    "passive": 5,
    "power_out": 6,
    "power_in": 7,
    "open_collector": 8,
    "open_emitter": 9,
    "no_connect": 10,
    "unspecified": 0,
}
_ORIENT = {0: "R", 90: "U", 180: "L", 270: "D"}
_UNIT_SUFFIX = re.compile(r"_(\d+)_(\d+)$")
_POWER_NET_NAMES = frozenset({"+3V3", "+5V", "AGND", "DGND", "VG", "VCC", "VEE", "GND"})
# Ground nets that the engine has no power symbol for. They are drawn as global
# labels; promotion converts those labels into explicit ground symbols so G3's
# wire/power-symbol connectivity rule is satisfied without renaming the nets.
_GROUND_NET_NAMES = frozenset({"AGND", "DGND"})
_GROUND_UUID_NAMESPACE = uuid.UUID("2f0b8c1e-7a52-5d2e-9f2c-3a6d9b1e4c70")


class SchematizerLayoutError(Exception):
    """The committed schematic cannot be translated or laid out."""


@dataclass(frozen=True)
class LayoutOptions:
    seed: int = 42
    tries: int = 3
    sheet_tries: int = 1
    retries: int = 10
    auto_stub: bool | int = False
    label_local_nets: bool = True
    power_symbols: bool = True
    nudge: bool = True
    preplace: bool = True
    flatness: float = 1.0
    reuse_layouts: bool = True
    mode: str = "normal"
    label_clearance: bool = False
    place_fields: bool = True
    svg_fit: bool = True
    orientation_pin_limit: int = 44
    dont_rotate_pin_count: int = 10000
    auto_stub_fanout: int = 5
    auto_stub_max_wire_pins: int = 3
    auto_stub_max_wire_dist: int = 2000
    erc_max_iterations: int = 3


# Named option sets for experiments. Values are data, not prose: the engine
# defaults live in LayoutOptions and a preset only overrides the fields it names.
LAYOUT_PRESETS: Mapping[str, Mapping[str, object]] = {
    "compact": {
        "seed": 42,
        "tries": 8,
        "sheet_tries": 8,
        "auto_stub": False,
        "label_local_nets": True,
        "power_symbols": True,
        "nudge": True,
        "preplace": True,
    },
    "readable": {
        "seed": 42,
        "tries": 8,
        "sheet_tries": 8,
        "auto_stub": False,
        "label_local_nets": False,
        "power_symbols": True,
        "nudge": True,
        "preplace": True,
        "flatness": 1.0,
        "place_fields": True,
        "svg_fit": True,
    },
}


def resolve_layout_options(
    base: LayoutOptions,
    *,
    preset: str | None = None,
    overrides: Mapping[str, object] | None = None,
) -> LayoutOptions:
    options = base
    if preset is not None:
        values = LAYOUT_PRESETS.get(preset)
        if values is None:
            known = ", ".join(sorted(LAYOUT_PRESETS)) or "<none>"
            raise SchematizerLayoutError(
                f"unknown layout preset '{preset}'; known presets: {known}"
            )
        options = replace(options, **values)
    if overrides:
        unknown = set(overrides) - set(LayoutOptions.__dataclass_fields__)
        if unknown:
            names = ", ".join(sorted(unknown))
            raise SchematizerLayoutError(f"unknown layout option(s): {names}")
        options = replace(options, **overrides)
    return options


@dataclass(frozen=True)
class LayoutConfig:
    sheets: Mapping[str, Sequence[str]]
    symbol_substitutions: Mapping[str, str]
    layout: LayoutOptions = field(default_factory=LayoutOptions)


@dataclass(frozen=True)
class RelayoutResult:
    kicad_dir: Path
    svg_dir: Path
    components: int
    nets: int
    sheets: tuple[str, ...]
    options: LayoutOptions


def load_layout_config(board_root: Path) -> LayoutConfig:
    path = board_root / LAYOUT_CONFIG
    if not path.is_file():
        return LayoutConfig(sheets={}, symbol_substitutions={})
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    except (OSError, yaml.YAMLError) as exc:
        raise SchematizerLayoutError(f"{path}: cannot read layout config: {exc}") from exc
    if not isinstance(raw, dict):
        raise SchematizerLayoutError(f"{path}: layout config must be a mapping")
    document = cast(dict[str, object], raw)
    errors = validation_errors(document, SCHEMATIC_LAYOUT_SCHEMA)
    if errors:
        raise SchematizerLayoutError(f"{path}: {'; '.join(errors)}")
    sheets = _sheet_map(document.get("sheets"), path)
    substitutions = _string_map(document.get("symbol_substitutions"), path)
    return LayoutConfig(
        sheets=sheets,
        symbol_substitutions=substitutions,
        layout=_layout_options(document.get("layout"), path),
    )


def _layout_options(value: object, path: Path) -> LayoutOptions:
    if value is None:
        return LayoutOptions()
    if not isinstance(value, dict):
        raise SchematizerLayoutError(f"{path}: layout must be a mapping")
    raw = cast(dict[str, object], value)
    fields: dict[str, Any] = {
        name: raw[name] for name in raw if name in LayoutOptions.__dataclass_fields__
    }
    return LayoutOptions(**fields)


def _sheet_map(value: object, path: Path) -> dict[str, list[str]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise SchematizerLayoutError(f"{path}: sheets must be a mapping")
    result: dict[str, list[str]] = {}
    for name, refs in cast(dict[object, object], value).items():
        if not isinstance(name, str) or not isinstance(refs, list):
            raise SchematizerLayoutError(f"{path}: sheets entries must be name -> ref list")
        result[name] = [str(ref) for ref in cast(list[object], refs)]
    return result


def _string_map(value: object, path: Path) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise SchematizerLayoutError(f"{path}: symbol_substitutions must be a mapping")
    result: dict[str, str] = {}
    for local, official in cast(dict[object, object], value).items():
        if not isinstance(local, str) or not isinstance(official, str):
            raise SchematizerLayoutError(f"{path}: symbol substitutions must be strings")
        result[local] = official
    return result


def _property(symbol: Node, name: str) -> str:
    for prop in child_lists(symbol, "property"):
        if scalar(prop, 1) == name:
            return scalar(prop, 2) or ""
    return ""


def _to_json(node: Node) -> object:
    if isinstance(node, tuple):
        return [_to_json(child) for child in node]
    return node


def _find_official(lib_name: str, symbol_name: str, symbol_dirs: Sequence[Path]) -> Node | None:
    for directory in (*symbol_dirs, *_KICAD_SYMBOL_DIRS):
        path = directory / f"{lib_name}.kicad_sym"
        if not path.is_file() and (directory / f"{symbol_name}.kicad_sym").is_file():
            path = directory / f"{symbol_name}.kicad_sym"
        if not path.is_file():
            continue
        try:
            root = parse(path.read_text(encoding="utf-8"))
        except (OSError, SexprError):
            continue
        for symbol in child_lists(root, "symbol"):
            if scalar(symbol) == symbol_name:
                return symbol
    return None


def _official_symbol(
    full_name: str,
    seen: frozenset[str] = frozenset(),
    symbol_dirs: Sequence[Path] = (),
) -> Node | None:
    lib_name, _, symbol_name = full_name.partition(":")
    if not lib_name or not symbol_name or symbol_name in seen:
        return None
    symbol = _find_official(lib_name, symbol_name, symbol_dirs)
    if symbol is None:
        return None
    extends = first_child(symbol, "extends")
    parent = None
    if extends is not None:
        parent = _official_symbol(
            f"{lib_name}:{scalar(extends)}", seen | {symbol_name}, symbol_dirs
        )
    inherited = () if parent is None else child_lists(parent, "property")
    own = child_lists(symbol, "property")
    own_names = {scalar(prop, 1) for prop in own}
    merged = [prop for prop in inherited if scalar(prop, 1) not in own_names]
    merged.extend(own)
    subs = () if parent is None else child_lists(parent, "symbol")
    return cast(Node, ("symbol", full_name, *merged, *subs, *child_lists(symbol, "symbol")))


def _pin_record(pin: Node) -> dict[str, object] | None:
    number = child_value(pin, "number")
    at = first_child(pin, "at")
    if not number or at is None:
        return None
    try:
        x = float(scalar(at, 1) or 0)
        y = float(scalar(at, 2) or 0)
        angle = int(float(scalar(at, 3) or 0))
        length = float(child_value(pin, "length") or 0)
    except ValueError:
        return None
    return {
        "num": number,
        "name": child_value(pin, "name") or "~",
        "x": x,
        "y": y,
        "orient": _ORIENT.get(angle, "R"),
        "rotation": angle,
        "length": length,
        "func": str(_FUNC.get(scalar(pin, 1) or "passive", 0)),
    }


def _convert_symbol(symbol: Node, target_full_name: str | None = None) -> dict[str, object]:
    full_name = target_full_name or scalar(symbol) or ""
    lib_name, _, base = full_name.partition(":")
    draw_cmds: dict[str, list[object]] = {}
    units: dict[str, dict[str, list[dict[str, object]]]] = {}
    positive_units: list[int] = []
    for sub in child_lists(symbol, "symbol"):
        match = _UNIT_SUFFIX.search(scalar(sub) or "")
        unit = int(match.group(1)) if match else 0
        draw_cmds.setdefault(str(unit), []).extend(
            _to_json(child) for child in sub[1:] if isinstance(child, tuple)
        )
        pins = [record for pin in child_lists(sub, "pin") if (record := _pin_record(pin))]
        if pins:
            units.setdefault(str(unit), {"pins": []})["pins"].extend(pins)
        if unit > 0:
            positive_units.append(unit)
    properties = [
        child for child in symbol[1:] if isinstance(child, tuple) and head(child) == "property"
    ]
    if properties:
        target = str(min(positive_units)) if positive_units else "0"
        draw_cmds.setdefault(target, []).extend(_to_json(child) for child in properties)
    return {
        "ref_prefix": _property(symbol, "Reference") or "U",
        "name": base,
        "lib": lib_name,
        "description": _property(symbol, "Description"),
        "datasheet": _property(symbol, "Datasheet"),
        "draw_cmds": draw_cmds,
        "units": units,
    }


def _unit_records(symbol: Mapping[str, object]) -> list[dict[str, object]]:
    units = symbol.get("units")
    if not isinstance(units, dict):
        return []
    records: list[dict[str, object]] = []
    for key, unit in cast(dict[object, object], units).items():
        if not isinstance(unit, dict):
            continue
        for pin in cast(list[object], cast(dict[str, object], unit).get("pins", [])):
            if isinstance(pin, dict):
                record = cast(dict[str, object], pin)
                record["unit"] = int(str(key))
                records.append(record)
    return records


def _pin_units(symbol: Mapping[str, object]) -> dict[str, int]:
    return {str(pin.get("num")): int(str(pin["unit"])) for pin in _unit_records(symbol)}


def _pin_types(symbol: Mapping[str, object]) -> dict[str, int]:
    return {str(pin.get("num")): int(str(pin.get("func", 0))) for pin in _unit_records(symbol)}


def _pintype(func: int) -> str:
    return {1: "INPUT", 2: "OUTPUT", 6: "POWER_OUT", 7: "POWER_IN"}.get(func, "PASSIVE")


def _power_flag_symbol() -> dict[str, object]:
    return {
        "ref_prefix": "#FLG",
        "name": "PWR_FLAG",
        "lib": "local",
        "description": "Power flag for ERC",
        "datasheet": "~",
        "draw_cmds": {
            "1": [
                [
                    "pin",
                    "power_out",
                    "line",
                    ["at", 0, 0, 90],
                    ["length", 0],
                    ["name", "~", ["effects", ["font", ["size", 1.27, 1.27]]]],
                    ["number", "1", ["effects", ["font", ["size", 1.27, 1.27]]]],
                ],
                [
                    "polyline",
                    [
                        "pts",
                        ["xy", 0, 0],
                        ["xy", 0, 1.27],
                        ["xy", -1.016, 1.905],
                        ["xy", 0, 2.54],
                        ["xy", 1.016, 1.905],
                        ["xy", 0, 1.27],
                    ],
                    ["stroke", ["width", 0], ["type", "default"]],
                    ["fill", ["type", "none"]],
                ],
            ]
        },
        "units": {
            "1": {
                "pins": [
                    {
                        "num": "1",
                        "name": "~",
                        "x": 0,
                        "y": 0,
                        "orient": "U",
                        "rotation": 90,
                        "length": 0,
                        "func": "6",
                    }
                ]
            }
        },
    }


def _symbols(
    text: str,
    substitutions: Mapping[str, str],
    symbol_dirs: Sequence[Path] = (),
) -> dict[str, dict[str, object]]:
    try:
        root = parse(text)
    except SexprError as exc:
        raise SchematizerLayoutError(f"schematic is not valid S-expression: {exc}") from exc
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        raise SchematizerLayoutError("schematic has no lib_symbols block")
    result: dict[str, dict[str, object]] = {}
    for symbol in child_lists(lib_symbols, "symbol"):
        full_name = scalar(symbol)
        if not full_name:
            continue
        replacement = substitutions.get(full_name)
        chosen = _official_symbol(replacement, symbol_dirs=symbol_dirs) if replacement else None
        if full_name in {"local:PWR_FLAG", "power:PWR_FLAG"}:
            result[full_name] = _power_flag_symbol()
        else:
            result[full_name] = _convert_symbol(chosen if chosen is not None else symbol, full_name)
    return result


def _component_record(
    ref: str,
    symbols: Mapping[str, dict[str, object]],
    metadata: Mapping[str, Mapping[str, str]],
    netlist: Netlist,
    pin_net: Mapping[tuple[str, str], str],
    sheet_of: Mapping[str, str],
) -> dict[str, object]:
    meta = metadata.get(ref)
    if meta is None:
        raise SchematizerLayoutError(f"{ref} is in the netlist but not in the schematic")
    lib_id = meta.get("lib_id", "")
    symbol = symbols.get(lib_id)
    if symbol is None:
        raise SchematizerLayoutError(f"{ref}: no embedded symbol for {lib_id}")
    unit_of = _pin_units(symbol)
    type_of = _pin_types(symbol)
    pins = [
        {
            "num": pin,
            "unit": unit_of.get(pin, 1),
            "net": pin_net.get((ref, pin)),
            "pintype": _pintype(type_of.get(pin, 5)),
        }
        for pin in sorted(netlist.components[ref], key=lambda value: (len(value), value))
    ]
    sheet = sheet_of.get(ref)
    return {
        "ref": ref,
        "lib_id": lib_id,
        "value": meta.get("value", ""),
        "footprint": meta.get("footprint", ""),
        "hiertuple": [""] if sheet is None else ["", sheet],
        "symtx": "",
        "orientation_locked": False,
        "pins": pins,
        "fields": {},
    }


def _flag_components(
    symbols: Mapping[str, dict[str, object]],
    metadata: Mapping[str, Mapping[str, str]],
    netlist: Netlist,
) -> tuple[list[dict[str, object]], dict[str, list[dict[str, object]]]]:
    if "local:PWR_FLAG" not in symbols:
        return [], {}
    components: list[dict[str, object]] = []
    nodes: dict[str, list[dict[str, object]]] = {}
    for index, name in enumerate(_power_nets(symbols, metadata, netlist), start=1):
        ref = f"#FLG{index}"
        components.append(
            {
                "ref": ref,
                "lib_id": "local:PWR_FLAG",
                "value": "PWR_FLAG",
                "footprint": "",
                "hiertuple": [""],
                "symtx": "",
                "orientation_locked": False,
                "pins": [{"num": "1", "unit": 1, "net": name, "pintype": "POWER_OUT"}],
                "fields": {},
            }
        )
        nodes.setdefault(name, []).append({"ref": ref, "pin": "1", "pintype": "POWER_OUT"})
    return components, nodes


def _power_nets(
    symbols: Mapping[str, dict[str, object]],
    metadata: Mapping[str, Mapping[str, str]],
    netlist: Netlist,
) -> list[str]:
    names: list[str] = []
    for name, pins in sorted(netlist.nets.items()):
        if name not in _POWER_NET_NAMES:
            continue
        power_in = False
        for ref, pin in pins:
            lib_id = metadata.get(ref, {}).get("lib_id", "")
            if _pintype(_pin_types(symbols.get(lib_id, {})).get(pin, 5)) == "POWER_IN":
                power_in = True
                break
        if power_in or name in _GROUND_NET_NAMES:
            names.append(name)
    return names


def _net_records(
    symbols: Mapping[str, dict[str, object]],
    metadata: Mapping[str, Mapping[str, str]],
    netlist: Netlist,
    flag_nodes: Mapping[str, list[dict[str, object]]],
) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    for code, (name, pins) in enumerate(sorted(netlist.nets.items()), start=1):
        no_connect = name.startswith("unconnected-")
        nodes: list[dict[str, object]] = []
        for ref, pin in sorted(pins):
            lib_id = metadata.get(ref, {}).get("lib_id", "")
            func = _pin_types(symbols.get(lib_id, {})).get(pin, 5)
            nodes.append({"ref": ref, "pin": pin, "pintype": _pintype(func)})
        nodes.extend(flag_nodes.get(name, []))
        records.append(
            {
                "name": name,
                "code": code,
                "stub": False,
                "stub_explicit": False,
                "netio": "",
                "implicit": no_connect,
                "nc": no_connect,
                "nodes": nodes,
                "attrs": {},
            }
        )
    return records


def build_generic_netlist(
    schematic_text: str,
    netlist: Netlist,
    *,
    top_name: str,
    sheet_map: Mapping[str, Sequence[str]] | None = None,
    substitutions: Mapping[str, str] | None = None,
    symbol_dirs: Sequence[Path] = (),
) -> dict[str, object]:
    symbols = _symbols(schematic_text, substitutions or {}, symbol_dirs)
    metadata = schematic_components(schematic_text)
    pin_net: dict[tuple[str, str], str] = {}
    for name, pins in netlist.nets.items():
        for ref, pin in pins:
            pin_net[(ref, pin)] = name
    sheet_of: dict[str, str] = {}
    for sheet, refs in (sheet_map or {}).items():
        for ref in refs:
            sheet_of[ref] = sheet
    components = [
        _component_record(ref, symbols, metadata, netlist, pin_net, sheet_of)
        for ref in sorted(netlist.components)
    ]
    flags, flag_nodes = _flag_components(symbols, metadata, netlist)
    components.extend(flags)
    return {
        "format": SCHEMA_NAME,
        "version": SCHEMA_VERSION,
        "title": schematic_title(schematic_text),
        "top_name": top_name,
        "sheets": [[""]] + [["", sheet] for sheet in (sheet_map or {})],
        "symbols": symbols,
        "components": components,
        "nets": _net_records(symbols, metadata, netlist, flag_nodes),
        "netclasses": {},
    }


def render_candidate(
    document: Mapping[str, object],
    output_dir: Path,
    *,
    options: LayoutOptions | None = None,
    seed: int | None = None,
    check_netlist: bool = True,
    check_geometry: bool = True,
    label: str = "schematizer",
    sheets: Sequence[str] = (),
    kinds_by_lib: Mapping[str, str] | None = None,
    board_root: Path | None = None,
) -> tuple[Path, Path]:
    try:
        module = importlib.import_module("schematizer")
    except ImportError as exc:
        raise SchematizerLayoutError(
            "schematizer is not installed; run scripts/provision/dev_pc/toolchain.sh dev"
        ) from exc
    render = cast(Any, module).render
    effective = options or LayoutOptions()
    if seed is not None:
        effective = replace(effective, seed=seed)
    kicad_dir = output_dir / "kicad"
    svg_dir = output_dir / "svg"
    for directory in (kicad_dir, svg_dir):
        if directory.exists():
            shutil.rmtree(directory)
        directory.mkdir(parents=True)
    common = {
        "tool": "kicad9",
        "top_name": str(document["top_name"]),
        "title": str(document["title"]),
        "seed": effective.seed,
        "auto_stub": effective.auto_stub,
        "label_local_nets": effective.label_local_nets,
        "power_symbols": effective.power_symbols,
        "nudge": effective.nudge,
        "preplace": effective.preplace,
        "flatness": effective.flatness,
        "reuse_layouts": effective.reuse_layouts,
        "mode": effective.mode,
        "tries": effective.tries,
        "sheet_tries": effective.sheet_tries,
        "retries": effective.retries,
        "label_clearance": effective.label_clearance,
        "place_fields": effective.place_fields,
        "svg_fit": effective.svg_fit,
        "orientation_pin_limit": effective.orientation_pin_limit,
        "dont_rotate_pin_count": effective.dont_rotate_pin_count,
        "auto_stub_fanout": effective.auto_stub_fanout,
        "auto_stub_max_wire_pins": effective.auto_stub_max_wire_pins,
        "auto_stub_max_wire_dist": effective.auto_stub_max_wire_dist,
        "erc_max_iterations": effective.erc_max_iterations,
    }
    try:
        render(
            document,
            filepath=str(kicad_dir),
            format="kicad",
            check_netlist=check_netlist,
            **common,
        )
        render(document, filepath=str(svg_dir), format="svg", **common)
    except Exception as exc:  # schematizer raises Placement/RoutingFailure
        raise SchematizerLayoutError(f"{label}: schematizer failed: {exc}") from exc
    generated = kicad_dir / f"{document['top_name']}.kicad_sch"
    if generated.is_file():
        normalized = normalize_candidate_schematic(
            generated.read_text(encoding="utf-8"), kinds_by_lib=kinds_by_lib
        )
        generated.write_text(normalized, encoding="utf-8")
    recorded = asdict(effective)
    (output_dir / "layout_options.json").write_text(
        json.dumps(recorded, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    quality = {
        "options": recorded,
        "seed": effective.seed,
        "sheets": list(sheets),
        "metrics": _candidate_metrics(kicad_dir),
    }
    (output_dir / "quality.json").write_text(
        json.dumps(quality, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    if check_geometry:
        _check_candidate_geometry(kicad_dir, svg_dir, label, board_root)
    return kicad_dir, svg_dir


def _candidate_metrics(kicad_dir: Path) -> dict[str, object]:
    try:
        module = importlib.import_module("schematizer.quality")
    except ImportError:
        return {}
    scorer = cast(Any, module).score_files
    return cast(dict[str, object], scorer(str(kicad_dir)))


def render_best_candidate(
    document: Mapping[str, object],
    output_dir: Path,
    *,
    options: LayoutOptions,
    sheets: Sequence[str] = (),
    kinds_by_lib: Mapping[str, str] | None = None,
    board_root: Path | None = None,
    attempts: int = 8,
    label: str = "schematizer",
) -> tuple[Path, Path]:
    """Render successive seeds and keep the most readable candidate (D-V18)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    best_score: tuple[int, int, float, float, float, float] | None = None
    best_dir: Path | None = None
    for offset in range(attempts):
        staging = Path(tempfile.mkdtemp(prefix="candidate-", dir=output_dir))
        score = _render_scored_seed(
            document,
            staging,
            options=options,
            seed=options.seed + offset,
            sheets=sheets,
            kinds_by_lib=kinds_by_lib,
            board_root=board_root,
            label=label,
        )
        if score is None:
            continue
        if best_dir is not None and score >= best_score:  # type: ignore[operator]
            shutil.rmtree(staging, ignore_errors=True)
            continue
        if best_dir is not None:
            shutil.rmtree(best_dir, ignore_errors=True)
        best_score, best_dir = score, staging
        if score[0] == 0 and score[1] == 0:
            break
    if best_dir is None:
        raise SchematizerLayoutError(f"{label}: schematizer produced no candidate")
    _adopt_candidate(output_dir, best_dir)
    kicad_dir = output_dir / "kicad"
    svg_dir = output_dir / "svg"
    _check_candidate_geometry(kicad_dir, svg_dir, label, board_root)
    return kicad_dir, svg_dir


def _render_scored_seed(
    document: Mapping[str, object],
    staging: Path,
    *,
    options: LayoutOptions,
    seed: int,
    sheets: Sequence[str],
    kinds_by_lib: Mapping[str, str] | None,
    board_root: Path | None,
    label: str,
) -> tuple[int, int, float, float, float, float] | None:
    try:
        render_candidate(
            document,
            staging,
            options=replace(options, seed=seed),
            check_geometry=False,
            label=label,
            sheets=sheets,
            kinds_by_lib=kinds_by_lib,
            board_root=board_root,
        )
    except SchematizerLayoutError:
        shutil.rmtree(staging, ignore_errors=True)
        return None
    text = (staging / "kicad" / f"{document['top_name']}.kicad_sch").read_text(encoding="utf-8")
    return _readability_score(staging, text, board_root, label)


def _adopt_candidate(output_dir: Path, chosen: Path) -> None:
    for name in ("kicad", "svg"):
        target = output_dir / name
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(chosen / name), str(target))
    for name in ("layout_options.json", "quality.json"):
        if (chosen / name).is_file():
            shutil.move(str(chosen / name), str(output_dir / name))
    shutil.rmtree(chosen, ignore_errors=True)


def _readability_score(
    staging: Path, text: str, board_root: Path | None, label: str
) -> tuple[int, int, float, float, float, float]:
    geometry = len(geometry_findings(text))
    symbol = 0
    if board_root is not None:
        try:
            check_candidate_symbols(board_root, text, label)
        except SymbolStyleError:
            symbol = 1
    metrics = _candidate_metrics(staging / "kicad")
    return (
        geometry,
        symbol,
        _paper_area(text),
        float(cast(float, metrics.get("text_overlaps", 0))),
        float(cast(float, metrics.get("part_overlaps", 0))),
        float(cast(float, metrics.get("crossings", 0))),
    )


_PAPER_AREAS = {
    "A5": 210.0 * 148.0,
    "A4": 297.0 * 210.0,
    "A3": 420.0 * 297.0,
    "A2": 594.0 * 420.0,
    "A1": 841.0 * 594.0,
    "A0": 1189.0 * 841.0,
}


def _paper_area(text: str) -> float:
    try:
        root = parse(text)
    except SexprError:
        return float("inf")
    paper = first_child(root, "paper")
    name = (scalar(paper, 1) or "").upper() if paper is not None else ""
    return _PAPER_AREAS.get(name, float("inf"))


_JUNCTION_UUID_NAMESPACE = uuid.UUID("4f3a1c2b-6d5e-4a7b-8c9d-0e1f2a3b4c5d")
_PIN_NUMBERS_HIDE = re.compile(r"\(pin_numbers\s*\(hide\s+yes\)\s*\)")


def normalize_candidate_schematic(
    text: str,
    *,
    kinds_by_lib: Mapping[str, str] | None = None,
    paper_width: float = 297.0,
) -> str:
    """Deterministically apply the visual rules the engine does not emit.

    Adds junction dots, sets pin-number visibility from the board kinds and
    turns vertical labels horizontal. The anchor of every changed element is
    preserved, so connectivity and the exported netlist are unchanged.
    """
    text = _set_paper(text)
    text = _avoid_text_wire(text)
    text = _normalize_pin_numbers(text, kinds_by_lib or {})
    text = _normalize_label_rotation(text, paper_width)
    return _insert_junctions(text)


def _hide_power_values(text: str) -> str:
    """Hide the value text of virtual power/ground symbols (D-V14).

    Each domain keeps its distinct glyph, so the name is read once from the
    glyph rather than repeated on every symbol. Only the Value field's effects
    change; the symbol stays for ERC and connectivity.
    """
    output: list[str] = []
    last = 0
    for match in re.finditer(r"(?m)^  \(symbol\n", text):
        start = match.start()
        if start < last:
            continue
        end = _balanced_end(text, start)
        block = text[start:end]
        if '"#' not in block:
            output.append(text[last:start])
            output.append(block)
            last = end
            continue
        output.append(text[last:start])
        output.append(_hide_value_property(block))
        last = end
    output.append(text[last:])
    return "".join(output)


_TEXT_CHAR_MM = 1.016
_MIN_TEXT_WIDTH_MM = 1.27
_TEXT_ABOVE_MM = 1.10
_TEXT_BELOW_MM = 0.71


def _avoid_text_wire(text: str) -> str:
    """Flip a field's justification when its box would cross a wire (§6).

    The engine places fields by symbol body only; a wire can still run through
    the text. For Reference/Value fields this flips the horizontal direction,
    which clears most collisions without moving the anchor or touching nets.
    """
    segments = _wire_segments(text)
    if not segments:
        return text
    output: list[str] = []
    last = 0
    for match in re.finditer(r"(?m)^  \(symbol\n", text):
        start = match.start()
        if start < last:
            continue
        end = _balanced_end(text, start)
        output.append(text[last:start])
        output.append(_avoid_fields_in_block(text[start:end], segments))
        last = end
    output.append(text[last:])
    return "".join(output)


def _set_paper(text: str) -> str:
    """Use the operator-selected sheet size from the visual-rules SSOT (D-V7)."""
    from harness.render.schematic import PAGE_NAME

    updated, count = re.subn(r'\(paper "[^"]*"\)', f'(paper "{PAGE_NAME}")', text, count=1)
    return updated if count else text


def _float_scalar(node: Node | None, index: int = 1) -> float | None:
    value = scalar(node, index) if node is not None else None
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _wire_segments(text: str) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    try:
        root = parse(text)
    except SexprError:
        return []
    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for wire in child_lists(root, "wire"):
        pts = first_child(wire, "pts")
        if pts is None:
            continue
        points = [(_float_scalar(xy, 1), _float_scalar(xy, 2)) for xy in child_lists(pts, "xy")]
        for left, right in itertools.pairwise(points):
            if (
                left[0] is not None
                and left[1] is not None
                and right[0] is not None
                and right[1] is not None
            ):
                segments.append(((left[0], left[1]), (right[0], right[1])))
    return segments


def _avoid_fields_in_block(
    block: str, segments: Sequence[tuple[tuple[float, float], tuple[float, float]]]
) -> str:
    reference = re.search(r'\(property "Reference" "([^"]*)"', block)
    if reference is None or reference.group(1).startswith("#"):
        return block
    for name in ("Reference", "Value"):
        match = re.search(rf'\(property "{name}" "[^"]*"', block)
        if match is None:
            continue
        start = match.start()
        end = _balanced_end(block, start)
        prop = block[start:end]
        at = re.search(r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)(?: (-?\d+(?:\.\d+)?))?\)", prop)
        if at is None:
            continue
        x = float(at.group(1))
        y = float(at.group(2))
        angle = float(at.group(3) or 0)
        justify_match = re.search(r"\(justify ([a-z_]+)\)", prop)
        justify = justify_match.group(1) if justify_match else ""
        text_value = re.search(rf'\(property "{name}" "([^"]*)"', prop)
        value = text_value.group(1) if text_value else ""
        if not value or not _box_hits_wire(_field_box(value, (x, y), angle, justify), segments):
            continue
        flipped = "right" if justify != "right" else "left"
        if justify_match:
            prop = re.sub(r"\(justify [a-z_]+\)", f"(justify {flipped})", prop, count=1)
        else:
            prop = prop.replace("(effects", f"(effects\n        (justify {flipped})", 1)
        block = block[:start] + prop + block[end:]
    return block


def _field_box(
    text: str, point: tuple[float, float], angle: float, justify: str
) -> tuple[float, float, float, float]:
    width = max(_MIN_TEXT_WIDTH_MM, len(text) * _TEXT_CHAR_MM)
    x, y = point
    if angle in (0.0, 180.0):
        low = y - _TEXT_ABOVE_MM
        high = y + _TEXT_BELOW_MM
        if justify != "right":
            return (x, low, x + width, high)
        return (x - width, low, x, high)
    low = x - _TEXT_ABOVE_MM
    high = x + _TEXT_BELOW_MM
    if justify != "right":
        return (low, y - width, high, y)
    return (low, y, high, y + width)


def _box_hits_wire(
    box: tuple[float, float, float, float],
    segments: Sequence[tuple[tuple[float, float], tuple[float, float]]],
) -> bool:
    x1, y1, x2, y2 = box
    for start, end in segments:
        if _point_in_box(start, box) or _point_in_box(end, box):
            return True
        for a, b in (
            ((x1, y1), (x2, y1)),
            ((x2, y1), (x2, y2)),
            ((x2, y2), (x1, y2)),
            ((x1, y2), (x1, y1)),
        ):
            if _segments_cross(start, end, a, b):
                return True
    return False


def _point_in_box(point: tuple[float, float], box: tuple[float, float, float, float]) -> bool:
    return (
        box[0] - 0.001 <= point[0] <= box[2] + 0.001
        and box[1] - 0.001 <= point[1] <= box[3] + 0.001
    )


def _segments_cross(
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
    d: tuple[float, float],
) -> bool:
    def cross(o: tuple[float, float], p: tuple[float, float], q: tuple[float, float]) -> float:
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])

    d1 = cross(c, d, a)
    d2 = cross(c, d, b)
    d3 = cross(a, b, c)
    d4 = cross(a, b, d)
    return bool((d1 > 0) != (d2 > 0) and (d3 > 0) != (d4 > 0))


def _normalize_power_angles(text: str) -> str:
    """Draw every power glyph upright so two adjacent rails cannot overlap.

    A rotated arrow glyph at one pin reaches across the glyph at the next pin
    (the J1 +3V3/DGND pair). The pin is the symbol origin, so resetting the
    drawing angle moves only the glyph, never the connection.
    """
    pattern = re.compile(r"(?m)^  \(symbol\n")
    replacements: list[tuple[int, int, str]] = []
    for match in pattern.finditer(text):
        start, end = match.start(), _balanced_end(text, match.start())
        block = text[start:end]
        if '(lib_id "power:' not in block:
            continue
        at = re.search(r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)", block)
        if at is None:
            continue
        value = re.search(r'\(property "Value" "([^"]*)"', block)
        name = value.group(1) if value else ""
        angle = "270" if name in _GROUND_NET_NAMES else "90"
        updated = (
            block[: at.start()] + f"(at {at.group(1)} {at.group(2)} {angle})" + block[at.end() :]
        )
        if updated != block:
            replacements.append((start, end, updated))
    for start, end, replacement in reversed(replacements):
        text = text[:start] + replacement + text[end:]
    return text


def _add_power_legend(text: str) -> str:
    """Name every power/ground domain once, in a legend clear of the drawing.

    Repeating a rail name on every symbol puts the value over neighbouring pin
    numbers; hiding them all loses the domain names. D-V14 allows one name per
    domain or a legend, so the names go in one line at the top-left margin.
    """
    try:
        root = parse(text)
    except SexprError:
        return text
    names = sorted(_power_net_names(root))
    if not names:
        return text
    line = "Power: " + "   ".join(names)
    stripped = text.rstrip()
    if not stripped.endswith(")"):
        return text
    legend = f'  (text "{line}" (at 12 12 0)\n    (effects (font (size 1.27 1.27)) (justify left)))'
    return stripped[:-1] + legend + "\n)\n"


def _hide_value_property(block: str) -> str:
    reference = re.search(r'\(property "Reference" "([^"]*)"', block)
    if reference is None or not reference.group(1).startswith("#"):
        return block
    match = re.search(r'\(property "Value" "[^"]*"', block)
    if match is None:
        return block
    start = match.start()
    end = _balanced_end(block, start)
    prop = block[start:end]
    if "(hide yes)" in prop:
        return block
    prop = prop.replace("(effects", "(effects\n        (hide yes)", 1)
    return block[:start] + prop + block[end:]


def _normalize_pin_numbers(text: str, kinds_by_lib: Mapping[str, str]) -> str:
    if not kinds_by_lib:
        return text
    pattern = re.compile(r'(?m)^    \(symbol "(?P<name>[^"]+)"')
    replacements: list[tuple[int, int, str]] = []
    for match in pattern.finditer(text):
        name = match.group("name")
        kind = kinds_by_lib.get(name)
        rule = _pin_visibility(kind)
        if rule != "visible":
            continue
        start = match.start()
        end = _balanced_end(text, start)
        block = text[start:end]
        updated = _PIN_NUMBERS_HIDE.sub("", block)
        if updated != block:
            replacements.append((start, end, updated))
    for start, end, replacement in reversed(replacements):
        text = text[:start] + replacement + text[end:]
    return text


def _pin_visibility(kind: str | None) -> str | None:
    if kind is None:
        return None
    try:
        with (
            Path(__file__).resolve().parents[2] / "lib" / "components" / "visual_rules.yaml"
        ).open(encoding="utf-8") as stream:
            rules = cast(object, yaml.safe_load(stream))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(rules, dict):
        return None
    table = cast(dict[str, object], rules).get("pin_numbers")
    if not isinstance(table, dict):
        return None
    value = cast(dict[str, object], table).get(kind)
    return value if isinstance(value, str) else None


def _normalize_label_rotation(text: str, paper_width: float) -> str:
    pattern = re.compile(r'(?m)^  \((?P<kind>label|global_label|hierarchical_label) "')
    replacements: list[tuple[int, int, str]] = []
    for match in pattern.finditer(text):
        start = match.start()
        end = _balanced_end(text, start)
        block = text[start:end]
        at = re.search(r"\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?) (\d+(?:\.\d+)?)\)", block)
        if at is None:
            continue
        angle = float(at.group(3)) % 360.0
        if angle in (0.0, 180.0):
            continue
        x = float(at.group(1))
        new_angle = 180.0 if x > paper_width / 2 else 0.0
        justify = "right" if new_angle == 180.0 else "left"
        updated = block[: at.start()] + f"(at {at.group(1)} {at.group(2)} {int(new_angle)})"
        updated += block[at.end() :]
        updated = re.sub(r"\(justify [a-z_]+\)", f"(justify {justify})", updated)
        replacements.append((start, end, updated))
    for start, end, replacement in reversed(replacements):
        text = text[:start] + replacement + text[end:]
    return text


def _insert_junctions(text: str) -> str:
    from harness.gates.schematic_geometry import junction_points

    existing = {
        (round(float(x), 3), round(float(y), 3))
        for x, y in re.findall(r"\(junction\s*\(at\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\)", text)
    }
    points = [
        (x, y) for x, y in junction_points(text) if (round(x, 3), round(y, 3)) not in existing
    ]
    if not points:
        return text
    blocks = "".join(
        "  (junction\n"
        f"    (at {x:g} {y:g})\n"
        "    (diameter 0)\n"
        "    (color 0 0 0 0)\n"
        f"    (uuid {uuid.uuid5(_JUNCTION_UUID_NAMESPACE, f'junction:{x:g}:{y:g}')})\n"
        "  )\n"
        for x, y in sorted(points)
    )
    stripped = text.rstrip()
    if not stripped.endswith(")"):
        return text
    return stripped[:-1] + blocks + ")\n"


def _check_candidate_geometry(
    kicad_dir: Path, svg_dir: Path, label: str, board_root: Path | None = None
) -> None:
    schematics = sorted(kicad_dir.rglob("*.kicad_sch"))
    if not schematics:
        raise SchematizerLayoutError(f"{label}: schematizer wrote no .kicad_sch file")
    component_refs: set[str] = set()
    for path in schematics:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise SchematizerLayoutError(f"{label}: cannot read {path.name}: {exc}") from exc
        try:
            check_schematic_geometry(text)
        except SchematicGeometryError as exc:
            raise SchematizerLayoutError(f"{label}: {path.name}: {exc}") from exc
        if board_root is not None:
            try:
                check_candidate_symbols(board_root, text, label)
            except SymbolStyleError as exc:
                raise SchematizerLayoutError(f"{label}: {path.name}: {exc}") from exc
        component_refs.update(schematic_components(text))
    svg_refs: set[str] = set()
    for path in sorted(svg_dir.rglob("*.svg")):
        try:
            svg = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise SchematizerLayoutError(f"{label}: cannot read {path.name}: {exc}") from exc
        svg_refs.update(re.findall(r'data-ref="([^"#][^"]*)"', svg))
    if component_refs != svg_refs:
        missing = ", ".join(sorted(component_refs - svg_refs)) or "none"
        extra = ", ".join(sorted(svg_refs - component_refs)) or "none"
        raise SchematizerLayoutError(
            f"{label}: generated SVG does not match the schematic components "
            f"(missing: {missing}; extra: {extra})"
        )


_GROUND_GLYPHS: Mapping[str, str] = {
    "AGND": (
        "      (polyline\n"
        "        (pts (xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) (xy 0 -2.54) "
        "(xy -1.27 -1.27) (xy 0 -1.27))\n"
        "        (stroke (width 0) (type default))\n"
        "        (fill (type none)))"
    ),
    "DGND": (
        "      (polyline\n"
        "        (pts (xy 0 0) (xy 0 -1.27) (xy -1.27 -1.27))\n"
        "        (stroke (width 0) (type default))\n"
        "        (fill (type none)))\n"
        "      (polyline\n"
        "        (pts (xy 1.27 -1.27) (xy -1.27 -1.27))\n"
        "        (stroke (width 0) (type default))\n"
        "        (fill (type none)))\n"
        "      (polyline\n"
        "        (pts (xy 0.635 -1.905) (xy -0.635 -1.905))\n"
        "        (stroke (width 0) (type default))\n"
        "        (fill (type none)))\n"
        "      (polyline\n"
        "        (pts (xy 0.254 -2.54) (xy -0.254 -2.54))\n"
        "        (stroke (width 0) (type default))\n"
        "        (fill (type none)))"
    ),
}


def _ground_glyph(name: str) -> str:
    return _GROUND_GLYPHS.get(name, _GROUND_GLYPHS["AGND"])


_GROUND_LIB_TEMPLATE = """  (symbol "power:{name}"
    (power)
    (pin_numbers (hide yes))
    (pin_names (offset 0) (hide yes))
    (exclude_from_sim no)
    (in_bom yes)
    (on_board yes)
    (property "Reference" "#PWR"
      (at 0 -6.35 0)
      (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Value" "{name}"
      (at 0 -3.81 0)
      (effects (font (size 1.27 1.27))))
    (property "Footprint" ""
      (at 0 0 0)
      (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Datasheet" ""
      (at 0 0 0)
      (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Description" "Power symbol creates a global label with name \\"{name}\\""
      (at 0 0 0)
      (effects (font (size 1.27 1.27)) (hide yes)))
    (symbol "{name}_0_1"
{glyph})
    (symbol "{name}_1_1"
      (pin power_in line
        (at 0 0 270)
        (length 0)
        (name "~" (effects (font (size 1.27 1.27))))
        (number "1" (effects (font (size 1.27 1.27))))))
    (embedded_fonts no))
"""

_GROUND_INSTANCE_TEMPLATE = """  (symbol
    (lib_id "power:{name}")
    (at {x} {y} {angle})
    (unit 1)
    (exclude_from_sim yes)
    (in_bom no)
    (on_board yes)
    (dnp no)
    (fields_autoplaced yes)
    (uuid {uuid})
    (property "Reference" "{ref}"
      (at {x} {y} {angle})
      (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Value" "{name}"
      (at {x} {value_y} {angle})
      (effects (font (size 1.27 1.27)){value_hidden}))
    (property "Footprint" ""
      (at {x} {y} {angle})
      (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Datasheet" ""
      (at {x} {y} {angle})
      (effects (font (size 1.27 1.27)) (hide yes)))
    (pin "1"
      (uuid {pin_uuid}))
    (instances
      (project "{project}"
        (path "/{root_uuid}"
          (reference "{ref}")
          (unit 1)))))
"""


def _balanced_end(text: str, start: int) -> int:
    depth = 0
    index = start
    while index < len(text):
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    raise SchematizerLayoutError("unbalanced parentheses in the generated schematic")


def _root_uuid(text: str) -> str:
    for node in child_lists(parse(text), "uuid"):
        value = scalar(node, 1)
        if value:
            return value
    raise SchematizerLayoutError("generated schematic has no root uuid")


def promote_ground_symbols(text: str, *, project: str) -> str:
    """Turn AGND/DGND global labels into explicit ground power symbols.

    The schematizer engine has no power symbol for these custom ground nets and
    draws them as labels. G3 accepts a ground only through a power symbol bound
    to the pin, so promotion substitutes a symbol at the label anchor. Remaining
    signal labels become plain local labels: they name a net that is already
    wired, so a cross-reference tag would only add clutter. Net names and
    connectivity are unchanged; the export netlist is re-verified afterwards.
    """
    label_pattern = re.compile(
        r'^  \(global_label "(?P<name>' + "|".join(sorted(_GROUND_NET_NAMES)) + r')"$',
        re.MULTILINE,
    )
    matches = list(label_pattern.finditer(text))
    if matches:
        root_uuid = _root_uuid(text)
        names = sorted({match.group("name") for match in matches})
        insert_at = text.index("  (lib_symbols\n") + len("  (lib_symbols\n")
        libs = "".join(
            _GROUND_LIB_TEMPLATE.format(name=name, glyph=_ground_glyph(name)) for name in names
        )
        text = text[:insert_at] + libs + text[insert_at:]
        counter = 0
        shown: set[str] = set()
        replacements: list[tuple[int, int, str]] = []
        for match in label_pattern.finditer(text):
            start = match.start()
            end = _balanced_end(text, start)
            node = parse(text[start:end])
            at = first_child(node, "at")
            if at is None:
                continue
            x = scalar(at, 1) or "0"
            y = scalar(at, 2) or "0"
            name = scalar(node, 1) or ""
            value_hidden = " (hide yes)" if name in shown else ""
            shown.add(name)
            counter += 1
            ref = f"#PWR{900 + counter:03d}"
            replacements.append(
                (
                    start,
                    end,
                    _GROUND_INSTANCE_TEMPLATE.format(
                        name=name,
                        x=x,
                        y=y,
                        angle="0",
                        value_y=f"{float(y) + 3.81:.2f}",
                        value_hidden=value_hidden,
                        ref=ref,
                        uuid=uuid.uuid5(_GROUND_UUID_NAMESPACE, f"symbol:{name}:{x}:{y}:{ref}"),
                        pin_uuid=uuid.uuid5(_GROUND_UUID_NAMESPACE, f"pin:{name}:{x}:{y}:{ref}"),
                        project=project,
                        root_uuid=root_uuid,
                    ),
                )
            )
        for start, end, replacement in reversed(replacements):
            text = text[:start] + replacement + text[end:]
    return _global_to_local_labels(text)


_LABEL_FONT_MM = 1.27
_LABEL_TEXT_ABOVE_MM = 1.10
_LABEL_TEXT_BELOW_MM = 0.71
_LABEL_CHAR_MM = _LABEL_FONT_MM * 0.8


def _place_net_labels(text: str, netlist: Netlist) -> str:
    """Draw every named net at a wire endpoint, text outside the wire.

    The engine keeps net names in hidden labels on wire interiors, which the SVG
    renders as text struck through by the very wire it names. This pass removes
    those labels and puts a visible pair (source and sink) at real wire
    endpoints, justified away from the segment. When a net has no second free
    endpoint, a short straight stub is added and the label sits at its tip. The
    anchors stay on the grid, so the semantic ports do too.
    """
    try:
        root = parse(text)
    except SexprError:
        return text
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        return text
    pins = placed_pins(root, library_pins(lib_symbols))
    segments = wires(root)
    clusters = _wire_clusters(segments, pins)
    pin_points = {_point_key(point) for point in pins.values()}
    bodies = [box for _reference, box in body_boxes_for(root, lib_symbols)]
    power_names = _power_net_names(root)
    chosen: list[tuple[float, float, float, float]] = []
    labels: list[str] = []
    stubs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    junctions: list[tuple[float, float]] = []
    for name, members in sorted(netlist.nets.items()):
        if name.startswith("unconnected-") or name in power_names:
            continue
        cluster = _net_cluster(members, pins, clusters, segments)
        if not cluster:
            continue
        slots = _label_slots(name, cluster, pin_points, segments, chosen, bodies, stubs, junctions)
        for point, justify, stub in slots:
            chosen.append(_label_box(name, point, justify))
            labels.append(
                f'  (label "{name}" (at {point[0]:g} {point[1]:g} 0)\n'
                f"    (effects (font (size {_LABEL_FONT_MM:g} {_LABEL_FONT_MM:g})) "
                f"(justify {justify})))"
            )
            _ = stub
    text = _drop_local_labels(text)
    additions = _stub_blocks(stubs, junctions) + labels
    if not additions:
        return text
    stripped = text.rstrip()
    if not stripped.endswith(")"):
        return text
    return stripped[:-1] + "\n".join(additions) + "\n)\n"


def _stub_blocks(
    stubs: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    junctions: Sequence[tuple[float, float]],
) -> list[str]:
    namespace = uuid.UUID("5d1e2f3a-4b6c-4d7e-8f90-1a2b3c4d5e6f")
    blocks: list[str] = []
    for start, end in stubs:
        key = f"stub:{start[0]:g}:{start[1]:g}:{end[0]:g}:{end[1]:g}"
        blocks.append(
            "  (wire\n"
            f"    (pts (xy {start[0]:g} {start[1]:g}) (xy {end[0]:g} {end[1]:g}))\n"
            "    (stroke (width 0) (type default))\n"
            f"    (uuid {uuid.uuid5(namespace, key)}))"
        )
    for point in junctions:
        key = f"junction:{point[0]:g}:{point[1]:g}"
        blocks.append(
            "  (junction\n"
            f"    (at {point[0]:g} {point[1]:g})\n"
            "    (diameter 0)\n"
            "    (color 0 0 0 0)\n"
            f"    (uuid {uuid.uuid5(namespace, key)}))"
        )
    return blocks


def _point_key(point: tuple[float, float]) -> tuple[float, float]:
    return (round(point[0], 3), round(point[1], 3))


def _wire_clusters(
    segments: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    pins: Mapping[tuple[str, str], tuple[float, float]],
) -> dict[tuple[float, float], tuple[float, float]]:
    parent: dict[tuple[float, float], tuple[float, float]] = {}

    def find(node: tuple[float, float]) -> tuple[float, float]:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(left: tuple[float, float], right: tuple[float, float]) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[left_root] = right_root

    for start, end in segments:
        union(_point_key(start), _point_key(end))
    for point in pins.values():
        find(_point_key(point))
    for point in pins.values():
        key = _point_key(point)
        for start, end in segments:
            if close_point(point, start) or close_point(point, end):
                union(key, _point_key(start))
    return {node: find(node) for node in list(parent)}


def _net_cluster(
    members: Iterable[tuple[str, str]],
    pins: Mapping[tuple[str, str], tuple[float, float]],
    clusters: Mapping[tuple[float, float], tuple[float, float]],
    segments: Sequence[tuple[tuple[float, float], tuple[float, float]]],
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    roots = {
        clusters.get(_point_key(point))
        for ref, pin in members
        if (point := pins.get((ref, pin))) is not None
    }
    roots.discard(None)
    return [(start, end) for start, end in segments if clusters.get(_point_key(start)) in roots]


def _label_box(
    name: str, point: tuple[float, float], justify: str
) -> tuple[float, float, float, float]:
    width = max(1.27, len(name) * _LABEL_CHAR_MM)
    x, y = point
    if justify == "right":
        return (x - width, y - _LABEL_TEXT_ABOVE_MM, x, y + _LABEL_TEXT_BELOW_MM)
    return (x, y - _LABEL_TEXT_ABOVE_MM, x + width, y + _LABEL_TEXT_BELOW_MM)


def _label_slots(
    name: str,
    cluster: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    pin_points: set[tuple[float, float]],
    segments: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    chosen: Sequence[tuple[float, float, float, float]],
    bodies: Sequence[tuple[float, float, float, float]],
    stubs: list[tuple[tuple[float, float], tuple[float, float]]],
    junctions: list[tuple[float, float]],
) -> list[tuple[tuple[float, float], str, tuple[tuple[float, float], tuple[float, float]] | None]]:
    """Return the source and sink label slots for a net.

    A single label is a §4 error, so the second slot is taken from another
    endpoint or, when only one endpoint is free, from a short perpendicular stub
    whose tip is still on the grid.
    """
    endpoints = sorted({_point_key(point) for segment in cluster for point in segment})
    endpoints.sort(key=lambda point: (point in pin_points, point[1], point[0]))
    slots: list[
        tuple[tuple[float, float], str, tuple[tuple[float, float], tuple[float, float]] | None]
    ] = []
    used = list(chosen)
    taken: set[tuple[float, float]] = set()
    for point in endpoints:
        if point in taken:
            continue
        justify = _outward_justify(point, cluster)
        box = _label_box(name, point, justify)
        if any(_segment_enters_box(start, end, box) for start, end in segments):
            continue
        if any(_boxes_intersect(box, body) for body in bodies):
            continue
        if any(_boxes_intersect(box, other) for other in used):
            continue
        used.append(box)
        taken.add(point)
        slots.append((point, justify, None))
        if len(slots) == 2:
            return slots
    while len(slots) < 2:
        stub_slot = _stub_slot(name, cluster, segments, bodies, used, stubs, junctions, pin_points)
        if stub_slot is None:
            break
        tip, justify, stub = stub_slot
        used.append(_label_box(name, tip, justify))
        stubs.append(stub)  # type: ignore[arg-type]
        slots.append(stub_slot)
    return slots


def _stub_slot(
    name: str,
    cluster: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    segments: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    bodies: Sequence[tuple[float, float, float, float]],
    used: Sequence[tuple[float, float, float, float]],
    stubs: list[tuple[tuple[float, float], tuple[float, float]]],
    junctions: list[tuple[float, float]],
    pin_points: set[tuple[float, float]],
) -> tuple[tuple[float, float], str, tuple[tuple[float, float], tuple[float, float]]] | None:
    endpoints = sorted({_point_key(point) for segment in cluster for point in segment})
    for point in endpoints:
        incident = [
            (start, end)
            for start, end in cluster
            if _point_key(start) == point or _point_key(end) == point
        ]
        horizontal = any(abs(start[1] - end[1]) <= 0.001 for start, end in incident)
        for length in (2.54, 3.81, 5.08, 6.35, 7.62, 10.16):
            offsets: list[tuple[float, float]] = []
            if horizontal:
                offsets.extend([(0.0, -length), (0.0, length)])
                for start, end in incident:
                    if abs(start[1] - end[1]) > 0.001:
                        continue
                    other = end if _point_key(start) == point else start
                    offsets.append(((length if other[0] < point[0] else -length), 0.0))
            else:
                offsets.extend([(-length, 0.0), (length, 0.0)])
                for start, end in incident:
                    if abs(start[0] - end[0]) > 0.001:
                        continue
                    other = end if _point_key(start) == point else start
                    offsets.append((0.0, (length if other[1] < point[1] else -length)))
            for dx, dy in dict.fromkeys(offsets):
                tip = (point[0] + dx, point[1] + dy)
                stub = (point, tip)
                result = _stub_slot_try(
                    name,
                    tip,
                    stub,
                    point,
                    incident,
                    segments,
                    bodies,
                    used,
                    stubs,
                    junctions,
                    pin_points,
                    dx,
                )
                if result is not None:
                    return result
    return None


def _stub_slot_try(
    name: str,
    tip: tuple[float, float],
    stub: tuple[tuple[float, float], tuple[float, float]],
    point: tuple[float, float],
    incident: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    segments: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    bodies: Sequence[tuple[float, float, float, float]],
    used: Sequence[tuple[float, float, float, float]],
    stubs: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    junctions: list[tuple[float, float]],
    pin_points: set[tuple[float, float]],
    dx: float,
):
    if any(_point_in_box(tip, body) for body in bodies):
        return None
    if any(_stub_hits_other(stub, other) for other in stubs):
        return None
    justify = "left" if dx > 0 else "right" if dx < 0 else ("left" if tip[0] < 210.0 else "right")
    box = _label_box(name, tip, justify)
    if any(_segment_enters_box(start, end, box) for start, end in segments):
        return None
    if any(_boxes_intersect(box, body) for body in bodies):
        return None
    if any(_boxes_intersect(box, other) for other in used):
        return None
    _need_junction(point, incident, junctions, pin_points)
    return tip, justify, stub


def _stub_hits_other(
    stub: tuple[tuple[float, float], tuple[float, float]],
    other: tuple[tuple[float, float], tuple[float, float]],
) -> bool:
    return bool({stub[0], stub[1]} & {other[0], other[1]})


def _need_junction(
    point: tuple[float, float],
    incident: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    junctions: list[tuple[float, float]],
    pin_points: set[tuple[float, float]],
) -> None:
    if (point in pin_points or len(incident) >= 2) and point not in junctions:
        junctions.append(point)


def _outward_justify(
    point: tuple[float, float],
    cluster: Sequence[tuple[tuple[float, float], tuple[float, float]]],
) -> str:
    for start, end in cluster:
        start_key, end_key = _point_key(start), _point_key(end)
        if start_key != point and end_key != point:
            continue
        other = end if start_key == point else start
        if abs(other[1] - point[1]) <= 0.001:
            return "right" if other[0] > point[0] else "left"
        return "left" if point[0] < 210.0 else "right"
    return "left"


def _segment_enters_box(
    start: tuple[float, float],
    end: tuple[float, float],
    box: tuple[float, float, float, float],
) -> bool:
    x1, y1, x2, y2 = box
    for step in range(21):
        t = step / 20.0
        x = start[0] + (end[0] - start[0]) * t
        y = start[1] + (end[1] - start[1]) * t
        if x1 < x < x2 and y1 < y < y2:
            return True
    return False


def _boxes_intersect(
    left: tuple[float, float, float, float],
    right: tuple[float, float, float, float],
) -> bool:
    return not (
        left[2] <= right[0] or right[2] <= left[0] or left[3] <= right[1] or right[3] <= left[1]
    )


def _drop_local_labels(text: str) -> str:
    pattern = re.compile(r'(?m)^  \(label "')
    replacements = [
        (match.start(), _balanced_end(text, match.start()), "") for match in pattern.finditer(text)
    ]
    for start, end, replacement in reversed(replacements):
        text = text[:start] + replacement + text[end:]
    return text


def _power_net_names(root: Node) -> set[str]:
    names: set[str] = set()
    for symbol in child_lists(root, "symbol"):
        lib_id = child_value(symbol, "lib_id") or ""
        reference = _property(symbol, "Reference")
        if not lib_id.startswith("power:") and not reference.startswith("#PWR"):
            continue
        if lib_id.startswith("power:"):
            names.add(lib_id.split(":", 1)[1])
        value = _property(symbol, "Value")
        if value:
            names.add(value)
    return names


def _global_to_local_labels(text: str) -> str:
    """Rewrite remaining global labels as local labels, dropping their shape tag."""
    pattern = re.compile(r'^  \(global_label "(?P<name>[^"]+)"$', re.MULTILINE)
    replacements: list[tuple[int, int, str]] = []
    for match in pattern.finditer(text):
        start = match.start()
        end = _balanced_end(text, start)
        block = text[start:end].replace('(global_label "', '(label "', 1)
        block = re.sub(r"\n    \(shape [a-z_]+\)", "", block)
        replacements.append((start, end, block))
    for start, end, replacement in reversed(replacements):
        text = text[:start] + replacement + text[end:]
    return text


@dataclass(frozen=True)
class PromoteResult:
    schematic_path: Path
    components: int
    nets: int
    options: LayoutOptions


def promote_board(
    context: Context,
    *,
    seed: int | None = None,
    tries: int | None = None,
    preset: str | None = None,
    overrides: Mapping[str, object] | None = None,
) -> PromoteResult:
    """Generate a flat schematic and replace the committed one after verification."""
    board_root: Path = context.root
    schematic_path = board_root / SCHEMATIC_PATH
    original = schematic_path.read_text(encoding="utf-8")
    netlist = parse_netlist(export_netlist(board_root).read_text(encoding="utf-8"))
    canonical = netlist.canonical()
    config = load_layout_config(board_root)
    merged = dict(overrides or {})
    if seed is not None:
        merged["seed"] = seed
    if tries is not None:
        merged["tries"] = tries
    options = resolve_layout_options(config.layout, preset=preset or "readable", overrides=merged)
    if "label_local_nets" not in merged:
        options = replace(options, label_local_nets=False)
    document = build_generic_netlist(
        original,
        netlist,
        top_name=context.board_id,
        substitutions=config.symbol_substitutions,
        symbol_dirs=(board_root / "design",),
    )
    work = board_root / "output" / "schematizer-flat"
    kicad_dir, _ = render_best_candidate(
        document,
        work,
        options=options,
        label="promote",
        kinds_by_lib=symbol_kinds_by_lib(board_root, original),
        board_root=board_root,
    )
    generated = kicad_dir / f"{context.board_id}.kicad_sch"
    promoted = promote_ground_symbols(
        generated.read_text(encoding="utf-8"), project=context.board_id
    )
    promoted = _normalize_power_angles(promoted)
    promoted = _hide_power_values(promoted)
    promoted = _add_power_legend(promoted)
    promoted = _avoid_text_wire(promoted)
    promoted = _place_net_labels(promoted, netlist)
    with tempfile.TemporaryDirectory() as temporary:
        staging = Path(temporary)
        (staging / "design").mkdir()
        (staging / SCHEMATIC_PATH).write_text(promoted, encoding="utf-8")
        staged = parse_netlist(export_netlist(staging).read_text(encoding="utf-8"))
        if staged.canonical() != canonical:
            raise SchematizerLayoutError(
                "promoted schematic netlist differs from the committed netlist; "
                "the committed schematic was left unchanged"
            )
    schematic_path.write_text(promoted, encoding="utf-8")
    return PromoteResult(
        schematic_path=schematic_path,
        components=len(netlist.components),
        nets=len(netlist.nets),
        options=options,
    )


__all__ = [
    "LAYOUT_CONFIG",
    "LAYOUT_PRESETS",
    "LayoutConfig",
    "LayoutOptions",
    "PromoteResult",
    "RelayoutResult",
    "SchematizerLayoutError",
    "build_generic_netlist",
    "load_layout_config",
    "promote_board",
    "promote_ground_symbols",
    "render_candidate",
    "resolve_layout_options",
]
