"""DG6: readable SVG rendered from the resolved diagen drawing.

The SVG must come from the same ``Drawing`` as the KiCad export, carry the
semantic layer the netlist can be checked against, and satisfy the shared
readable-SVG contract plus the A3 typography.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import unescape

import pytest
import yaml
from diagen import geom as dgeom
from diagen.geom import Drawing

from harness.gates.netlist import Netlist, parse_netlist
from harness.render.diagen_svg import (
    SemanticPin,
    SemanticPort,
    render_diagen_svg,
)
from harness.render.schematic import (
    SchematicRenderError,
    _overlaps,
    _text_box_mm,
    build_sidecar,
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


_ATTR_PATTERN = re.compile(r'([\w:-]+)="([^"]*)"')
_TOL_MM = 0.01


def _diagen_sidecar(*components: tuple[str, str]) -> dict[str, object]:
    return {
        "schema_version": 1,
        "title": "demo",
        "components": [
            {
                "ref": ref,
                "value": value,
                "footprint": "",
                "lib_id": "local:PART",
                "pins": [],
            }
            for ref, value in components
        ],
        "nets": [],
    }


def _diagen_drawing(prims: list[object]) -> dgeom.Drawing:
    return dgeom.Drawing(
        prims=prims,
        bbox=(0.0, 0.0, 20.0, 15.0),
        title="demo",
        wires={},
        junctions=[],
    )


def _diagen_text_boxes(
    svg: str, css_class: str
) -> list[tuple[str, tuple[float, float, float, float]]]:
    boxes: list[tuple[str, tuple[float, float, float, float]]] = []
    for match in re.finditer(r"<text\b([^>]*)>(.*?)</text>", svg, re.DOTALL):
        attrs = dict(_ATTR_PATTERN.findall(match.group(1)))
        if attrs.get("class") != css_class:
            continue
        content = unescape(re.sub(r"<[^>]+>", "", match.group(2))).strip()
        box = _text_box_mm(
            float(attrs["x"]),
            float(attrs["y"]),
            float(attrs["font-size"]),
            attrs.get("text-anchor", "start"),
            content,
            bold=attrs.get("font-weight") == "bold",
        )
        boxes.append((content, box))
    return boxes


def _diagen_body_box(svg: str, ref: str) -> tuple[float, float, float, float]:
    for match in re.finditer(r"<rect\b([^>]*)/>", svg):
        attrs = dict(_ATTR_PATTERN.findall(match.group(1)))
        if attrs.get("class") == "body" and attrs.get("data-ref") == ref:
            x = float(attrs["x"])
            y = float(attrs["y"])
            return (x, y, x + float(attrs["width"]), y + float(attrs["height"]))
    raise AssertionError(f"no body rect for {ref}")


def _diagen_pin_center(svg: str, ref: str, pin: str) -> tuple[float, float]:
    for match in re.finditer(r"<circle\b([^>]*)/>", svg):
        attrs = dict(_ATTR_PATTERN.findall(match.group(1)))
        if (
            attrs.get("class") == "pin"
            and attrs.get("data-ref") == ref
            and attrs.get("data-pin") == pin
        ):
            return float(attrs["cx"]), float(attrs["cy"])
    raise AssertionError(f"no pin circle for {ref}.{pin}")


def _diagen_fixture_svg() -> str:
    drawing = _diagen_drawing(
        [
            dgeom.Text(pos=(3.0, 2.0), s="R1", anchor="c", size=1.0),
            dgeom.Text(pos=(3.0, 4.0), s="10k", anchor="c", size=1.0),
        ]
    )
    return render_diagen_svg(
        drawing,
        _diagen_sidecar(("R1", "10k")),
        "demo",
        pins=[SemanticPin("R1", "1", "1", "resistor", (1.0, 6.0))],
        bodies=[("R1", (2.0, 6.0, 4.0, 8.0))],
        ports=[SemanticPort("N1", "net", (1.0, 6.0))],
    )


def test_render_diagen_svg_applies_value_formatting_before_layout() -> None:
    drawing = _diagen_drawing(
        [
            dgeom.Text(pos=(3.0, 2.0), s="R1", anchor="c", size=1.0),
            dgeom.Text(pos=(8.0, 2.0), s="C1", anchor="c", size=1.0),
            dgeom.Text(pos=(8.0, 4.0), s="100n", anchor="c", size=1.0),
        ]
    )
    svg = render_diagen_svg(
        drawing,
        _diagen_sidecar(("R1", "4k7"), ("C1", "100n")),
        "demo",
        pins=[
            SemanticPin("R1", "1", "1", "resistor", (1.0, 7.0)),
            SemanticPin("C1", "1", "1", "capacitor", (6.0, 7.0)),
        ],
        bodies=[("R1", (0.0, 7.0, 2.0, 9.0)), ("C1", (5.0, 7.0, 7.0, 9.0))],
        ports=[SemanticPort("N1", "net", (1.0, 7.0))],
        value_map={"R1": "4.7k", "C1": "100 nF"},
    )
    assert ">4.7k</text>" in svg
    assert ">100 nF</text>" in svg
    assert ">4k7</text>" not in svg
    assert ">100n</text>" not in svg


def test_render_diagen_svg_clears_opposing_pin_names_inside_the_body() -> None:
    drawing = _diagen_drawing([dgeom.Text(pos=(8.0, 2.0), s="U1", anchor="c", size=1.0)])
    svg = render_diagen_svg(
        drawing,
        _diagen_sidecar(("U1", "")),
        "demo",
        pins=[
            SemanticPin("U1", "1", "1", "ic", (3.0, 5.0), "AIN0", "U1"),
            SemanticPin("U1", "2", "2", "ic", (13.0, 5.0), "AIN1", "U1"),
        ],
        bodies=[("U1", (4.0, 4.0, 12.0, 8.0))],
        ports=[SemanticPort("N1", "net", (3.0, 5.0))],
    )
    body = _diagen_body_box(svg, "U1")
    names = dict(_diagen_text_boxes(svg, "pin-name"))
    assert {"AIN0", "AIN1"} <= set(names)
    for name in ("AIN0", "AIN1"):
        box = names[name]
        assert box[0] >= body[0] and box[1] >= body[1]
        assert box[2] <= body[2] and box[3] <= body[3]
    assert not _overlaps(names["AIN0"], names["AIN1"])


def test_render_diagen_svg_places_pin_numbers_outside_above_the_stub() -> None:
    drawing = _diagen_drawing([dgeom.Text(pos=(7.0, 2.0), s="U1", anchor="c", size=1.0)])
    svg = render_diagen_svg(
        drawing,
        _diagen_sidecar(("U1", "")),
        "demo",
        pins=[SemanticPin("U1", "1", "1", "ic", (1.0, 5.0), "IN", "U1")],
        bodies=[("U1", (5.0, 4.0, 9.0, 8.0))],
        ports=[SemanticPort("N1", "net", (1.0, 5.0))],
    )
    body = _diagen_body_box(svg, "U1")
    pin_x, pin_y = _diagen_pin_center(svg, "U1", "1")
    numbers = dict(_diagen_text_boxes(svg, "pin-number"))
    assert "1" in numbers
    box = numbers["1"]
    assert box[2] <= body[0] + _TOL_MM
    assert box[3] <= pin_y + _TOL_MM
    assert pin_x < box[0]


def test_render_diagen_svg_hides_resistor_pin_numbers_from_visual_rules() -> None:
    drawing = _diagen_drawing(
        [
            dgeom.Text(pos=(3.0, 2.0), s="R1", anchor="c", size=1.0),
            dgeom.Text(pos=(3.0, 8.0), s="10k", anchor="c", size=1.0),
        ]
    )
    svg = render_diagen_svg(
        drawing,
        _diagen_sidecar(("R1", "10k")),
        "demo",
        pins=[SemanticPin("R1", "1", "1", "resistor", (1.0, 5.0))],
        bodies=[("R1", (2.0, 4.0, 4.0, 6.0))],
        ports=[SemanticPort("N1", "net", (1.0, 5.0))],
    )
    assert 'class="pin-number"' not in svg


def test_render_diagen_svg_uses_fixed_a3_canvas_and_rejects_overflow() -> None:
    svg = _diagen_fixture_svg()
    assert 'width="420mm"' in svg
    assert 'height="297mm"' in svg
    assert 'viewBox="0 0 420 297"' in svg
    assert 'class="frame"' in svg
    assert 'class="title"' in svg
    far = dgeom.Drawing(
        prims=[],
        bbox=(0.0, 0.0, 1000.0, 10.0),
        title="demo",
        wires={},
        junctions=[],
    )
    with pytest.raises(SchematicRenderError, match="A3"):
        render_diagen_svg(far, _diagen_sidecar(("R1", "10k")), "demo")


def test_render_diagen_svg_never_rotates_text() -> None:
    svg = _diagen_fixture_svg()
    assert "rotate(" not in svg
    assert 'transform="rotate' not in svg


def test_render_diagen_svg_keeps_bottom_pin_name_outside_the_body() -> None:
    drawing = _diagen_drawing([dgeom.Text(pos=(8.0, 2.0), s="U1", anchor="c", size=1.0)])
    svg = render_diagen_svg(
        drawing,
        _diagen_sidecar(("U1", "")),
        "demo",
        pins=[SemanticPin("U1", "1", "1", "ic", (8.0, 8.0), "LONG_PIN_NAME", "U1")],
        bodies=[("U1", (4.0, 4.0, 12.0, 8.0))],
        ports=[SemanticPort("N1", "net", (8.0, 12.0))],
    )
    body = _diagen_body_box(svg, "U1")
    names = dict(_diagen_text_boxes(svg, "pin-name"))
    assert "LONG_PIN_NAME" in names
    assert names["LONG_PIN_NAME"][1] >= body[3] - _TOL_MM


def test_render_diagen_svg_places_transistor_pin_names_outside_the_glyph() -> None:
    drawing = _diagen_drawing([dgeom.Text(pos=(8.0, 2.0), s="Q1", anchor="c", size=1.0)])
    svg = render_diagen_svg(
        drawing,
        _diagen_sidecar(("Q1", "AO3400A")),
        "demo",
        pins=[
            SemanticPin("Q1", "1", "1", "transistor", (4.0, 6.0), "G", "Q1"),
            SemanticPin("Q1", "2", "2", "transistor", (9.0, 9.0), "S", "Q1"),
            SemanticPin("Q1", "3", "3", "transistor", (9.0, 3.0), "D", "Q1"),
        ],
        bodies=[("Q1", (5.0, 4.0, 10.0, 8.0))],
        ports=[SemanticPort("N1", "net", (4.0, 6.0))],
    )
    body = _diagen_body_box(svg, "Q1")
    names = dict(_diagen_text_boxes(svg, "pin-name"))
    assert {"G", "S", "D"} <= set(names)
    for name in ("G", "S", "D"):
        assert not _overlaps(names[name], body)
        assert names[name][0] < body[0] or names[name][1] < body[1] or names[name][3] > body[3]


def test_render_diagen_svg_places_thyristor_pin_names_outside_the_glyph() -> None:
    drawing = _diagen_drawing([dgeom.Text(pos=(8.0, 2.0), s="Q3", anchor="c", size=1.0)])
    svg = render_diagen_svg(
        drawing,
        _diagen_sidecar(("Q3", "MCR100-3")),
        "demo",
        pins=[
            SemanticPin("Q3", "1", "1", "thyristor", (7.0, 9.0), "K", "Q3"),
            SemanticPin("Q3", "2", "2", "thyristor", (4.0, 8.0), "G", "Q3"),
            SemanticPin("Q3", "3", "3", "thyristor", (7.0, 3.0), "A", "Q3"),
        ],
        bodies=[("Q3", (6.0, 4.0, 8.0, 8.0))],
        ports=[SemanticPort("N1", "net", (4.0, 8.0))],
    )
    body = _diagen_body_box(svg, "Q3")
    names = dict(_diagen_text_boxes(svg, "pin-name"))
    assert {"K", "G", "A"} <= set(names)
    for name in ("K", "G", "A"):
        assert not _overlaps(names[name], body)
    assert 'class="pin-number"' in svg


def test_render_diagen_svg_places_a_connector_net_label_beside_the_connector() -> None:
    drawing = dgeom.Drawing(
        prims=[
            dgeom.Text(pos=(2.0, 7.0), s="U1", anchor="c", size=1.0),
            dgeom.Text(pos=(18.0, 7.0), s="J1", anchor="c", size=1.0),
        ],
        bbox=(0.0, 0.0, 22.0, 15.0),
        title="demo",
        wires={"N1": [[(1.0, 10.0), (18.0, 10.0)]]},
        junctions=[],
    )
    sidecar = _diagen_sidecar(("U1", ""), ("J1", ""))
    sidecar["nets"] = [{"name": "N1", "nodes": [{"ref": "J1", "pin": "1"}]}]
    svg = render_diagen_svg(
        drawing,
        sidecar,
        "demo",
        pins=[
            SemanticPin("U1", "1", "1", "ic", (1.0, 10.0)),
            SemanticPin("J1", "1", "1", "connector", (18.0, 10.0)),
        ],
        bodies=[("U1", (2.0, 9.0, 4.0, 11.0)), ("J1", (18.5, 9.0, 20.5, 11.0))],
        ports=[SemanticPort("N1", "net", (18.0, 10.0))],
    )
    pin_x, _pin_y = _diagen_pin_center(svg, "J1", "1")
    labels = _diagen_text_boxes(svg, "net")
    assert [content for content, _box in labels] == ["N1"]
    _content, box = labels[0]
    assert box[2] <= pin_x
    assert pin_x - box[2] < 2.0


def test_render_diagen_svg_frames_the_notes_block() -> None:
    drawing = _diagen_drawing([dgeom.Text(pos=(3.0, 2.0), s="R1", anchor="c", size=1.0)])
    svg = render_diagen_svg(
        drawing,
        _diagen_sidecar(("R1", "10k")),
        "demo",
        pins=[SemanticPin("R1", "1", "1", "resistor", (1.0, 4.0))],
        bodies=[("R1", (2.0, 4.0, 4.0, 6.0))],
        ports=[SemanticPort("N1", "net", (1.0, 4.0))],
        notes=["Check the board before fabrication."],
    )
    frames: list[tuple[float, float, float, float]] = []
    for match in re.finditer(r"<rect\b([^>]*)/>", svg):
        attrs = dict(_ATTR_PATTERN.findall(match.group(1)))
        if attrs.get("class") != "region":
            continue
        x, y = float(attrs["x"]), float(attrs["y"])
        frames.append((x, y, x + float(attrs["width"]), y + float(attrs["height"])))
    headings = _diagen_text_boxes(svg, "head")
    assert len(frames) == 1
    assert len(headings) == 1 and headings[0][0] == "NOTES"
    heading = headings[0][1]
    frame = frames[0]
    assert frame[0] <= heading[0] and frame[1] <= heading[1]
    assert heading[2] <= frame[2] and heading[3] <= frame[3]
