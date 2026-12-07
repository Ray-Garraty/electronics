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
import json
import re
import shutil
import tempfile
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, cast

import yaml

from harness.gates.netlist import Netlist, parse_netlist
from harness.gates.schematic import (
    SCHEMATIC_PATH,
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
    best_score: tuple[int, int, float, float, float] | None = None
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
) -> tuple[int, int, float, float, float] | None:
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
) -> tuple[int, int, float, float, float]:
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
        float(cast(float, metrics.get("text_overlaps", 0))),
        float(cast(float, metrics.get("part_overlaps", 0))),
        float(cast(float, metrics.get("crossings", 0))),
    )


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
    text = _normalize_pin_numbers(text, kinds_by_lib or {})
    text = _normalize_label_rotation(text, paper_width)
    return _insert_junctions(text)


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
    options = resolve_layout_options(config.layout, preset=preset, overrides=merged)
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
