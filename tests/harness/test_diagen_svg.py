"""DG6: readable SVG rendered from the resolved diagen drawing.

The SVG must come from the same ``Drawing`` as the KiCad export, carry the
semantic layer the netlist can be checked against, and satisfy the shared
readable-SVG contract plus the A3 typography.
"""

from __future__ import annotations

import itertools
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
from harness.stages.circuit_source import build_circuit
from harness.stages.diagen_adapter import SymbolTable, build_diagen_circuit
from harness.stages.schematic import resolve_drawing
from tests.support.schematic_quality import VisualAudit, audit_svg, audit_svg_geometry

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
_TOL = 0.01
_RAIL_TOL_MM = 3.0


def _svg_elements(svg: str, tag: str, css_class: str) -> list[dict[str, str]]:
    elements: list[dict[str, str]] = []
    for match in re.finditer(rf"<{tag}\b([^>]*)>", svg):
        attributes = dict(_ATTR.findall(match.group(1)))
        if css_class in (attributes.get("class") or "").split():
            elements.append(attributes)
    return elements


def _on_segment(
    point: tuple[float, float],
    start: tuple[float, float],
    end: tuple[float, float],
) -> bool:
    (x, y), (x1, y1), (x2, y2) = point, start, end
    if abs(y1 - y2) <= _TOL:
        return abs(y - y1) <= _TOL and min(x1, x2) - _TOL <= x <= max(x1, x2) + _TOL
    if abs(x1 - x2) <= _TOL:
        return abs(x - x1) <= _TOL and min(y1, y2) - _TOL <= y <= max(y1, y2) + _TOL
    return False


def _key(point: tuple[float, float]) -> tuple[float, float]:
    return (round(point[0], 3), round(point[1], 3))


class _UnionFind:
    def __init__(self) -> None:
        self._parent: dict[tuple[float, float], tuple[float, float]] = {}

    def find(self, point: tuple[float, float]) -> tuple[float, float]:
        key = _key(point)
        self._parent.setdefault(key, key)
        while self._parent[key] != key:
            key = self._parent[key]
        return key

    def union(self, left: tuple[float, float], right: tuple[float, float]) -> None:
        a, b = self.find(left), self.find(right)
        if a != b:
            self._parent[b] = a


def _svg_graph(
    svg: str,
) -> tuple[
    list[tuple[tuple[str, str], tuple[float, float]]],
    dict[tuple[float, float], set[tuple[str, str]]],
    dict[tuple[float, float], set[str]],
    list[tuple[tuple[str, str], tuple[float, float]]],
    list[tuple[str, tuple[float, float]]],
]:
    wires = [
        (
            (float(attributes["x1"]), float(attributes["y1"])),
            (float(attributes["x2"]), float(attributes["y2"])),
            attributes.get("data-net", ""),
        )
        for attributes in _svg_elements(svg, "line", "wire")
    ]
    pins = [
        (
            (attributes.get("data-ref", ""), attributes.get("data-pin", "")),
            (float(attributes["cx"]), float(attributes["cy"])),
        )
        for attributes in _svg_elements(svg, "circle", "pin")
    ]
    dots = [
        (float(attributes["cx"]), float(attributes["cy"]))
        for attributes in _svg_elements(svg, "circle", "dot")
    ]
    ports = [
        (attributes.get("data-net", ""), (float(attributes["cx"]), float(attributes["cy"])))
        for attributes in _svg_elements(svg, "circle", "port")
    ]

    anchors = {_key(point) for start, end, _ in wires for point in (start, end)}
    anchors |= {_key(point) for _, point in pins}
    anchors |= {_key(point) for point in dots}

    union = _UnionFind()
    for start, end, _ in wires:
        on_wire = [point for point in anchors if _on_segment(point, start, end)]
        if abs(start[0] - end[0]) <= _TOL:
            on_wire.sort(key=lambda point: point[1])
        else:
            on_wire.sort()
        for left, right in itertools.pairwise(on_wire):
            union.union(left, right)
        union.union(start, end)

    wired: dict[tuple[float, float], set[tuple[str, str]]] = {}
    wired_nets: dict[tuple[float, float], set[str]] = {}
    unwired: list[tuple[tuple[str, str], tuple[float, float]]] = []
    for pin, point in pins:
        if any(_on_segment(point, start, end) for start, end, _ in wires):
            group = union.find(point)
            wired.setdefault(group, set()).add(pin)
        else:
            unwired.append((pin, point))
    for start, _end, net in wires:
        wired_nets.setdefault(union.find(start), set()).add(net)
    return pins, wired, wired_nets, unwired, ports


def _unwired_problems(
    unwired: list[tuple[tuple[str, str], tuple[float, float]]],
    pin_net: dict[tuple[str, str], str],
    rail_nets: set[str],
    port_set: set[tuple[str, tuple[float, float]]],
) -> list[str]:
    problems: list[str] = []
    for pin, point in sorted(unwired):
        net = pin_net.get(pin)
        if net is None:
            problems.append(f"pin {pin} is not in the netlist")
        elif net.lower().startswith("unconnected-"):
            continue
        elif net in rail_nets:
            if (net, _key(point)) not in port_set:
                problems.append(f"rail pin {pin} ({net}) has no visible connection point")
        else:
            problems.append(f"signal pin {pin} ({net}) is not on any wire")
    return problems


def _svg_connection_problems(
    svg: str,
    netlist: Netlist,
    rail_kind: object,
) -> list[str]:
    """Reconstruct every SVG connection and compare it with the netlist SSOT."""
    _pins, wired, wired_nets, unwired, ports = _svg_graph(svg)
    pin_net = {(ref, str(pin)): name for name, nodes in netlist.nets.items() for ref, pin in nodes}
    port_set = {(net, _key(point)) for net, point in ports}
    expected = {
        name: frozenset((ref, str(pin)) for ref, pin in nodes)
        for name, nodes in netlist.nets.items()
        if not name.lower().startswith("unconnected-")
    }
    rail_nets = {name for name in expected if rail_kind(name) is not None}
    signal_expected = {name: pins for name, pins in expected.items() if name not in rail_nets}

    problems: list[str] = []
    matched: set[str] = set()
    for group, pins_in_group in wired.items():
        nets = wired_nets.get(group, set())
        candidates = [
            name
            for name, pins_expected in signal_expected.items()
            if pins_expected == pins_in_group
        ]
        if len(candidates) != 1:
            problems.append(f"SVG group {sorted(pins_in_group)} matches {candidates or 'no net'}")
            continue
        name = candidates[0]
        matched.add(name)
        if nets != {name}:
            problems.append(f"net {name} drawn with labels {sorted(nets)}")
    problems.extend(
        f"net {name} is incomplete: expected {sorted(signal_expected[name])}"
        for name in sorted(set(signal_expected) - matched)
    )
    problems.extend(_unwired_problems(unwired, pin_net, rail_nets, port_set))
    return problems


_BOARDS = ("ph_orp_ise", "ecotitr_main")


@lru_cache(maxsize=1)
def _built(board: str):
    return build_circuit(REPO, REPO / "boards" / board)


@pytest.mark.parametrize("board", _BOARDS)
def test_generated_candidate_meets_spec_12_zero_thresholds(board: str) -> None:
    build = _built(board)
    nets = [record["name"] for record in build.sidecar["nets"]]  # type: ignore[index]
    metrics = audit_svg_geometry(build.svg, nets)
    assert metrics.viewbox == (0.0, 0.0, 420.0, 297.0)
    assert metrics.physical_mm == (420.0, 297.0)
    assert metrics.overflow_items == 0
    assert metrics.text_length_attributes == 0
    assert metrics.length_adjust_attributes == 0
    assert metrics.hidden_text == 0
    assert metrics.stroked_text_groups == 0
    assert metrics.rotated_text == 0
    assert metrics.text_below_minimum == 0
    assert metrics.duplicate_text == 0
    assert metrics.duplicate_paths == 0
    assert metrics.zero_length_paths == 0
    assert metrics.text_text_overlaps == 0
    assert metrics.text_body_collisions == 0
    assert metrics.text_wire_collisions == 0
    assert metrics.wire_body_collisions == 0
    assert metrics.label_count > 0
    assert metrics.label_label_overlaps == 0
    assert metrics.label_wire_collisions == 0
    assert metrics.labels_off_sheet == 0
    assert metrics.labels_missing_from_sidecar == 0
    assert metrics.label_texts_not_in_sidecar == 0
    assert metrics.block_frames > 0
    assert metrics.block_frame_overlaps == 0
    assert metrics.block_frames_outside_inner == 0
    assert metrics.block_heading_count == metrics.block_frames
    assert metrics.block_headings_outside_frames == 0
    assert dict(metrics.semantic_counts)["body"] > 0
    assert dict(metrics.semantic_counts)["pin"] > 0
    assert dict(metrics.semantic_counts)["port"] > 0
    assert dict(metrics.semantic_counts)["wire"] > 0
    assert dict(metrics.semantic_counts)["sym"] > 0
    assert metrics.semantic_data_keys == ("data-kind", "data-net", "data-pin", "data-ref")
    assert metrics.has_title and metrics.has_desc and metrics.has_metadata


@pytest.mark.parametrize("board", _BOARDS)
def test_generated_candidate_meets_the_drawing_gates(board: str) -> None:
    build = _built(board)
    assert "OK:" in build.report_text
    assert build.metrics.avoidable_short_segments == 0
    assert build.metrics.jogs == 0
    assert build.metrics.u_turns == 0
    assert build.metrics.parallel_overlaps == 0
    assert build.metrics.align_offsets == 0
    assert build.metrics.collinear_pairs == 0


def test_ecotitr_connector_labels_sit_beside_the_connector() -> None:
    build = _built("ecotitr_main")
    pins = {
        (element["data-ref"], element["data-pin"]): (
            float(element["cx"]),
            float(element["cy"]),
        )
        for element in _svg_elements(build.svg, "circle", "pin")
    }
    labels: dict[str, tuple[float, float, str]] = {}
    for match in re.finditer(r"<text\b([^>]*)>(.*?)</text>", build.svg, re.DOTALL):
        attrs = dict(_ATTR.findall(match.group(1)))
        if attrs.get("class") != "net":
            continue
        content = re.sub(r"<[^>]+>", "", match.group(2)).strip()
        labels[content] = (
            float(attrs["x"]),
            float(attrs["y"]),
            attrs.get("text-anchor", "start"),
        )
    expected = {
        ("J8", "1"): "UART2_RPI",
        ("J8", "2"): "U2TXD",
        ("J9", "1"): "U0TXD",
        ("J9", "2"): "U0RXD",
    }
    for pin_key, net in expected.items():
        assert net in labels
        x, y, anchor = labels[net]
        box = _text_box_mm(x, y, 2.0, anchor, net)
        px, py = pins[pin_key]
        dx = max(box[0] - px, 0.0, px - box[2])
        dy = max(box[1] - py, 0.0, py - box[3])
        # Adjacent connector rows leave one label slot above both pins; the
        # second label clears the pair on the next free grid rows.
        assert (dx * dx + dy * dy) ** 0.5 < 5.0


def test_ecotitr_series_resistor_aligns_to_connector_row() -> None:
    build = _built("ecotitr_main")
    layout = build.layout
    node = layout.node_of["R4"]
    r4_y = node.y + layout.insts["R4"].pin_pos("b")[1]  # type: ignore[reportUnknownVariableType, reportUnknownMemberType]
    j8 = layout.node_of["J8"]
    j8_y = j8.y + layout.insts["J8"].pin_pos("2")[1]  # type: ignore[reportUnknownVariableType, reportUnknownMemberType]
    assert r4_y == j8_y
    assert build.metrics.bends_of("U2TXD") == 0


def test_ecotitr_power_input_and_limit_connector_sit_beside_their_parts() -> None:
    build = _built("ecotitr_main")
    layout = build.layout

    def pin_xy(ref: str, pin: str) -> tuple[float, float]:
        node = layout.node_of[ref]
        px, py = layout.insts[ref].pin_pos(pin)
        return (node.x + px, node.y + py)

    j1_pin = pin_xy("J1", "1")
    f1_pin = pin_xy("F1", "a")
    assert j1_pin[1] == f1_pin[1]
    assert j1_pin[0] < f1_pin[0]
    assert build.metrics.bends_of("+24V_IN") == 0

    j5_empty = pin_xy("J5", "3")
    j5_full = pin_xy("J5", "4")
    r6_in = pin_xy("R6", "a")
    r5_in = pin_xy("R5", "a")
    assert j5_full[1] == r5_in[1]
    assert j5_empty[1] > r6_in[1]
    assert build.metrics.bends_of("LIMIT_FULL_CONN") == 0


def test_ecotitr_regulator_taps_align_with_output_pin_rows() -> None:
    build = _built("ecotitr_main")
    layout = build.layout

    def pin_xy(ref: str, pin: str) -> tuple[float, float]:
        node = layout.node_of[ref]
        px, py = layout.insts[ref].pin_pos(pin)
        return (node.x + px, node.y + py)

    for regulator, fuse, cap, net in (
        ("U3", "F2", "C13", "+5V_RAW"),
        ("U4", "F3", "C11", "+3V3_RAW"),
    ):
        output = pin_xy(regulator, "3")
        fuse_signal = pin_xy(fuse, "a")
        cap_signal = pin_xy(cap, "a")
        assert fuse_signal[0] == cap_signal[0]
        assert fuse_signal[1] < output[1] < cap_signal[1]
        assert (fuse_signal[1] + cap_signal[1]) / 2 == output[1]
        assert build.metrics.bends_of(net) == 0


def test_ecotitr_crowbar_zener_is_vertical_and_aligned_with_pulldown() -> None:
    build = _built("ecotitr_main")
    layout = build.layout

    def pin_xy(ref: str, pin: str) -> tuple[float, float]:
        node = layout.node_of[ref]
        px, py = layout.insts[ref].pin_pos(pin)
        return (node.x + px, node.y + py)

    d4_a, d4_b = pin_xy("D4", "a"), pin_xy("D4", "b")
    r17_a, r17_b = pin_xy("R17", "a"), pin_xy("R17", "b")
    assert d4_a[0] == d4_b[0] == r17_a[0] == r17_b[0]
    assert d4_b[1] < d4_a[1] < r17_b[1]
    assert d4_a[1] < r17_a[1]


@pytest.mark.parametrize("board", _BOARDS)
def test_generated_candidate_svg_reconstructs_the_canonical_netlist(board: str) -> None:
    build = _built(board)
    assert _svg_connection_problems(build.svg, build.netlist, build.circuit.rail_kind) == []
