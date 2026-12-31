from __future__ import annotations

import re
from pathlib import Path

import yaml

from harness.gates.connectivity import library_pins, placed_pins
from harness.gates.sexpr import child_value, first_child, parse, scalar
from harness.stages.schematic import build_copperhead
from harness.stages.schematic_placement import (
    _parse_groups,
    _property,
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
        assert abs(abs(float(value.group(2)) - float(at.group(2))) - 3.556) < 1e-6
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
