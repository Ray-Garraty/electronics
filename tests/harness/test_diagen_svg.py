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
    validate_readable_svg,
)
from harness.render.schematic_metrics import measure_drawing
from harness.render.values import format_value
from harness.stages.diagen_adapter import SymbolTable, build_diagen_circuit
from harness.stages.diagen_kicad import resolve_drawing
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
    drawing, report, layout = resolve_drawing(circuit)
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
    ports: list[SemanticPort] = []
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
                component.id,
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
                    entry.reference,
                    imported.number,
                    imported.number,
                    entry.logical_type,
                    point,
                    imported.name,
                    component.id,
                )
            )
            net = component.pins.get(canonical)
            if net is not None:
                ports.append(
                    SemanticPort(net, circuit.rail_kind(net) or "net", point)  # type: ignore[attr-defined]
                )
    return pins, bodies, ports


def _value_map() -> dict[str, str]:
    _, table, _, _, _, _, _ = _artifacts()  # type: ignore[misc]
    result: dict[str, str] = {}
    for entry in table.symbols.values():
        if entry.logical_type == "resistor":
            result[entry.reference] = format_value(entry.value, "resistance")
        elif entry.logical_type == "capacitor":
            result[entry.reference] = format_value(entry.value, "capacitance")
    return result


def _regions() -> list[tuple[str, list[str]]]:
    circuit, _, _, _, _, _, _ = _artifacts()  # type: ignore[misc]
    config = yaml.safe_load((DESIGN / "schematic_layout.yaml").read_text(encoding="utf-8"))
    sheets = config.get("sheets") or {}
    listed = (config.get("diagen") or {}).get("regions") or list(sheets)
    members: dict[str, list[str]] = {str(region): [] for region in listed}
    for component in circuit.components:  # type: ignore[attr-defined]
        region = component.attrs.get("region")
        if isinstance(region, str) and region in members:
            members[region].append(component.id)
    return [(region, members[str(region)]) for region in listed if members[str(region)]]


def _region_titles() -> dict[str, str]:
    config = yaml.safe_load((DESIGN / "schematic_layout.yaml").read_text(encoding="utf-8"))
    return dict((config.get("diagen") or {}).get("region_titles") or {})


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
        regions=_regions(),
        region_titles=_region_titles(),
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


def test_region_frames_tile_the_blocks_without_overlap() -> None:
    svg = _render()
    regions = _regions()
    frames = _svg_elements(svg, "rect", "region")
    assert len(frames) == len(regions)
    boxes = [
        (
            float(frame["x"]),
            float(frame["y"]),
            float(frame["x"]) + float(frame["width"]),
            float(frame["y"]) + float(frame["height"]),
        )
        for frame in frames
    ]
    for frame in frames:
        assert frame.get("stroke") == "#123a6b"
        assert frame.get("stroke-dasharray")
    for x0, y0, x1, y1 in boxes:
        assert 20.0 <= x0 < x1 <= 410.0
        assert 10.0 <= y0 < y1 <= 287.0
    overlaps = [
        (left, right)
        for index, left in enumerate(boxes)
        for right in boxes[index + 1 :]
        if _overlaps(left, right)
    ]
    assert overlaps == []
    headings = set(re.findall(r'class="head"[^>]*>([^<]*)<', svg))
    assert headings == set(_region_titles().values())
    for title in headings:
        assert re.match(r"^[A-Z]\. ", title), title


def test_region_heading_sits_inside_its_frame() -> None:
    svg = _render()
    frames = _svg_elements(svg, "rect", "region")
    matches = re.findall(r'<text class="head" x="([^"]+)" y="([^"]+)"[^>]*>([^<]*)<', svg)
    assert len(matches) == len(frames)
    for frame in frames:
        x0 = float(frame["x"])
        y0 = float(frame["y"])
        x1 = x0 + float(frame["width"])
        y1 = y0 + float(frame["height"])
        inside = [
            match for match in matches if x0 < float(match[0]) < x1 and y0 < float(match[1]) < y1
        ]
        assert len(inside) == 1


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


def test_sheet_theme_and_frame() -> None:
    svg = _render()
    assert 'class="wire"' in svg and 'stroke="#006b2d"' in svg
    assert 'class="dot"' in svg and 'fill="#006b2d"' in svg
    assert 'class="net"' in svg and 'fill="#006b2d"' in svg
    assert 'class="pin-number"' in svg and 'fill="#8a1c1c"' in svg
    assert 'class="head"' in svg and 'fill="#123a6b"' in svg
    assert 'class="frt"' in svg
    assert "Electrical schematic diagram" in svg
    assert "Source: schematic.kicad_sch netlist" in svg


def test_out_of_palette_colour_is_rejected() -> None:
    _, _, _, _, _, sidecar, _ = _artifacts()  # type: ignore[misc]
    svg = _render().replace('stroke="#006b2d"', 'stroke="#ff00ff"', 1)
    with pytest.raises(SchematicRenderError, match="palette"):
        validate_readable_svg(svg, sidecar, PROJECT, require_semantics=True)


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


def test_ic_and_connector_pin_names_render_inside() -> None:
    svg = _render()
    names = set(re.findall(r'class="pin-name"[^>]*>([^<]*)<', svg))
    for expected in (
        "AIN0",
        "AIN1",
        "AIN2",
        "AIN3",
        "VDD",
        "ADDR",
        "ALERT/RDY",
        "+5V",
        "+3V3",
        "DGND",
    ):
        assert expected in names, expected


def test_ground_glyphs_are_distinct_and_named() -> None:
    from diagen.layout import rail_symbol

    agnd = rail_symbol("gnd", "AGND", (0, 0), "D", "agnd")
    dgnd = rail_symbol("gnd", "DGND", (0, 0), "D", "dgnd")
    assert agnd != dgnd
    agnd_lines = agnd[1:]  # the first primitive is the lead
    dgnd_lines = dgnd[1:]
    assert any(line.pts[0][0] != line.pts[1][0] for line in agnd_lines)  # triangle slants
    assert all(line.pts[0][1] == line.pts[1][1] for line in dgnd_lines)  # bars are flat
    svg = _render()
    assert re.search(r'class="power"[^>]*>GND<', svg)


def test_bnc_centre_feeds_r4() -> None:
    _, _, drawing, layout, netlist, _, _ = _artifacts()  # type: ignore[misc]
    # REQ-017 drops the flange-mounted clamp diodes and the input connectors are
    # no longer mirrored, so the centre run is routed rather than a single
    # straight segment; the invariant is that it reaches R4 on its own net.
    assert netlist.nets["VIN_ELEC"] == frozenset({("J2", "1"), ("R4", "1")})  # type: ignore[attr-defined]
    assert drawing.wires["VIN_ELEC"]  # type: ignore[attr-defined]
    assert layout.node_of["J2"].x < layout.node_of["R4"].x  # type: ignore[attr-defined]


def test_i2c_pullups_sit_between_the_adc_and_the_connector() -> None:
    bodies = dict(_semantics()[1])
    for pullup in ("R3", "R7"):
        assert bodies["U3"][2] < bodies[pullup][0], pullup
        assert bodies[pullup][2] < bodies["J1"][0], pullup
    r3, r7 = bodies["R3"], bodies["R7"]
    assert r3[2] <= r7[0] or r7[2] <= r3[0]


def test_ain0_clamp_sits_beside_the_r5_output() -> None:
    bodies = dict(_semantics()[1])
    d2_centre = (bodies["D2"][0] + bodies["D2"][2]) / 2.0
    assert bodies["R5"][2] < d2_centre < bodies["U3"][0]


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


def test_drawing_has_no_content_transform() -> None:
    svg = _render()
    assert "transform=" not in svg
    assert "scale(" not in svg


def test_composition_is_page_scale() -> None:
    _, _, drawing, _, _, _, _ = _artifacts()  # type: ignore[misc]
    metrics = measure_drawing(drawing)  # type: ignore[arg-type]
    assert metrics.layout_units[0] >= 170


def test_wire_pin_and_junction_coordinates_are_on_the_page_grid() -> None:
    svg = _render()
    coordinates: list[float] = []
    for line in _svg_elements(svg, "line", "wire"):
        coordinates += [
            float(line["x1"]),
            float(line["y1"]),
            float(line["x2"]),
            float(line["y2"]),
        ]
    for circle in _svg_elements(svg, "circle", "pin"):
        coordinates += [float(circle["cx"]), float(circle["cy"])]
    for circle in _svg_elements(svg, "circle", "dot"):
        coordinates += [float(circle["cx"]), float(circle["cy"])]
    assert coordinates
    off_grid = [
        value for value in coordinates if abs(value / 1.27 - round(value / 1.27)) * 1.27 > 1e-6
    ]
    assert off_grid == []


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


_ATTR = re.compile(r'([\w:-]+)="([^"]*)"')


def _svg_elements(svg: str, tag: str, css_class: str) -> list[dict[str, str]]:
    elements: list[dict[str, str]] = []
    for match in re.finditer(rf"<{tag}\b([^>]*)>", svg):
        attributes = dict(_ATTR.findall(match.group(1)))
        if css_class in (attributes.get("class") or "").split():
            elements.append(attributes)
    return elements
