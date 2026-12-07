"""DG5: export a resolved diagen ``Drawing`` as a KiCad schematic.

The exporter consumes the same drawing and layout the renderer will use. It
copies the board's embedded KiCad ``lib_symbols`` snapshots verbatim, places
one instance per imported symbol, emits the routed wires and junctions, adds
power symbols for rail nets, no-connect marks for unused pins and one local
label per signal net so the exported netlist keeps the canonical names.
"""

from __future__ import annotations

import itertools
import uuid
from dataclasses import dataclass
from typing import Protocol

from diagen.geom import Drawing
from diagen.layout import Layout, Node
from diagen.netlist import Circuit
from diagen.symbols import Pin

from harness.gates.connectivity import on_segment, transform_point
from harness.gates.netlist import Netlist
from harness.stages.diagen_adapter import GRID_MM, ImportedSymbol, SymbolTable

_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://pcb-harness.invalid/diagen-kicad")
_ANGLE_ORDER = (0, 90, 180, 270)
_MIRRORS: tuple[str | None, ...] = (None, "x", "y")


class DiagenExportError(Exception):
    """The resolved drawing cannot be exported as a valid KiCad schematic."""


@dataclass(frozen=True)
class KiCadExport:
    text: str
    symbols: int
    wires: int
    junctions: int
    no_connects: int


class _PlacedTransform(Protocol):
    def pt(self, p: tuple[float, float]) -> tuple[float, float]: ...


class _PlacedInst(Protocol):
    def moved(self, dx: float, dy: float) -> _PlacedTransform: ...


class _Railable(Protocol):
    def rail_kind(self, net: str) -> str | None: ...


def _rail_kind(circuit: _Railable, net: str) -> str | None:
    return circuit.rail_kind(net)


def _uuid(*parts: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, ":".join(parts)))


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _mm(value: float) -> str:
    text = f"{value * GRID_MM:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _match_paren(source: str, start: int) -> int:
    """Return the index just past the closing paren that balances ``start``."""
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
        elif character == '"':
            quoted = True
        elif character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                return index + 1
    return -1


def _lib_symbols_block(source: str) -> str:
    start = source.find("(lib_symbols")
    if start < 0:
        raise DiagenExportError("source schematic has no lib_symbols block")
    end = _match_paren(source, start)
    if end < 0:
        raise DiagenExportError("source schematic has an unterminated lib_symbols block")
    return source[start:end]


def _lib_symbol_names(block: str) -> set[str]:
    names: set[str] = set()
    for match in block.split('(symbol "')[1:]:
        name = match.split('"', 1)[0]
        if name:
            names.add(name)
    return names


def _pin_point(
    entry: ImportedSymbol, pin: Pin, inst: _PlacedInst, node: Node
) -> tuple[float, float]:
    placed = inst.moved(node.x, node.y)
    return placed.pt((pin.x, pin.y))


def _orientation(
    entry: ImportedSymbol, desired: dict[str, tuple[float, float]]
) -> tuple[float, float, int, str | None]:
    first = next(iter(entry.symbol.pins))
    pin = entry.symbol.pins[first]
    local = (pin.x, -pin.y)
    for mirror in _MIRRORS:
        for angle in _ANGLE_ORDER:
            dx, dy = transform_point(local[0], local[1], angle, mirror)
            px = desired[first][0] - dx
            py = desired[first][1] - dy
            matched = True
            for canonical, candidate in entry.symbol.pins.items():
                ox, oy = transform_point(candidate.x, -candidate.y, angle, mirror)
                expected = desired[canonical]
                if abs(px + ox - expected[0]) > 1e-6 or abs(py + oy - expected[1]) > 1e-6:
                    matched = False
                    break
            if matched:
                return (px, py, angle, mirror)
    raise DiagenExportError(
        f"{entry.reference}: cannot derive a KiCad orientation for {entry.lib_id}"
    )


def _segments(drawing: Drawing) -> dict[str, list[tuple[tuple[int, int], tuple[int, int]]]]:
    """Split merged runs where another wire of the same net meets their interior.

    The router joins branches to an existing run in its middle; KiCad needs a
    shared endpoint (and a junction) there, so split each run at every other
    run's endpoint that lands inside it.
    """
    result: dict[str, list[tuple[tuple[int, int], tuple[int, int]]]] = {}
    for net in sorted(drawing.wires):
        raw = [tuple((round(p[0]), round(p[1])) for p in seg) for seg in drawing.wires[net]]
        points = {point for seg in raw for point in seg}
        split: list[tuple[tuple[int, int], tuple[int, int]]] = []
        for seg in raw:
            if len(seg) != 2:
                raise DiagenExportError(f"net '{net}': wire is not a straight segment")
            start, end = seg
            if start[1] == end[1]:
                inner = sorted(
                    point
                    for point in points
                    if point[1] == start[1]
                    and min(start[0], end[0]) < point[0] < max(start[0], end[0])
                )
            elif start[0] == end[0]:
                inner = sorted(
                    point
                    for point in points
                    if point[0] == start[0]
                    and min(start[1], end[1]) < point[1] < max(start[1], end[1])
                )
            else:
                inner = []
            chain = [start, *inner, end]
            for left, right in itertools.pairwise(chain):
                split.append((left, right))
        result[net] = split
    return result


def _wire_texts(drawing: Drawing) -> list[str]:
    lines: list[str] = []
    for net, segments in _segments(drawing).items():
        for index, (start, end) in enumerate(segments):
            (x0, y0), (x1, y1) = start, end
            identity = f"wire:{net}:{index}:{x0},{y0}:{x1},{y1}"
            lines.append(
                "\n".join(
                    [
                        "  (wire",
                        "    (pts",
                        f"      (xy {_mm(x0)} {_mm(y0)})",
                        f"      (xy {_mm(x1)} {_mm(y1)}))",
                        "    (stroke",
                        "      (width 0)",
                        "      (type default))",
                        f"    (uuid {_uuid(identity)}))",
                    ]
                )
            )
    return lines


def _junctions(drawing: Drawing) -> list[tuple[int, int]]:
    """Every point where two wire runs of one net meet on an interior point.

    The router records degree >= 3 at unit-edge endpoints; a branch that joins
    an existing wire in its interior is not counted there. KiCad needs a
    junction at both, so recompute them from the merged segments.
    """
    junctions: set[tuple[int, int]] = set()
    for segments in _segments(drawing).values():
        degree: dict[tuple[int, int], int] = {}
        for start, end in segments:
            degree[start] = degree.get(start, 0) + 1
            degree[end] = degree.get(end, 0) + 1
        for point, count in degree.items():
            if count >= 3:
                junctions.add(point)
    return sorted(junctions)


def _junction_texts(drawing: Drawing) -> list[str]:
    lines: list[str] = []
    for index, (x, y) in enumerate(_junctions(drawing)):
        identity = f"junction:{index}:{x},{y}"
        lines.append(
            "\n".join(
                [
                    "  (junction",
                    f"    (at {_mm(x)} {_mm(y)})",
                    "    (diameter 0)",
                    "    (color 0 0 0 0)",
                    f"    (uuid {_uuid(identity)}))",
                ]
            )
        )
    return lines


def _symbol_text(
    entry: ImportedSymbol,
    inst: _PlacedInst,
    node: Node,
    project: str,
    path: str,
) -> str:
    desired = {
        canonical: _pin_point(entry, pin, inst, node)
        for canonical, pin in entry.symbol.pins.items()
    }
    px, py, angle, mirror = _orientation(entry, desired)
    identity = f"symbol:{entry.component_id}"
    values = {
        "Reference": entry.reference,
        "Value": entry.value,
        "Footprint": entry.footprint,
        "Datasheet": entry.datasheet,
    }
    lines = [
        "  (symbol",
        f"    (lib_id {_quote(entry.lib_id)})",
        f"    (at {_mm(px)} {_mm(py)} {angle})",
    ]
    if mirror is not None:
        lines.append(f"    (mirror {mirror})")
    lines += [
        f"    (unit {entry.unit})",
        "    (exclude_from_sim no)",
        "    (in_bom yes)",
        "    (on_board yes)",
        "    (dnp no)",
        f"    (uuid {_uuid(identity)})",
    ]
    for name in ("Reference", "Value", "Footprint", "Datasheet"):
        hidden = name in ("Footprint", "Datasheet")
        lines += [
            f"    (property {_quote(name)} {_quote(values[name])}",
            f"      (at {_mm(px)} {_mm(py)} 0)",
            "      (effects",
            *(["        (hide yes)"] if hidden else []),
            "        (font",
            "          (size 1.27 1.27))))",
        ]
    numbers = sorted({pin.number for pin in entry.pins.values()})
    for number in numbers:
        lines.append(f"    (pin {_quote(number)}")
        lines.append(f"      (uuid {_uuid(identity, f'pin:{number}')}))")
    lines += [
        "    (instances",
        f"      (project {_quote(project)}",
        f"        (path {_quote(path)}",
        f"          (reference {_quote(entry.reference)})",
        f"          (unit {entry.unit})))))",
    ]
    return "\n".join(lines)


def _power_text(
    net: str,
    lib_id: str,
    point: tuple[float, float],
    reference: str,
    project: str,
    path: str,
    kind: str,
) -> str:
    x, y = point
    identity = f"{kind}:{reference}:{net}"
    return "\n".join(
        [
            "  (symbol",
            f"    (lib_id {_quote(lib_id)})",
            f"    (at {_mm(x)} {_mm(y)} 0)",
            "    (unit 1)",
            "    (exclude_from_sim yes)",
            "    (in_bom no)",
            "    (on_board yes)",
            "    (dnp no)",
            f"    (uuid {_uuid(identity)})",
            f'    (property "Reference" {_quote(reference)}',
            f"      (at {_mm(x)} {_mm(y)} 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            f'    (property "Value" {_quote(net)}',
            f"      (at {_mm(x)} {_mm(y)} 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            '    (property "Footprint" ""',
            f"      (at {_mm(x)} {_mm(y)} 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            '    (property "Datasheet" ""',
            f"      (at {_mm(x)} {_mm(y)} 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            '    (pin "1"',
            f"      (uuid {_uuid(identity, 'pin:1')}))",
            "    (instances",
            f"      (project {_quote(project)}",
            f"        (path {_quote(path)}",
            f"          (reference {_quote(reference)})",
            "          (unit 1)))))",
        ]
    )


def _power_symbol_def(lib_id: str) -> str:
    """A minimal standard power symbol for a board snapshot that lacks one.

    The placed instances already reference KiCad's ``power:<net>`` convention;
    this only supplies geometry when the committed ``lib_symbols`` predates
    that symbol. Pin type carries the ERC semantics (power_in, or power_out for
    ``PWR_FLAG``).
    """
    net = lib_id.split(":", 1)[-1]
    flag = net == "PWR_FLAG"
    reference = "#FLG" if flag else "#PWR"
    pin_type = "power_out" if flag else "power_in"
    value_y = -3.81
    return "\n".join(
        [
            f'  (symbol "{lib_id}"',
            "    (power)",
            "    (pin_numbers hide)",
            "    (pin_names (offset 0))",
            "    (exclude_from_sim no)",
            "    (in_bom no)",
            "    (on_board yes)",
            f'    (property "Reference" "{reference}"',
            "      (at 0 -6.35 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            f'    (property "Value" "{net}"',
            f"      (at 0 {value_y:g} 0)",
            "      (effects (font (size 1.27 1.27))))",
            '    (property "Footprint" ""',
            "      (at 0 0 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            '    (property "Datasheet" ""',
            "      (at 0 0 0)",
            "      (effects (font (size 1.27 1.27)) (hide yes)))",
            f'    (symbol "{net}_0_1"',
            "      (polyline",
            "        (pts (xy 0 0) (xy 0 -1.27))",
            "        (stroke (width 0) (type default))",
            "        (fill (type none)))",
            "      (polyline",
            "        (pts (xy -1.27 -1.27) (xy 1.27 -1.27))",
            "        (stroke (width 0) (type default))",
            "        (fill (type none))))",
            f'    (symbol "{net}_1_1"',
            f"      (pin {pin_type} line",
            "        (at 0 0 0)",
            "        (length 0)",
            f'        (name "{net}" (effects (font (size 1.27 1.27))))',
            '        (number "1" (effects (font (size 1.27 1.27)))))))',
        ]
    )


def _augment_lib_symbols(
    lib_symbols: str, names: set[str], rail_nets: set[str]
) -> tuple[str, set[str]]:
    additions: list[str] = []
    wanted = {"power:PWR_FLAG", *(f"power:{net}" for net in sorted(rail_nets))}
    for lib_id in sorted(wanted):
        if lib_id not in names:
            additions.append(_power_symbol_def(lib_id))
            names.add(lib_id)
    if not additions:
        return lib_symbols, names
    body = lib_symbols[:-1].rstrip()
    return body + "\n" + "\n".join(additions) + ")", names


def _label_texts(circuit: Circuit, layout: Layout, table: SymbolTable) -> list[str]:
    lines: list[str] = []
    seen: set[str] = set()
    for component in circuit.components:
        entry = table.symbols[component.id]
        for canonical, net in component.pins.items():
            if net in seen or _rail_kind(circuit, net) is not None:
                continue
            seen.add(net)
            pin = entry.symbol.pins[canonical]
            x, y = _pin_point(entry, pin, layout.insts[component.id], layout.node_of[component.id])
            lines.append(
                "\n".join(
                    [
                        f"  (label {_quote(net)} (at {_mm(x)} {_mm(y)} 0)",
                        "    (effects (font (size 1.27 1.27))))",
                    ]
                )
            )
    return lines


def _no_connect_texts(circuit: Circuit, layout: Layout, table: SymbolTable) -> list[str]:
    lines: list[str] = []
    for component_id, canonical in sorted(circuit.no_connects):
        entry = table.symbols.get(component_id)
        if entry is None or canonical not in entry.symbol.pins:
            continue
        pin = entry.symbol.pins[canonical]
        x, y = _pin_point(entry, pin, layout.insts[component_id], layout.node_of[component_id])
        lines.append(
            "\n".join(
                [
                    "  (no_connect",
                    f"    (at {_mm(x)} {_mm(y)})",
                    f"    (uuid {_uuid('no_connect', component_id, canonical)}))",
                ]
            )
        )
    return lines


def _check_wiring(circuit: Circuit, drawing: Drawing, layout: Layout, table: SymbolTable) -> None:
    for component in circuit.components:
        entry = table.symbols[component.id]
        for canonical, net in component.pins.items():
            if _rail_kind(circuit, net) is not None:
                continue
            pin = entry.symbol.pins[canonical]
            point = _pin_point(entry, pin, layout.insts[component.id], layout.node_of[component.id])
            grid = point
            wires = drawing.wires.get(net, [])
            if not any(
                on_segment(
                    grid,
                    (segment[0][0], segment[0][1]),
                    (segment[1][0], segment[1][1]),
                )
                for segment in wires
                if len(segment) == 2
            ):
                raise DiagenExportError(
                    f"{component.id}.{canonical} ({net}) is not on a routed wire"
                )


def export_kicad(
    circuit: Circuit,
    table: SymbolTable,
    drawing: Drawing,
    layout: Layout,
    netlist: Netlist,
    project: str,
    source_schematic: str,
    title: str,
) -> KiCadExport:
    """Export the resolved drawing; fail closed if a signal pin is unwired."""
    _check_wiring(circuit, drawing, layout, table)
    root_uuid = _uuid(project, "root")
    path = f"/{root_uuid}"
    lib_symbols = _lib_symbols_block(source_schematic)
    names = _lib_symbol_names(lib_symbols)
    rail_nets = {
        net
        for component in circuit.components
        for net in component.pins.values()
        if _rail_kind(circuit, net) is not None
    }
    lib_symbols, names = _augment_lib_symbols(lib_symbols, names, rail_nets)
    flag = next((name for name in sorted(names) if name.endswith("PWR_FLAG")), None)
    if flag is None:
        raise DiagenExportError("PWR_FLAG symbol is unavailable")

    symbols: list[str] = []
    for component in circuit.components:
        entry = table.symbols[component.id]
        symbols.append(
            _symbol_text(
                entry,
                layout.insts[component.id],
                layout.node_of[component.id],
                project,
                path,
            )
        )

    rail_first: dict[str, tuple[float, float]] = {}
    power: list[str] = []
    power_index = 0
    for component in circuit.components:
        entry = table.symbols[component.id]
        for canonical, net in component.pins.items():
            if _rail_kind(circuit, net) is None:
                continue
            lib_id = f"power:{net}"
            if lib_id not in names:
                raise DiagenExportError(f"source schematic has no {lib_id} power symbol")
            pin = entry.symbol.pins[canonical]
            point = _pin_point(entry, pin, layout.insts[component.id], layout.node_of[component.id])
            rail_first.setdefault(net, point)
            power_index += 1
            power.append(
                _power_text(
                    net,
                    lib_id,
                    point,
                    f"#PWR{power_index:03d}",
                    project,
                    path,
                    "power",
                )
            )
    for index, net in enumerate(sorted(rail_first), 1):
        power.append(
            _power_text(
                "PWR_FLAG",
                flag,
                rail_first[net],
                f"#FLG{index}",
                project,
                path,
                "flag",
            )
        )

    no_connects = _no_connect_texts(circuit, layout, table)
    wires = _wire_texts(drawing)
    junctions = _junction_texts(drawing)
    labels = _label_texts(circuit, layout, table)

    body = [
        "(kicad_sch",
        "  (version 20250114)",
        '  (generator "diagen")',
        '  (generator_version "0.1.0")',
        f"  (uuid {root_uuid})",
        '  (paper "A3")',
        "  (title_block",
        f"    (title {_quote(title)})",
        '    (company "")',
        '    (comment 1 "Generated from a diagen drawing")',
        '    (comment 2 "")',
        '    (comment 3 "")',
        '    (comment 4 ""))',
        "  " + lib_symbols.replace("\n", "\n  "),
    ]
    body += junctions
    body += no_connects
    body += wires
    body += labels
    body += power
    body += symbols
    body.append(")")
    return KiCadExport(
        text="\n".join(body) + "\n",
        symbols=len(symbols) + len(power),
        wires=len(wires),
        junctions=len(junctions),
        no_connects=len(no_connects),
    )


__all__ = ["DiagenExportError", "KiCadExport", "export_kicad"]
