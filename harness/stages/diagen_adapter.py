"""Board-agnostic adapter from the canonical netlist and KiCad symbols to diagen.

The committed schematic and its exported netlist remain the manufacturing source
of truth. This module does not place or route: it imports the embedded
``lib_symbols`` geometry into diagen primitives, preserves pin numbers, names and
units, and builds the diagen ``Circuit`` the layout engine consumes.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from diagen.geom import Circle, Line, Poly, Text, prim_box, union
from diagen.netlist import Circuit, Component
from diagen.symbols import Pin, SymbolDef

from harness.gates.netlist import Netlist, normalize_net_name
from harness.gates.schematic import schematic_title
from harness.gates.sexpr import (
    Node,
    child_lists,
    child_value,
    first_child,
    head,
    parse,
    scalar,
    sub_unit,
)
from harness.render.schematic import diagen_text_metrics
from harness.render.values import ground_glyphs

GRID_MM = 1.27
_GRID_TOL = 1e-6
_UNCONNECTED = "unconnected-"
_TWO_TERMINAL = {"resistor", "capacitor", "inductor", "fuse"}
_DIODE_TYPES = {"diode", "zener"}
_CONNECTOR_TOKENS = ("CONN", "HEADER", "JACK", "BNC", "COAX", "BANANA", "PLUG", "SOCKET")
_SUPPLY_NAMES = {"vcc", "vdd", "vbat", "vsup", "avdd", "dvdd"}
_POWER_FLAG = "PWR_FLAG"
_TEXT_TYPES = {"resistor", "capacitor", "inductor", "fuse", "diode", "opamp"}
_GROUND_NAMES = {"0", "gnd", "ground", "vss", "agnd", "dgnd", "com"}


class DiagenAdapterError(Exception):
    """The schematic or netlist cannot be translated into a diagen circuit."""


@dataclass(frozen=True)
class _RawPin:
    number: str
    name: str
    x: float
    y: float
    direction: str
    electrical: str
    hidden: bool


@dataclass(frozen=True)
class _RawSymbol:
    prims: list[object]
    pins: list[_RawPin]
    body: tuple[float, float, float, float]


@dataclass(frozen=True)
class _KiCadSpec:
    symbol: SymbolDef
    order: list[str]

    def build(self, comp: object, opts: object) -> SymbolDef:
        _ = comp, opts
        return self.symbol


@dataclass(frozen=True)
class LayoutHints:
    """Board layout intent translated from ``design/schematic_layout.yaml``."""

    regions: tuple[str, ...]
    region_of: Mapping[str, str]
    unit_regions: Mapping[tuple[str, int], str]
    rails: Mapping[str, str]
    decoupling: Mapping[str, str]
    no_connects: frozenset[tuple[str, str]]
    ranks: Mapping[str, int]
    bus_nets: tuple[str, ...]


@dataclass(frozen=True)
class ImportedPin:
    canonical: str
    number: str
    name: str
    hidden: bool
    unit: int
    net: str | None
    no_connect: bool


@dataclass(frozen=True)
class ImportedSymbol:
    component_id: str
    reference: str
    unit: int
    lib_id: str
    logical_type: str
    value: str
    footprint: str
    datasheet: str
    symbol: SymbolDef
    pins: Mapping[str, ImportedPin]


@dataclass(frozen=True)
class SymbolTable:
    symbols: Mapping[str, ImportedSymbol]
    no_connects: frozenset[tuple[str, str]]
    rails: Mapping[str, str]

    def pins_by_reference(self) -> dict[str, set[str]]:
        result: dict[str, set[str]] = {}
        for entry in self.symbols.values():
            result.setdefault(entry.reference, set()).update(
                pin.number for pin in entry.pins.values()
            )
        return result


def _number(node: Node | None, index: int = 1) -> float | None:
    value = scalar(node, index) if node is not None else None
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _point(node: Node | None) -> tuple[float, float] | None:
    x = _number(node, 1)
    y = _number(node, 2)
    if x is None or y is None:
        return None
    return x, y


def _grid(x: float, y: float) -> tuple[float, float]:
    return x / GRID_MM, -y / GRID_MM


def _grid_point(node: Node | None, label: str) -> tuple[float, float]:
    point = _point(node)
    if point is None:
        raise DiagenAdapterError(f"{label}: missing or invalid coordinate")
    gx = point[0] / GRID_MM
    gy = -point[1] / GRID_MM
    if abs(gx - round(gx)) > _GRID_TOL or abs(gy - round(gy)) > _GRID_TOL:
        raise DiagenAdapterError(
            f"{label}: pin coordinate ({point[0]}, {point[1]}) mm is off the {GRID_MM} mm grid"
        )
    return round(gx), round(gy)


def _pin_direction(angle: float) -> str:
    return {0: "L", 90: "D", 180: "R", 270: "U"}.get(round(angle) % 360, "L")


def _diagen_kind(electrical: str) -> str | None:
    if electrical == "input":
        return "in"
    if electrical == "output":
        return "out"
    return None


def _hidden(node: Node) -> bool:
    return "hide" in node or first_child(node, "hide") is not None


def _poly_points(node: Node) -> list[tuple[float, float]]:
    points = first_child(node, "pts")
    if points is None:
        return []
    result: list[tuple[float, float]] = []
    for xy in child_lists(points, "xy"):
        point = _point(xy)
        if point is not None:
            result.append(point)
    return result


def _fill(node: Node) -> str:
    fill = first_child(node, "fill")
    kind = child_value(fill, "type") if fill is not None else None
    return "white" if kind in ("background", "outline") else "none"


def _arc_points(
    start: tuple[float, float], mid: tuple[float, float], end: tuple[float, float]
) -> list[tuple[float, float]]:
    ax, ay = start
    bx, by = mid
    cx, cy = end
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return [start, mid, end]
    ux = (
        (ax * ax + ay * ay) * (by - cy)
        + (bx * bx + by * by) * (cy - ay)
        + (cx * cx + cy * cy) * (ay - by)
    ) / d
    uy = (
        (ax * ax + ay * ay) * (cx - bx)
        + (bx * bx + by * by) * (ax - cx)
        + (cx * cx + cy * cy) * (bx - ax)
    ) / d
    radius = math.hypot(ax - ux, ay - uy)
    angles = [math.atan2(py - uy, px - ux) for px, py in (start, mid, end)]
    start_angle, mid_angle, end_angle = angles
    sweep = (end_angle - start_angle) % (2 * math.pi)
    mid_sweep = (mid_angle - start_angle) % (2 * math.pi)
    if mid_sweep > sweep:
        sweep -= 2 * math.pi
    steps = 16
    return [
        (
            ux + radius * math.cos(start_angle + sweep * index / steps),
            uy + radius * math.sin(start_angle + sweep * index / steps),
        )
        for index in range(steps + 1)
    ]


def _text_prim(node: Node) -> Text | None:
    value = scalar(node, 1)
    position = _point(first_child(node, "at"))
    if value is None or position is None:
        return None
    effects = first_child(node, "effects")
    font = first_child(effects, "font") if effects is not None else None
    size = _number(first_child(font, "size") if font is not None else None, 1)
    gx, gy = _grid(*position)
    return Text((gx, gy), value, "c", (size or GRID_MM) / GRID_MM)


def _polyline_prim(node: Node, closed: bool) -> list[object]:
    points = [_grid(x, y) for x, y in _poly_points(node)]
    if len(points) < 2:
        return []
    if closed and points[0] == points[-1]:
        return [Poly(points, _fill(node))]
    return [Line(points)]


def _rectangle_prim(node: Node) -> list[object]:
    start = _point(first_child(node, "start"))
    end = _point(first_child(node, "end"))
    if start is None or end is None:
        return []
    (x1, y1), (x2, y2) = _grid(*start), _grid(*end)
    return [Poly([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], _fill(node))]


def _circle_prim(node: Node) -> list[object]:
    center = _point(first_child(node, "center"))
    radius = _number(first_child(node, "radius"))
    if center is None or radius is None:
        return []
    gx, gy = _grid(*center)
    return [Circle((gx, gy), radius / GRID_MM, _fill(node))]


def _arc_prim(node: Node) -> list[object]:
    start = _point(first_child(node, "start"))
    mid = _point(first_child(node, "mid"))
    end = _point(first_child(node, "end"))
    if start is None or mid is None or end is None:
        return []
    return [Line([_grid(x, y) for x, y in _arc_points(start, mid, end)])]


def _graphic_prims(node: Node) -> list[object]:
    kind = head(node)
    if kind in ("polyline", "bezier"):
        return _polyline_prim(node, closed=kind == "polyline")
    if kind == "rectangle":
        return _rectangle_prim(node)
    if kind == "circle":
        return _circle_prim(node)
    if kind == "arc":
        return _arc_prim(node)
    if kind == "text":
        prim = _text_prim(node)
        return [prim] if prim is not None else []
    return []


def _pin_lead(node: Node, at: tuple[float, float], angle: float, length: float) -> Line:
    dx, dy = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}.get(round(angle) % 360, (1, 0))
    inner = (at[0] + dx * length, at[1] + dy * length)
    return Line([_grid(*at), _grid(*inner)])


def _raw_pin(node: Node, lib_id: str) -> _RawPin:
    number = child_value(node, "number")
    at = first_child(node, "at")
    if not number or at is None:
        raise DiagenAdapterError(f"{lib_id}: pin has no number or position")
    x = _number(at, 1)
    y = _number(at, 2)
    angle = _number(at, 3) or 0.0
    if x is None or y is None:
        raise DiagenAdapterError(f"{lib_id} pin {number}: invalid position")
    _grid_point(at, f"{lib_id} pin {number}")
    name = child_value(node, "name") or ""
    return _RawPin(
        number=number,
        name=name,
        x=x,
        y=y,
        direction=_pin_direction(angle),
        electrical=node[1] if len(node) > 1 and isinstance(node[1], str) else "",
        hidden=_hidden(node),
    )


def _raw_symbol(lib_symbol: Node, unit: int) -> _RawSymbol:
    lib_id = scalar(lib_symbol, 1) or ""
    prims: list[object] = []
    graphics: list[object] = []
    pins: list[_RawPin] = []
    for sub in child_lists(lib_symbol, "symbol"):
        sub_unit_id = sub_unit(scalar(sub, 1))
        if sub_unit_id not in (None, 0, unit):
            continue
        for child in sub[1:]:
            if head(child) == "pin":
                raw = _raw_pin(child, lib_id)
                pins.append(raw)
                at = _point(first_child(child, "at"))
                length = _number(first_child(child, "length")) or 0.0
                angle = _number(first_child(child, "at"), 3) or 0.0
                if at is not None:
                    prims.append(_pin_lead(child, at, angle, length))
            else:
                added = _graphic_prims(child)
                prims.extend(added)
                graphics.extend(added)
    body_boxes = [prim_box(prim) for prim in graphics]
    if not body_boxes:
        body_boxes = [
            (pin.x / GRID_MM, -pin.y / GRID_MM, pin.x / GRID_MM, -pin.y / GRID_MM) for pin in pins
        ]
    box = union(body_boxes) or (0.0, 0.0, 0.0, 0.0)
    return _RawSymbol(prims, pins, box)


def _token(lib_id: str) -> str:
    return lib_id.rsplit(":", 1)[-1].upper()


def _looks_like_opamp(pins: list[_RawPin]) -> bool:
    names = {pin.name.strip().lower() for pin in pins}
    has_output = any(pin.electrical == "output" for pin in pins)
    return bool(names & {"+", "-", "in+", "in-"}) and has_output


_LOGICAL_TYPES: tuple[tuple[set[str], tuple[str, ...], str], ...] = (
    ({_POWER_FLAG}, (), "pwr_flag"),
    ({"R", "RES", "RESISTOR"}, (), "resistor"),
    ({"C", "CAP", "CAPACITOR"}, (), "capacitor"),
    ({"LED"}, ("LED_",), "diode"),
    (set(), ("ZENER", "BZX84", "D_ZENER"), "zener"),
    ({"D", "DIODE"}, (), "diode"),
    ({"L", "INDUCTOR"}, (), "inductor"),
    ({"FUSE"}, ("FUSE_", "FUSE"), "fuse"),
    ({"SW"}, ("SW_", "SW"), "switch"),
    (
        {"NMOS", "PMOS", "Q_NMOS_GSD", "Q_PMOS_GSD", "AO3400A"},
        ("NMOS", "PMOS", "Q_N", "Q_P"),
        "transistor",
    ),
    ({"SCR"}, ("SCR", "BT169", "THYRISTOR"), "thyristor"),
)


def _logical_type(lib_id: str, pins: list[_RawPin]) -> str:
    symbol_name = _token(lib_id)
    if "NET_TIE" in symbol_name or "NETTIE" in symbol_name:
        return "net_tie"
    for exact, prefixes, kind in _LOGICAL_TYPES:
        if symbol_name in exact or symbol_name.startswith(prefixes):
            return kind
    if any(marker in symbol_name for marker in _CONNECTOR_TOKENS):
        return "connector"
    if _looks_like_opamp(pins):
        return "opamp"
    return "ic"


def _pin_sort_key(pin: _RawPin) -> tuple[int, object]:
    return (0, int(pin.number)) if pin.number.isdigit() else (1, pin.number)


def _two_terminal_map(pins: list[_RawPin], lib_id: str) -> dict[str, _RawPin]:
    if len(pins) != 2:
        raise DiagenAdapterError(f"{lib_id}: expected 2 pins, found {len(pins)}")
    ordered = sorted(pins, key=_pin_sort_key)
    return {"a": ordered[0], "b": ordered[1]}


def _diode_map(pins: list[_RawPin], lib_id: str) -> dict[str, _RawPin]:
    active = [pin for pin in pins if not pin.hidden]
    if len(active) != 2:
        raise DiagenAdapterError(f"{lib_id}: expected 2 active pins, found {len(active)}")
    anode = next((p for p in active if p.name.strip().upper() in {"A", "ANODE"}), None)
    cathode = next((p for p in active if p.name.strip().upper() in {"K", "C", "CATHODE"}), None)
    if anode is None or cathode is None:
        anode, cathode = sorted(active, key=_pin_sort_key)
    mapping = {"a": anode, "b": cathode}
    for pin in pins:
        if pin is not anode and pin is not cathode:
            mapping[pin.number] = pin
    return mapping


def _opamp_name(pin: _RawPin) -> str | None:
    name = pin.name.strip().lower()
    if name in {"+", "in+", "inp"}:
        return "+"
    if name in {"-", "in-", "inn"}:
        return "-"
    if name in {"out", "~"} or pin.electrical == "output":
        return "out"
    if name in {"v+", "vcc", "vdd", "vs+"}:
        return "v+"
    if name in {"v-", "vee", "vss", "vs-"}:
        return "v-"
    return None


def _canonical_map(logical: str, pins: list[_RawPin], lib_id: str) -> dict[str, _RawPin]:
    if logical in _TWO_TERMINAL:
        return _two_terminal_map(pins, lib_id)
    if logical in _DIODE_TYPES:
        return _diode_map(pins, lib_id)
    if logical == "opamp":
        mapping: dict[str, _RawPin] = {}
        for pin in pins:
            canonical = _opamp_name(pin)
            if canonical is not None and canonical not in mapping:
                mapping[canonical] = pin
        if not {"+", "-", "out"} <= mapping.keys():
            raise DiagenAdapterError(f"{lib_id}: op-amp pins do not include +, - and out")
        return mapping
    return {pin.number: pin for pin in pins}


def _canonical_order(logical: str, pins: Mapping[str, _RawPin]) -> list[str]:
    if logical == "opamp":
        return [name for name in ("+", "-", "out", "v+", "v-") if name in pins]
    if logical in _TWO_TERMINAL or logical in _DIODE_TYPES:
        extras = sorted(
            (name for name in pins if name not in ("a", "b")),
            key=lambda name: (0, int(name)) if name.isdigit() else (1, name),
        )
        return ["a", "b", *extras]
    return sorted(pins, key=lambda name: (0, int(name)) if name.isdigit() else (1, name))


def _symbol_def(
    logical: str, pins: Mapping[str, _RawPin], raw: _RawSymbol, lib_id: str, unit: int
) -> SymbolDef:
    diagen_pins: dict[str, Pin] = {}
    for canonical, pin in pins.items():
        gx = round(pin.x / GRID_MM)
        gy = round(-pin.y / GRID_MM)
        diagen_pins[canonical] = Pin(
            pin.name or canonical,
            gx,
            gy,
            pin.direction,
            _diagen_kind(pin.electrical),
            number=pin.number,
            hidden=pin.hidden,
            unit=unit,
            lib_id=lib_id,
        )
    body = raw.body
    label_spot = ((body[0] + body[2]) / 2, body[1] - 0.3, "s")
    two_terminal = logical in _TWO_TERMINAL or logical in _DIODE_TYPES
    return SymbolDef(
        logical,
        diagen_pins,
        list(raw.prims),
        raw.body,
        two_terminal=two_terminal,
        label_spot=label_spot if not two_terminal else None,
        polar=logical in _DIODE_TYPES,
        label_default="name" if logical in {"opamp", "ic", "connector"} else "both",
        lib_id=lib_id,
        unit=unit,
    )


def _properties(node: Node) -> dict[str, str]:
    result: dict[str, str] = {}
    for prop in child_lists(node, "property"):
        name = scalar(prop, 1)
        value = scalar(prop, 2)
        if name is not None:
            result[name] = value or ""
    return result


def _reference(node: Node) -> str:
    return _properties(node).get("Reference", "")


def _placed_symbols(root: Node) -> dict[str, list[tuple[int, Node]]]:
    placed: dict[str, list[tuple[int, Node]]] = {}
    for node in child_lists(root, "symbol"):
        reference = _reference(node)
        if not reference or reference.startswith("#"):
            continue
        lib_id = child_value(node, "lib_id") or ""
        if lib_id.startswith("power:"):
            continue
        unit = int(child_value(node, "unit") or "1")
        placed.setdefault(reference, []).append((unit, node))
    return placed


def _power_rails(root: Node, netlist: Netlist) -> dict[str, str]:
    rails: dict[str, str] = {}
    for node in child_lists(root, "symbol"):
        lib_id = child_value(node, "lib_id") or ""
        if not lib_id.startswith("power:"):
            continue
        value = _properties(node).get("Value") or lib_id.rsplit(":", 1)[-1]
        net = normalize_net_name(value)
        if net not in netlist.nets:
            continue
        kind = _rail_kind(net)
        if kind is not None:
            rails[net] = kind
    return rails


def _rail_kind(net: str) -> str | None:
    lowered = net.lower().lstrip("/")
    if lowered in _GROUND_NAMES or "gnd" in lowered:
        return "gnd"
    if lowered in _SUPPLY_NAMES or lowered.startswith("+"):
        return "pos"
    if lowered.startswith("-") or lowered in {"vee", "v-"}:
        return "neg"
    return None


def _net_index(netlist: Netlist) -> tuple[dict[tuple[str, str], str], set[tuple[str, str]]]:
    nets: dict[tuple[str, str], str] = {}
    no_connects: set[tuple[str, str]] = set()
    for name, nodes in netlist.nets.items():
        if name.lower().startswith(_UNCONNECTED):
            no_connects.update(nodes)
            continue
        for node in nodes:
            nets[node] = name
    return nets, no_connects


def _circuit_component(
    reference: str,
    unit: int,
    node: Node,
    lib_id: str,
    raw: _RawSymbol,
    logical: str,
    canonical: Mapping[str, _RawPin],
    nets: Mapping[tuple[str, str], str],
    nc_pins: set[tuple[str, str]],
    component_id: str,
    label: bool,
) -> tuple[Component, dict[str, ImportedPin], set[tuple[str, str]]]:
    properties = _properties(node)
    symbol = _symbol_def(logical, canonical, raw, lib_id, unit)
    pins: dict[str, str] = {}
    imported: dict[str, ImportedPin] = {}
    no_connects: set[tuple[str, str]] = set()
    for name in _canonical_order(logical, canonical):
        pin = canonical[name]
        key = (reference, pin.number)
        net = nets.get(key)
        nc = key in nc_pins or net is None
        if nc or net is None:
            no_connects.add(key)
            net = None
            nc = True
        else:
            pins[name] = net
        imported[name] = ImportedPin(
            canonical=name,
            number=pin.number,
            name=pin.name,
            hidden=pin.hidden,
            unit=unit,
            net=net if not nc else None,
            no_connect=nc,
        )
    attrs = {
        "value": properties.get("Value", ""),
        "footprint": properties.get("Footprint", ""),
        "datasheet": properties.get("Datasheet", ""),
    }
    if label:
        attrs["label"] = reference
    else:
        attrs["labels"] = "none"
    component = Component(
        id=component_id,
        type=logical,
        spec=_KiCadSpec(symbol, _canonical_order(logical, canonical)),
        pins=pins,
        attrs=attrs,
    )
    return component, imported, no_connects


def _mapping(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else {}


def _items(value: object) -> tuple[object, ...]:
    if isinstance(value, list):
        return tuple(cast(list[object], value))
    if isinstance(value, tuple):
        return cast(tuple[object, ...], value)
    return ()


def _names(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return tuple(name.strip() for name in value.split(",") if name.strip())
    return tuple(str(item) for item in _items(value) if str(item))


def _decoupling_host(
    cap: Component,
    host_ref: str,
    entries: Mapping[str, ImportedSymbol],
    components_by_id: Mapping[str, Component],
    circuit: Circuit,
) -> str | None:
    """Pick the host unit whose rail pins match the capacitor's rails."""
    if host_ref in entries:
        return host_ref
    candidates = [entry.component_id for entry in entries.values() if entry.reference == host_ref]
    if not candidates:
        return None
    cap_nets = set(cap.pins.values())

    def score(component_id: str) -> int:
        return sum(
            1
            for net in components_by_id[component_id].pins.values()
            if net in cap_nets and net in circuit.rails
        )

    return max(candidates, key=score)


def _layout_hints(layout_config: Mapping[str, object] | None) -> LayoutHints:
    config = _mapping(layout_config)
    diagen = _mapping(config.get("diagen"))
    sheets = _mapping(config.get("sheets"))
    region_of: dict[str, str] = {}
    for region, refs in sheets.items():
        for ref in _items(refs):
            region_of.setdefault(str(ref), str(region))
    regions = _names(diagen.get("regions")) or tuple(str(key) for key in sheets)
    unit_regions: dict[tuple[str, int], str] = {}
    for ref, unit_map in _mapping(diagen.get("unit_regions")).items():
        for unit, region in _mapping(unit_map).items():
            try:
                unit_regions[(str(ref), int(unit))] = str(region)
            except (TypeError, ValueError) as exc:
                raise DiagenAdapterError(f"unit_regions: bad unit {unit!r} for {ref!r}") from exc
    rails = {str(key): str(value) for key, value in _mapping(diagen.get("rails")).items()}
    decoupling = {str(key): str(value) for key, value in _mapping(diagen.get("decoupling")).items()}
    no_connects: set[tuple[str, str]] = set()
    for item in _items(diagen.get("nc")):
        pair = _items(item)
        if len(pair) == 2:
            no_connects.add((str(pair[0]), str(pair[1])))
    ranks: dict[str, int] = {}
    for ref, value in _mapping(diagen.get("rank")).items():
        try:
            ranks[str(ref)] = int(str(value))
        except (TypeError, ValueError) as exc:
            raise DiagenAdapterError(f"rank: bad value {value!r} for {ref!r}") from exc
    bus_nets = _names(diagen.get("bus_nets"))
    return LayoutHints(
        regions,
        region_of,
        unit_regions,
        rails,
        decoupling,
        frozenset(no_connects),
        ranks,
        bus_nets,
    )


def _apply_diagen_options(
    circuit: Circuit,
    hints: LayoutHints,
    layout_config: Mapping[str, object] | None,
) -> None:
    """Copy the drawing options from the layout config onto the diagen circuit."""
    circuit.ground_glyphs.update(ground_glyphs())
    if hints.regions:
        circuit.options["regions"] = ",".join(hints.regions)
    diagen = _mapping(_mapping(layout_config).get("diagen"))
    region_layout = diagen.get("region_layout")
    if isinstance(region_layout, str) and region_layout.strip():
        circuit.options["region_layout"] = region_layout.strip()
    for key in ("region_gap", "region_row_gap", "node_gap", "column_gap"):
        value = diagen.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            circuit.options[key] = str(value)
    align_rows = diagen.get("align_rows")
    if isinstance(align_rows, bool):
        circuit.options["align_rows"] = "true" if align_rows else "false"
    pullup_taps = diagen.get("pullup_taps")
    if isinstance(pullup_taps, bool):
        circuit.options["pullup_taps"] = "true" if pullup_taps else "false"
    hflip = _names(diagen.get("hflip"))
    if hflip:
        circuit.options["hflip"] = ",".join(hflip)
    if hints.bus_nets:
        circuit.options["bus_nets"] = ",".join(hints.bus_nets)
    for key, value in diagen_text_metrics().items():
        circuit.options[key] = f"{value:.6f}"


def build_diagen_circuit(
    netlist: Netlist,
    schematic_text: str,
    layout_config: Mapping[str, object] | None = None,
) -> tuple[Circuit, SymbolTable]:
    """Translate the canonical netlist and embedded symbols into a diagen circuit."""
    hints = _layout_hints(layout_config)
    root = parse(schematic_text)
    lib_symbols = first_child(root, "lib_symbols")
    if lib_symbols is None:
        raise DiagenAdapterError("schematic has no lib_symbols block")
    libraries: dict[str, Node] = {}
    for symbol in child_lists(lib_symbols, "symbol"):
        name = scalar(symbol, 1)
        if name:
            libraries[name] = symbol
    placed = _placed_symbols(root)
    nets, nc_pins = _net_index(netlist)
    nc_pins |= hints.no_connects
    circuit = Circuit(title=schematic_title(schematic_text))
    circuit.rails.update(_power_rails(root, netlist))
    circuit.rails.update(hints.rails)
    _apply_diagen_options(circuit, hints, layout_config)
    entries: dict[str, ImportedSymbol] = {}
    all_no_connects: set[tuple[str, str]] = set()
    for reference, instances in placed.items():
        if reference not in netlist.components:
            raise DiagenAdapterError(
                f"{reference} is placed in the schematic but not in the netlist"
            )
        multi = len(instances) > 1
        for unit, node in sorted(instances, key=lambda item: item[0]):
            lib_id = child_value(node, "lib_id")
            if lib_id is None or lib_id not in libraries:
                raise DiagenAdapterError(f"{reference}: no embedded symbol for {lib_id}")
            raw = _raw_symbol(libraries[lib_id], unit)
            logical = _logical_type(lib_id, raw.pins)
            canonical = _canonical_map(logical, raw.pins, lib_id)
            component_id = f"{reference}.{unit}" if multi else reference
            power_only = bool(raw.pins) and all(
                pin.electrical in ("power_in", "power_out") for pin in raw.pins
            )
            component, imported, nc = _circuit_component(
                reference,
                unit,
                node,
                lib_id,
                raw,
                logical,
                canonical,
                nets,
                nc_pins,
                component_id,
                label=not (multi and power_only),
            )
            circuit.components.append(component)
            circuit.no_connects.update(
                (component_id, name) for name in canonical if name not in component.pins
            )
            all_no_connects.update(nc)
            entries[component_id] = ImportedSymbol(
                component_id=component_id,
                reference=reference,
                unit=unit,
                lib_id=lib_id,
                logical_type=logical,
                value=component.attrs["value"],
                footprint=component.attrs["footprint"],
                datasheet=component.attrs["datasheet"],
                symbol=cast(_KiCadSpec, component.spec).symbol,
                pins=imported,
            )
    _apply_layout_hints(circuit, entries, hints)
    circuit.no_connects.update(
        (entry.component_id, name)
        for entry in entries.values()
        for name in entry.symbol.pins
        if name not in entry.pins
    )
    table = SymbolTable(
        symbols=entries,
        no_connects=frozenset(all_no_connects),
        rails={net: kind for net, kind in circuit.rails.items() if kind is not None},
    )
    _verify_mapping(netlist, circuit, table)
    return circuit, table


def _apply_layout_hints(
    circuit: Circuit, entries: Mapping[str, ImportedSymbol], hints: LayoutHints
) -> None:
    components_by_id = {component.id: component for component in circuit.components}
    for component in circuit.components:
        entry = entries[component.id]
        region = hints.region_of.get(entry.reference)
        unit_region = hints.unit_regions.get((entry.reference, entry.unit))
        if unit_region is not None:
            region = unit_region
        if region is not None:
            component.attrs["region"] = region
        rank = hints.ranks.get(entry.reference)
        if rank is not None:
            component.attrs["rank"] = str(rank)
        host = hints.decoupling.get(entry.reference)
        if host is None:
            continue
        host_id = _decoupling_host(component, host, entries, components_by_id, circuit)
        if host_id is None:
            raise DiagenAdapterError(
                f"{entry.reference}: decoupling host '{host}' is not in the netlist"
            )
        component.attrs["decouple"] = host_id


def _verify_mapping(netlist: Netlist, circuit: Circuit, table: SymbolTable) -> None:
    expected = {(ref, pin) for ref, pins in netlist.components.items() for pin in pins}
    actual = {
        (entry.reference, pin.number)
        for entry in table.symbols.values()
        for pin in entry.pins.values()
    }
    missing = expected - actual
    extra = actual - expected
    if missing or extra:
        raise DiagenAdapterError(
            "mapped pin set differs from the netlist "
            f"(missing {sorted(missing)}, unexpected {sorted(extra)})"
        )
    for name, nodes in netlist.nets.items():
        if name.lower().startswith(_UNCONNECTED):
            continue
        mapped = _mapped_net(circuit, table, name)
        if mapped != set(nodes):
            raise DiagenAdapterError(
                f"net '{name}' connectivity differs from the netlist "
                f"(mapped {sorted(mapped)}, expected {sorted(nodes)})"
            )


def _mapped_net(circuit: Circuit, table: SymbolTable, net: str) -> set[tuple[str, str]]:
    result: set[tuple[str, str]] = set()
    for component in circuit.components:
        entry = table.symbols[component.id]
        for canonical, connected in component.pins.items():
            if connected == net:
                result.add((entry.reference, entry.pins[canonical].number))
    return result


def to_diagen_text(circuit: Circuit) -> str:
    """Render a text netlist diagen can re-parse for a layout sanity run.

    The text uses diagen's logical component types; exact geometry stays in the
    ``SymbolTable`` and is not reconstructed from this text.
    """
    lines = ["title " + (circuit.title or "schematic")]
    for key, value in sorted(circuit.options.items()):
        lines.append(f"option {key}={value}")
    for net, kind in sorted(circuit.rails.items()):
        lines.append(f"{'ground' if kind == 'gnd' else 'rail'} {net}={kind}")
    for component in circuit.components:
        pins = [f"{canonical}={net}" for canonical, net in component.pins.items()]
        for key in ("value", "region", "decouple", "near", "rank", "label"):
            value = component.attrs.get(key, "")
            if value:
                # diagen's text format is whitespace-delimited; keep attribute
                # values (e.g. catalog "100 nF") as a single token.
                pins.append(f"{key}={''.join(str(value).split())}")
        emitted_type = component.type if component.type in _TEXT_TYPES else "block"
        lines.append(" ".join([component.id, emitted_type, *pins]))
    return "\n".join(lines) + "\n"
