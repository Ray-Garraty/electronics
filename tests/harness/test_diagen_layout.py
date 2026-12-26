"""DG4: functional regions, decoupling placement and a clean candidate.

The active board is the end-to-end fixture; a small synthetic circuit covers a
region band and a decoupling mount without the board's KiCad symbols.
"""

from __future__ import annotations

import itertools
from functools import lru_cache
from pathlib import Path

import pytest
import yaml
from diagen import parse as parse_diagen
from diagen import to_svg
from diagen.engine import build
from diagen.geom import Text, apply, prim_box, text_box, union
from diagen.layout import Layout
from diagen.netlist import Circuit

from harness.gates.netlist import parse_netlist
from harness.render.schematic_metrics import measure_drawing
from harness.stages.diagen_adapter import (
    DiagenAdapterError,
    SymbolTable,
    _layout_hints,
    build_diagen_circuit,
)

REPO = Path(__file__).parents[2]
DESIGN = REPO / "boards" / "ph_orp_ise" / "design"


def _config() -> dict[str, object]:
    raw = yaml.safe_load((DESIGN / "schematic_layout.yaml").read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return raw


@lru_cache(maxsize=1)
def _board() -> tuple[Circuit, SymbolTable]:
    netlist = parse_netlist((DESIGN / "netlist.net").read_text(encoding="utf-8"))
    schematic = (DESIGN / "schematic.kicad_sch").read_text(encoding="utf-8")
    return build_diagen_circuit(netlist, schematic, _config())


def _layout(circuit: Circuit) -> Layout:
    return Layout(circuit).run()


def _body_boxes(layout: Layout) -> dict[str, tuple[float, float, float, float]]:
    boxes: dict[str, tuple[float, float, float, float]] = {}
    for node in layout.nodes:
        for member in node.members:
            placed = member.moved(node.x, node.y)
            box = union([prim_box(apply(placed, prim)) for prim in member.sym.prims])
            assert box is not None
            boxes[member.comp.id] = box
    return boxes


def _overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] - 1e-9 and b[0] < a[2] - 1e-9 and a[1] < b[3] - 1e-9 and b[1] < a[3] - 1e-9


def test_dual_opamp_unit_can_sit_in_its_own_region() -> None:
    circuit, _ = _board()
    regions = {component.id: component.attrs.get("region") for component in circuit.components}
    assert regions["U1.1"] == "input"
    assert regions["U1.2"] == "reference"


def test_reference_line_sits_below_the_signal_line() -> None:
    circuit, _ = _board()
    layout = _layout(circuit)
    top_regions = {"input", "adc_i2c"}
    lower_regions = {"reference", "decoupling"}
    top = [node.y for node in layout.nodes if node.anchor.comp.attrs.get("region") in top_regions]
    lower = [
        node.y for node in layout.nodes if node.anchor.comp.attrs.get("region") in lower_regions
    ]
    assert top and lower
    assert max(top) < min(lower)


def test_bad_unit_region_is_rejected() -> None:
    bad = {"diagen": {"unit_regions": {"U1": {"x": "ref"}}}}
    with pytest.raises(DiagenAdapterError):
        _layout_hints(bad)


def test_regions_are_contiguous_bands_in_declared_order() -> None:
    circuit, _ = _board()
    layout = _layout(circuit)
    regions = ["input", "reference", "adc_i2c", "decoupling"]

    bands: dict[str, set[int]] = {}
    for node in layout.nodes:
        region = node.anchor.comp.attrs.get("region")
        if region is not None:
            bands.setdefault(str(region), set()).add(node.layer)

    assert [region for region in regions if region in bands] == regions
    for previous, following in itertools.pairwise(regions):
        assert max(bands[previous]) < min(bands[following])


def test_decoupling_caps_sit_in_their_block_and_rail_up() -> None:
    circuit, _ = _board()
    layout = _layout(circuit)
    components = {component.id: component for component in circuit.components}
    for cap in ("C1", "C2", "C3", "C4", "C5", "C6"):
        assert components[cap].attrs.get("region") == "decoupling", cap
        inst = layout.insts[cap]
        # pin "a" is the rail side after _orient_shunts: it must sit above
        # the ground pin so the sheet reads power-top / ground-bottom.
        assert inst.pin_pos("a")[1] < inst.pin_pos("b")[1], f"{cap} rail is not on top"


def test_candidate_has_no_part_or_text_overlap() -> None:
    circuit, _ = _board()
    layout = _layout(circuit)
    boxes = _body_boxes(layout)
    names = list(boxes)
    overlaps = [
        (a, b)
        for index, a in enumerate(names)
        for b in names[index + 1 :]
        if _overlap(boxes[a], boxes[b])
    ]
    assert overlaps == []

    drawing, report = build(circuit)
    assert report.ok, report.text()
    texts = [prim for prim in drawing.prims if isinstance(prim, Text)]
    text_overlaps = [
        (first.s, second.s)
        for index, first in enumerate(texts)
        for second in texts[index + 1 :]
        if _overlap(text_box(first), text_box(second))
    ]
    assert text_overlaps == []


def test_candidate_pins_stay_on_grid_and_runs_are_byte_identical() -> None:
    circuit, table = _board()
    for entry in table.symbols.values():
        for pin in entry.symbol.pins.values():
            assert isinstance(pin.x, int)
            assert isinstance(pin.y, int)

    first, first_report = build(circuit)
    second, second_report = build(circuit)
    assert first_report.ok and second_report.ok
    assert first_report.as_dict() == second_report.as_dict()
    assert to_svg(first) == to_svg(second)


def test_region_gaps_and_rows_follow_the_layout_config() -> None:
    circuit, _ = _board()
    layout = _layout(circuit)
    diagen = _config()["diagen"]
    gap = int(diagen["region_gap"])
    row_gap = int(diagen["region_row_gap"])
    boxes: dict[str, tuple[float, float, float, float]] = {}
    for node in layout.nodes:
        region = node.anchor.comp.attrs.get("region")
        if region is None:
            continue
        left = node.x + node.box[0]
        top = node.y + node.box[1]
        right = node.x + node.box[2]
        bottom = node.y + node.box[3]
        current = boxes.get(str(region))
        boxes[str(region)] = (
            min(left, current[0]) if current else left,
            min(top, current[1]) if current else top,
            max(right, current[2]) if current else right,
            max(bottom, current[3]) if current else bottom,
        )

    top_row = ["input", "adc_i2c"]
    for previous, following in itertools.pairwise(top_row):
        assert boxes[following][0] - boxes[previous][2] >= gap, (previous, following)

    top = min(boxes[name][1] for name in top_row)
    lower_names = [name for name in ("reference", "decoupling") if name in boxes]
    lower = min(boxes[name][1] for name in lower_names)
    assert lower - top >= max(boxes[name][3] for name in top_row) - top + row_gap


def test_synthetic_region_and_decoupling_mount() -> None:
    circuit = parse_diagen(
        "\n".join(
            [
                "title synthetic",
                "option regions=in,mid,out",
                "rail VCC",
                "ground GND",
                "R1 res a=IN b=N1 1k region=in",
                "R2 res a=N1 b=OUT 1k region=mid",
                "U1 opamp +=N1 -=OUT out=O2 v+=VCC v-=GND region=mid",
                "C1 capacitor a=VCC b=GND decouple=U1 region=mid",
                "R3 res a=OUT b=GND 10k region=out",
            ]
        )
    )
    layout = _layout(circuit)

    assert circuit.options["regions"] == "in,mid,out"
    node = layout.node_of["C1"]
    assert "U1" in {member.comp.id for member in node.members}
    bands: dict[str, set[int]] = {}
    for entry in layout.nodes:
        region = entry.anchor.comp.attrs.get("region")
        if region is not None:
            bands.setdefault(str(region), set()).add(entry.layer)
    assert max(bands["in"]) < min(bands["mid"]) < min(bands["out"])
    assert build(circuit)[1].ok


def test_divider_ground_leg_sits_after_its_series_part() -> None:
    circuit = parse_diagen(
        "\n".join(
            [
                "title divider",
                "V1 vsource VREF 0 2.5V",
                "R1 res VREF MID 1k",
                "R2 res MID 0 10k",
                "output MID",
            ]
        )
    )
    layout = _layout(circuit)
    node = layout.node_of["R1"]
    assert layout.node_of["R2"] is node

    def pin_xy(component: str, pin: str) -> tuple[float, float]:
        px, py = layout.insts[component].pin_pos(pin)
        return (node.x + px, node.y + py)

    r1_a, r1_b = pin_xy("R1", "a"), pin_xy("R1", "b")
    r2_a, r2_b = pin_xy("R2", "a"), pin_xy("R2", "b")
    assert r1_a[0] == r1_b[0] == r2_a[0] == r2_b[0]
    assert r1_a[1] < r1_b[1] < r2_a[1] < r2_b[1]
    drawing, report = build(circuit)
    assert report.ok, report.text()
    metrics = measure_drawing(drawing)
    assert metrics.bends_of("MID") == 0


def test_board_divider_is_one_vertical_stack() -> None:
    circuit, _ = _board()
    layout = _layout(circuit)
    node = layout.node_of["R1"]
    assert layout.node_of["R2"] is node
    assert layout.node_of["U2"].x < node.x

    def pin_xy(component: str, pin: str) -> tuple[float, float]:
        px, py = layout.insts[component].pin_pos(pin)
        return (node.x + px, node.y + py)

    r1_a, r1_b = pin_xy("R1", "a"), pin_xy("R1", "b")
    r2_a, r2_b = pin_xy("R2", "a"), pin_xy("R2", "b")
    assert r1_a[0] == r1_b[0] == r2_a[0] == r2_b[0]
    assert r1_a[1] < r1_b[1] < r2_a[1] < r2_b[1]
    drawing, report = build(circuit)
    assert report.ok, report.text()
    metrics = measure_drawing(drawing)
    assert metrics.bends_of("VG_REF") == 0
    assert metrics.bends_of("VREF_2V5") <= 1


def test_series_part_output_aligns_to_ic_input_row() -> None:
    circuit = parse_diagen(
        "\n".join(
            [
                "title align",
                "option align_rows=true",
                "V1 vsource VIN 0 5V",
                "R1 res VIN MID 1k",
                "U1 opamp +=MID -=FB out=OUT v+=VCC v-=GND",
                "R2 res OUT FB 1k",
                "output OUT",
            ]
        )
    )
    layout = _layout(circuit)

    def pin_y(component: str, pin: str) -> float:
        node = layout.node_of[component]
        return node.y + layout.insts[component].pin_pos(pin)[1]

    assert pin_y("R1", "b") == pin_y("U1", "+")
    drawing, report = build(circuit)
    assert report.ok, report.text()
    assert measure_drawing(drawing).bends_of("MID") == 0


def test_board_row_alignment_meets_the_l2_bend_targets() -> None:
    circuit, _ = _board()
    drawing, report = build(circuit)
    assert report.ok, report.text()
    metrics = measure_drawing(drawing)
    # VOUT_A is one net on three non-collinear pins around the op-amp body; a
    # single bend is geometrically impossible without moving the body. It is
    # tracked as the documented L2 deviation in the plan.
    assert metrics.bends_of("AIN0") <= 1
    assert metrics.bends_of("VIN_ELEC") <= 1
    assert metrics.bends_of("SDA") <= 1
    assert metrics.bends <= 18
    assert any(item.net == "VIN_ELEC" and item.straight for item in metrics.nets)


def test_synthetic_bias_net_routes_as_one_trunk() -> None:
    lines = [
        "title bias",
        "option regions=src,dst",
        "V1 vsource BIAS 0 2.5V region=src",
        "R1 res a=BIAS b=N1 1k region=dst",
        "R2 res a=BIAS b=N2 1k region=dst",
        "R3 res a=N1 b=0 1k region=dst",
        "R4 res a=N2 b=0 1k region=dst",
    ]
    plain = build(parse_diagen("\n".join(lines)))[0]
    bus = build(parse_diagen("\n".join([*lines[:2], "option bus_nets=BIAS", *lines[2:]])))[0]

    plain_metrics = measure_drawing(plain)
    bus_metrics = measure_drawing(bus)
    assert bus_metrics.bends_of("BIAS") < plain_metrics.bends_of("BIAS")
    assert bus_metrics.crossings <= plain_metrics.crossings


def test_board_cleanup_leaves_no_jog_short_or_collinear_wire() -> None:
    """L5: after the guarded cleanup, one-grid jogs, U-turns, redundant same-net
    overlaps, avoidable short segments and collinear different nets are zero."""
    circuit, _ = _board()
    drawing, report = build(circuit)
    assert report.ok, report.text()
    metrics = measure_drawing(drawing)
    assert metrics.jogs == 0
    assert metrics.u_turns == 0
    assert metrics.parallel_overlaps == 0
    assert metrics.avoidable_short_segments == 0
    assert metrics.collinear_pairs == 0


def test_board_bias_net_trunk_is_guarded() -> None:
    """L4 on the board fixture: the guarded declared-bus variant keeps VG on
    its routed 6-bend, single-crossing shape instead of adding a jog."""
    assert "VG" in _config()["diagen"]["bus_nets"]
    circuit, _ = _board()
    drawing, report = build(circuit)
    assert report.ok, report.text()
    metrics = measure_drawing(drawing)
    assert metrics.bends_of("VG") == 6
    assert metrics.crossings == 1
