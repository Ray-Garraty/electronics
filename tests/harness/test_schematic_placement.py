from __future__ import annotations

import re
from pathlib import Path

import yaml

from harness.gates.connectivity import library_pins, placed_pins
from harness.gates.schematic_drawing import measure_schematic
from harness.gates.schematic_geometry import _boxes_overlap, _property_text_items
from harness.gates.sexpr import child_value, first_child, parse, scalar
from harness.stages.schematic import build_copperhead
from harness.stages.schematic_placement import (
    GRID,
    _choose_stub,
    _parse_groups,
    _property,
    _resolve_property_collisions,
    _symbol_blocks,
    _wire_blocks,
)

REPO = Path(__file__).parents[2]


def test_ph_layout_reassigns_unit_rows_and_titles() -> None:
    board = REPO / "boards" / "ph_orp_ise"
    layout = yaml.safe_load(
        (board / "design" / "schematic_layout.yaml").read_text(encoding="utf-8")
    )
    build = build_copperhead(board)
    _items, frames = _parse_groups(build.kicad_text, layout)
    assert set(frames) == {"input", "reference", "adc_i2c", "decoupling"}

    units: dict[str, str] = {}
    for name, frame in frames.items():
        assert frame.caption is not None
        assert scalar(frame.caption.node, 1) == layout["block_titles"][name]
        for item in frame.items:
            if item.kind == "symbol" and _property(item.node, "Reference") == "U1":
                units[child_value(item.node, "unit") or ""] = name
    assert units == {"1": "input", "2": "reference"}

    assert frames["input"].y1 == frames["adc_i2c"].y1
    assert frames["reference"].y1 == frames["decoupling"].y1
    assert frames["input"].y1 < frames["reference"].y1
    assert frames["input"].x2 < frames["adc_i2c"].x1
    assert frames["reference"].x2 <= frames["decoupling"].x1


def test_ph_divider_is_one_vertical_stack_tapping_receiver_row() -> None:
    board = REPO / "boards" / "ph_orp_ise"
    build = build_copperhead(board)
    root = parse(build.kicad_text)
    lib_symbols = first_child(root, "lib_symbols")
    assert lib_symbols is not None
    pins = placed_pins(root, library_pins(lib_symbols))

    r1_top = pins[("R1", "1")]
    r1_mid = pins[("R1", "2")]
    r2_mid = pins[("R2", "1")]
    r2_bottom = pins[("R2", "2")]
    receiver = pins[("U1", "5")]

    for point in (r1_top, r1_mid, r2_mid, r2_bottom):
        assert abs(point[0] - r1_top[0]) < 1e-6
    assert r1_top[1] < r1_mid[1] < r2_mid[1] < r2_bottom[1]
    assert r2_mid[1] - r1_mid[1] >= 2.54 - 1e-6

    midpoint = (r1_mid[0], (r1_mid[1] + r2_mid[1]) / 2.0)
    assert abs(midpoint[1] - receiver[1]) < 1e-6

    def same(left: tuple[float, float], right: tuple[float, float]) -> bool:
        return abs(left[0] - right[0]) < 1e-6 and abs(left[1] - right[1]) < 1e-6

    wires = [(start, end) for _s, _e, _b, start, end in _wire_blocks(build.kicad_text)]
    vertical = sorted(
        (min(start[1], end[1]), max(start[1], end[1]))
        for start, end in wires
        if abs(start[0] - r1_mid[0]) < 1e-6
        and abs(end[0] - r1_mid[0]) < 1e-6
        and abs(start[1] - end[1]) > 1e-6
    )
    cursor = r1_mid[1]
    for low, high in vertical:
        if low - 1e-6 <= cursor <= high + 1e-6:
            cursor = max(cursor, high)
    assert cursor >= r2_mid[1] - 1e-6
    assert any(
        (same(start, midpoint) and same(end, receiver))
        or (same(start, receiver) and same(end, midpoint))
        for start, end in wires
    )
    junctions = [
        (float(match.group(1)), float(match.group(2)))
        for match in re.finditer(
            r"\(junction \(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)", build.kicad_text
        )
    ]
    assert any(same(point, midpoint) for point in junctions)


def test_ph_power_value_labels_sit_at_symbol_offsets() -> None:
    board = REPO / "boards" / "ph_orp_ise"
    build = build_copperhead(board)
    checked = 0
    for ref, (_start, _end, block) in _symbol_blocks(build.kicad_text).items():
        if not ref.startswith("#PWR"):
            continue
        at = re.search(
            r"\n\t\t\(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)(?: (-?\d+))?\)",
            block,
        )
        value = re.search(
            r'\(property "Value" "[^"]*" \(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)',
            block,
        )
        assert at is not None and value is not None
        if at.group(3) not in (None, "0"):
            continue
        assert abs(float(value.group(1)) - float(at.group(1))) < 1e-6
        assert abs(float(value.group(2)) - float(at.group(2))) >= 3.556 - 1e-6
        checked += 1
    assert checked >= 4


def test_ph_hint_gap_keeps_i2c_connector_clear_of_pullups() -> None:
    board = REPO / "boards" / "ph_orp_ise"
    build = build_copperhead(board)
    root = parse(build.kicad_text)
    lib_symbols = first_child(root, "lib_symbols")
    assert lib_symbols is not None
    pins = placed_pins(root, library_pins(lib_symbols))
    r7_x = pins[("R7", "1")][0]
    j1_x = pins[("J1", "1")][0]
    assert j1_x - r7_x > 15.0


def test_ph_schematic_has_no_floating_wire_groups() -> None:
    board = REPO / "boards" / "ph_orp_ise"
    build = build_copperhead(board)
    root = parse(build.kicad_text)
    lib_symbols = first_child(root, "lib_symbols")
    assert lib_symbols is not None
    pins = set(placed_pins(root, library_pins(lib_symbols)).values())
    labels = set()
    for match in re.finditer(
        r'\(label "[^"]*" \(at (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)',
        build.kicad_text,
    ):
        labels.add((float(match.group(1)), float(match.group(2))))
    wires = [(start, end) for _s, _e, _block, start, end in _wire_blocks(build.kicad_text)]
    anchors = pins | labels
    reachable: set[int] = set()
    points = set(anchors)
    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []

    def on_segment(
        point: tuple[float, float], segment: tuple[tuple[float, float], tuple[float, float]]
    ) -> bool:
        (x, y), ((x1, y1), (x2, y2)) = point, segment
        if abs((x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)) > 1e-4:
            return False
        return (
            min(x1, x2) - 1e-4 <= x <= max(x1, x2) + 1e-4
            and min(y1, y2) - 1e-4 <= y <= max(y1, y2) + 1e-4
        )

    changed = True
    while changed:
        changed = False
        for index, (start, end) in enumerate(wires):
            if index in reachable:
                continue
            if (
                start in points
                or end in points
                or any(
                    on_segment(start, segment) or on_segment(end, segment) for segment in segments
                )
                or any(on_segment(point, (start, end)) for point in points)
            ):
                reachable.add(index)
                points.update((start, end))
                segments.append((start, end))
                changed = True
    assert len(reachable) == len(wires)


def test_stub_avoids_existing_label_outline() -> None:
    point = (0.0, 0.0)
    body = (-5.0, 0.0, 5.0, 10.0)
    label_box = (-1.5, -1.5, 1.5, -0.2)
    stub = _choose_stub("NET", point, [], [], [], [label_box], body=body)
    assert stub is not None
    _segment, target, _justify = stub
    assert abs(target[1]) < 1e-6


def test_stub_ignores_zone_containing_its_start_point() -> None:
    point = (0.0, 0.0)
    body = (-5.0, 0.0, 5.0, 10.0)
    zone = (-2.0, -1.0, 2.0, 1.0)
    stub = _choose_stub("NET", point, [], [], [], [zone], body=body)
    assert stub is not None
    _segment, target, _justify = stub
    assert target[0] == 0.0
    assert target[1] == -2 * GRID


POWER_VALUE_OVERLAP = (
    "(kicad_sch\n"
    "\t(lib_symbols)\n"
    "\t(symbol\n"
    '\t\t(lib_id "power:+3V3")\n'
    "\t\t(at 50.8 50.8 90)\n"
    "\t\t(unit 1)\n"
    '\t\t(property "Reference" "#PWR01" (at 50.8 50.8 0)\n'
    "\t\t\t(effects (font (size 1.27 1.27)) hide)\n"
    "\t\t)\n"
    '\t\t(property "Value" "+3V3" (at 44.323 50.8 90)\n'
    "\t\t\t(effects (font (size 1.27 1.27)))\n"
    "\t\t)\n"
    '\t\t(pin "1")\n'
    "\t)\n"
    "\t(symbol\n"
    '\t\t(lib_id "power:GND")\n'
    "\t\t(at 50.8 53.34 270)\n"
    "\t\t(unit 1)\n"
    '\t\t(property "Reference" "#PWR02" (at 50.8 53.34 0)\n'
    "\t\t\t(effects (font (size 1.27 1.27)) hide)\n"
    "\t\t)\n"
    '\t\t(property "Value" "GND" (at 44.323 50.8 90)\n'
    "\t\t\t(effects (font (size 1.27 1.27)))\n"
    "\t\t)\n"
    '\t\t(pin "1")\n'
    "\t)\n"
    ")\n"
)


def test_power_value_texts_are_resolved_off_each_other() -> None:
    resolved = _resolve_property_collisions(POWER_VALUE_OVERLAP)
    assert resolved != POWER_VALUE_OVERLAP
    items = _property_text_items(parse(resolved))
    assert len(items) == 2
    assert not _boxes_overlap(items[0].box, items[1].box)


def test_ecotitr_collinear_led_pair_uses_matched_labels_without_alignment_offset() -> None:
    board = REPO / "boards" / "ecotitr_main"
    build = build_copperhead(board)
    metrics = measure_schematic(build.kicad_text)
    assert metrics.align_offsets == 0
    led = [net for net in metrics.nets if net.net == "LED_A"]
    assert len(led) == 1
    assert led[0].bends == 0
    assert build.kicad_text.count('(global_label "LED_A"') == 2
