"""DG6: readable SVG rendered from the resolved diagen drawing.

The SVG must come from the same ``Drawing`` as the KiCad export, carry the
semantic layer the netlist can be checked against, and satisfy the shared
readable-SVG contract plus the A3 typography.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import pytest
import yaml
from diagen import build_with_layout
from diagen.geom import Drawing

from harness.gates.netlist import Netlist, parse_netlist
from harness.render.schematic import (
    SchematicRenderError,
    SemanticPin,
    SemanticPort,
    _overlaps,
    _text_box_mm,
    build_sidecar,
    render_diagen_svg,
)
from harness.render.values import format_value
from harness.stages.diagen_adapter import SymbolTable, build_diagen_circuit
from tests.support.schematic_quality import VisualAudit, audit_svg

REPO = Path(__file__).parents[2]
DESIGN = REPO / "boards" / "ph_orp_ise" / "design"
PROJECT = "ph_orp_ise"


@lru_cache(maxsize=1)
def _artifacts() -> tuple[object, SymbolTable, Drawing, object, Netlist, dict[str, object], str]:
    source = (DESIGN / "schematic.kicad_sch").read_text(encoding="utf-8")
    netlist = parse_netlist((DESIGN / "netlist.net").read_text(encoding="utf-8"))
    config = yaml.safe_load((DESIGN / "schematic_layout.yaml").read_text(encoding="utf-8"))
    circuit, table = build_diagen_circuit(netlist, source, config)
    drawing, report, layout = build_with_layout(circuit)
    assert report.ok, report.text()
    components: dict[str, dict[str, str]] = {}
    component_pins: dict[str, list[str]] = {}
    for component in circuit.components:
        entry = table.symbols[component.id]
        components[entry.reference] = {
            "value": entry.value,
            "footprint": entry.footprint,
            "lib_id": entry.lib_id,
        }
        component_pins[entry.reference] = sorted(pin.number for pin in entry.pins.values())
    nets = {
        name: nodes
        for name, nodes in netlist.nets.items()
        if not name.lower().startswith("unconnected-")
    }
    sidecar = build_sidecar(components, component_pins, nets, PROJECT)
    return circuit, table, drawing, layout, netlist, sidecar, source


def _semantics() -> tuple[
    list[SemanticPin], list[tuple[str, tuple[float, float, float, float]]], list[SemanticPort]
]:
    circuit, table, _, layout, _, _, _ = _artifacts()  # type: ignore[misc]
    pins: list[SemanticPin] = []
    bodies: list[tuple[str, tuple[float, float, float, float]]] = []
    ports: dict[str, tuple[float, float]] = {}
    for component in circuit.components:  # type: ignore[attr-defined]
        entry = table.symbols[component.id]
        placed = layout.insts[component.id].moved(  # type: ignore[attr-defined]
            layout.node_of[component.id].x,
            layout.node_of[component.id].y,  # type: ignore[attr-defined]
        )
        body = entry.symbol.body
        corners = [
            placed.pt((body[0], body[1])),
            placed.pt((body[0], body[3])),
            placed.pt((body[2], body[1])),
            placed.pt((body[2], body[3])),
        ]
        bodies.append(
            (
                entry.reference,
                (
                    min(point[0] for point in corners),
                    min(point[1] for point in corners),
                    max(point[0] for point in corners),
                    max(point[1] for point in corners),
                ),
            )
        )
        for canonical, imported in entry.pins.items():
            pin = entry.symbol.pins[canonical]
            point = placed.pt((pin.x, pin.y))
            pins.append(
                SemanticPin(
                    entry.reference, imported.number, imported.number, entry.logical_type, point
                )
            )
            net = component.pins.get(canonical)
            if net is not None and circuit.rail_kind(net) is not None:  # type: ignore[attr-defined]
                ports.setdefault(net, point)
    return pins, bodies, [SemanticPort(net, "rail", point) for net, point in ports.items()]


def _value_map() -> dict[str, str]:
    _, table, _, _, _, _, _ = _artifacts()  # type: ignore[misc]
    result: dict[str, str] = {}
    for entry in table.symbols.values():
        if entry.logical_type == "resistor":
            result[entry.reference] = format_value(entry.value, "resistance")
        elif entry.logical_type == "capacitor":
            result[entry.reference] = format_value(entry.value, "capacitance")
    return result


def _render(drawing: Drawing | None = None) -> str:
    _, _, resolved, _, _, sidecar, _ = _artifacts()  # type: ignore[misc]
    pins, bodies, ports = _semantics()
    return render_diagen_svg(
        resolved if drawing is None else drawing,
        sidecar,
        PROJECT,
        pins=pins,
        bodies=bodies,
        ports=ports,
        value_map=_value_map(),
    )


def _text_boxes(svg: str) -> list[tuple[str, tuple[float, float, float, float]]]:
    boxes: list[tuple[str, tuple[float, float, float, float]]] = []
    attr = re.compile(r'([\w:-]+)="([^"]*)"')
    number = re.compile(r"-?\d+(?:\.\d*)?")
    for match in re.finditer(r"<text\b([^>]*)>(.*?)</text>", svg, re.DOTALL):
        attrs = dict(attr.findall(match.group(1)))
        content = re.sub(r"<[^>]+>", "", match.group(2)).strip()
        x = float((number.search(attrs.get("x", "0")) or number.match("0")).group(0))
        y = float((number.search(attrs.get("y", "0")) or number.match("0")).group(0))
        size = float((number.search(attrs.get("font-size", "1.2")) or number.match("1.2")).group(0))
        anchor = attrs.get("text-anchor", "start")
        boxes.append((content, _text_box_mm(x, y, size, anchor, content)))
    return boxes


def _audit(svg: str) -> VisualAudit:
    return audit_svg(svg)


def test_canvas_typography_and_semantics() -> None:
    svg = _render()
    assert 'viewBox="0 0 420 297"' in svg
    assert 'width="420mm"' in svg
    assert 'height="297mm"' in svg
    assert 'font-family="sans-serif"' in svg
    assert 'class="frame"' in svg
    assert 'class="title"' in svg
    pins, bodies, ports = _semantics()
    audit = _audit(svg)
    assert audit.semantic_pins == len(pins)
    assert audit.semantic_bodies == len(bodies)
    assert audit.semantic_ports == len(ports)
    assert audit.junction_dots > 0


def test_no_duplicates_rotations_or_collisions() -> None:
    svg = _render()
    audit = _audit(svg)
    assert audit.duplicate_text == 0
    assert audit.duplicate_paths == 0
    assert audit.zero_length_paths == 0
    assert audit.rotated_text == 0
    assert min(audit.font_sizes) >= 1.0
    boxes = _text_boxes(svg)
    overlaps = [
        (left[0], right[0])
        for index, left in enumerate(boxes)
        for right in boxes[index + 1 :]
        if _overlaps(left[1], right[1])
    ]
    assert overlaps == []


def test_pin_numbers_follow_visual_rules() -> None:
    _, table, _, _, _, _, _ = _artifacts()  # type: ignore[misc]
    rules = yaml.safe_load(
        (REPO / "lib" / "components" / "visual_rules.yaml").read_text(encoding="utf-8")
    )["pin_numbers"]
    expected = sum(
        1
        for entry in table.symbols.values()
        for _ in entry.pins
        if rules.get(entry.logical_type, "hidden") == "visible"
    )
    rendered = _render().count('class="pin-number"')
    assert rendered == expected


def test_semantic_round_trip_matches_the_netlist() -> None:
    _, _, _, _, netlist, sidecar, _ = _artifacts()  # type: ignore[misc]
    pins, _, _ = _semantics()
    semantic = {(pin.ref, pin.pin) for pin in pins}
    canonical = {(ref, pin) for nodes in netlist.nets.values() for ref, pin in nodes}
    assert semantic == canonical
    refs = {record["ref"] for record in sidecar["components"]}  # type: ignore[index]
    assert {pin.ref for pin in pins} == refs


def test_two_runs_are_byte_identical() -> None:
    assert _render() == _render()


def test_oversize_drawing_fails_the_a3_frame() -> None:
    _, _, drawing, _, _, sidecar, _ = _artifacts()  # type: ignore[misc]
    far = Drawing(
        prims=[],
        bbox=(0.0, 0.0, 1000.0, 10.0),
        title=drawing.title,
        wires={},
        junctions=[],
    )
    with pytest.raises(SchematicRenderError, match="does not fit"):
        render_diagen_svg(far, sidecar, PROJECT)
