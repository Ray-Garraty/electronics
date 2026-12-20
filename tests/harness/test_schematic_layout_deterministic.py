"""Deterministic schematic placement contract (ADR 0008, plan 012 TASK-5)."""

from __future__ import annotations

import ast
import inspect
import random
import time
from pathlib import Path

import pytest
import yaml
from diagen import parse as parse_diagen
from diagen.geom import Text

from harness.stages import schematic_layout
from harness.stages.schematic_layout import (
    A3Fit,
    DeterministicLayout,
    LabelBox,
    SchematicLayoutError,
    a3_fit,
    build_deterministic_layout,
)

REPO = Path(__file__).parents[2]


def _fixture_circuit():
    return parse_diagen(
        "\n".join(
            [
                "title deterministic fixture",
                "option regions=in,mid,out",
                "option region_layout=in:0,mid:0,out:1",
                "option region_gap=4",
                "option region_row_gap=6",
                "option text_width=0.944882",
                "option text_height=1.574803",
                "option label_line=1.732283",
                "rail VCC",
                "ground GND",
                "R1 res a=IN b=N1 1k region=in",
                "U1 opamp +=N1 -=GND out=OUT v+=VCC v-=GND region=mid",
                "C1 capacitor a=VCC b=GND decouple=U1 region=mid",
                "R2 res a=OUT b=GND 10k region=out",
                "R3 res a=VCC b=GND 10k region=out",
                "input IN",
            ]
        )
    )


def _snapshot(layout: DeterministicLayout) -> str:
    label_boxes = layout.label_boxes()
    nodes = [
        [
            node.id,
            node.x,
            node.y,
            [round(value, 6) for value in node.box],
            [round(value, 6) for value in node.core],
            [[round(value, 6) for value in box] for box in node.obst],
            [member.comp.id for member in node.members],
            [
                [box.component_id, box.text, [round(value, 6) for value in box.box]]
                for box in label_boxes
                if box.component_id in {member.comp.id for member in node.members}
            ],
        ]
        for node in sorted(layout.nodes, key=lambda item: item.id)
    ]
    return repr(nodes).encode("utf-8").decode("utf-8")


def test_same_input_is_byte_identical() -> None:
    first = build_deterministic_layout(_fixture_circuit())
    second = build_deterministic_layout(_fixture_circuit())
    assert _snapshot(first).encode("utf-8") == _snapshot(second).encode("utf-8")


def test_region_rows_are_aligned_and_packed_in_order() -> None:
    layout = build_deterministic_layout(_fixture_circuit())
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

    assert set(boxes) == {"in", "mid", "out"}
    assert boxes["in"][0] < boxes["mid"][0]
    assert boxes["mid"][0] - boxes["in"][2] >= 4 - 1e-9
    assert boxes["out"][1] > max(boxes["in"][1], boxes["mid"][1])
    assert boxes["out"][1] - max(boxes["in"][3], boxes["mid"][3]) >= 6 - 1e-9

    row = parse_diagen(
        "\n".join(
            [
                "title row fixture",
                "option regions=a,b",
                "option region_layout=a:0,b:0",
                "option region_gap=3",
                "rail VCC",
                "ground GND",
                "R1 res a=VCC b=GND 1k region=a",
                "R2 res a=VCC b=GND 1k region=b",
            ]
        )
    )
    row_layout = build_deterministic_layout(row)
    row_boxes = {}
    for node in row_layout.nodes:
        prefix = node.anchor.comp.id[0]
        region = str(node.anchor.comp.attrs["region"])
        row_boxes[region] = (
            node.x + node.box[0],
            node.y + node.box[1],
            node.x + node.box[2],
            node.y + node.box[3],
        )
        assert prefix in ("R",)
    assert abs(row_boxes["a"][1] - row_boxes["b"][1]) < 1e-9
    assert row_boxes["b"][0] - row_boxes["a"][2] >= 3 - 1e-9


def test_connectivity_floorplan_centers_hub_and_surrounds_it() -> None:
    circuit = parse_diagen(
        "\n".join(
            [
                "title connectivity floorplan fixture",
                "option regions=aux,left,hub,right,top",
                "option region_layout=aux:1,left:1,hub:0,right:1,top:1",
                "option region_gap=4",
                "option region_row_gap=6",
                "rail VCC",
                "ground GND",
                "R1 res a=VCC b=GND 10k region=aux",
                "R2 res a=SL b=GND 10k region=left",
                "R3 res a=SR b=GND 10k region=right",
                "R4 res a=ST b=GND 10k region=top",
                "U1 block L1=SL R1=SR T1=ST left=L1 right=R1 top=T1 text=MCU region=hub",
            ]
        )
    )
    layout = build_deterministic_layout(circuit)
    boxes: dict[str, tuple[float, float, float, float]] = {}
    for node in layout.nodes:
        region = str(node.anchor.comp.attrs["region"])
        left = node.x + node.box[0]
        top = node.y + node.box[1]
        right = node.x + node.box[2]
        bottom = node.y + node.box[3]
        current = boxes.get(region)
        boxes[region] = (
            min(left, current[0]) if current else left,
            min(top, current[1]) if current else top,
            max(right, current[2]) if current else right,
            max(bottom, current[3]) if current else bottom,
        )
    center_x = {name: (box[0] + box[2]) / 2.0 for name, box in boxes.items()}
    center_y = {name: (box[1] + box[3]) / 2.0 for name, box in boxes.items()}
    hub_x = (boxes["hub"][0] + boxes["hub"][2]) / 2.0
    hub_y = (boxes["hub"][1] + boxes["hub"][3]) / 2.0
    assert layout.focus is not None
    assert abs(layout.focus[0] - hub_x) <= 1.0
    assert abs(layout.focus[1] - hub_y) <= 1.0
    assert center_x["left"] < center_x["hub"] < center_x["right"]
    assert center_y["top"] < center_y["hub"]
    aux_distance = abs(center_x["aux"] - center_x["hub"])
    assert aux_distance > abs(center_x["left"] - center_x["hub"])
    assert aux_distance > abs(center_x["right"] - center_x["hub"])


def test_series_pin_row_aligns_to_downstream_pin() -> None:
    layout = build_deterministic_layout(_fixture_circuit())
    resistor = layout.node_of["R1"]
    opamp = layout.node_of["U1"]
    r_pin = layout.insts["R1"].pin_pos("b")
    u_pin = layout.insts["U1"].pin_pos("+")
    assert resistor.y + r_pin[1] == opamp.y + u_pin[1]


def test_connector_aligns_to_linked_ic_pin_rows() -> None:
    circuit = parse_diagen(
        "\n".join(
            [
                "title connector alignment fixture",
                "option regions=blk",
                "option region_layout=blk:0",
                "rail VCC",
                "ground GND",
                "U1 block A=M1 B=M2 C=M3 D=M4 E=M5 F=M6 right=A,B,C,D,E,F text=IC region=blk",
                "J1 block P1=M3 P2=M4 P3=M5 P4=M6 text=CONN region=blk",
            ]
        )
    )
    layout = build_deterministic_layout(circuit)

    def pin_y(component: str, pin: str) -> float:
        node = layout.node_of[component]
        return node.y + layout.insts[component].pin_pos(pin)[1]

    for connector_pin, ic_pin in (("P1", "C"), ("P2", "D"), ("P3", "E"), ("P4", "F")):
        assert pin_y("J1", connector_pin) == pin_y("U1", ic_pin)


def test_connector_aligns_to_series_two_terminal_input_row() -> None:
    circuit = parse_diagen(
        "\n".join(
            [
                "title connector series fixture",
                "option regions=blk",
                "option region_layout=blk:0",
                "rail VCC",
                "ground GND",
                "J1 block P1=IN P2=GND right=P1,P2 text=CONN region=blk rank=0",
                "F1 fuse a=IN b=OUT 1A region=blk rank=1",
                "R1 res a=OUT b=VCC 1k region=blk rank=1",
            ]
        )
    )
    for component in circuit.components:
        if component.id == "J1":
            component.type = "connector"
    layout = build_deterministic_layout(circuit)

    def pin_y(component: str, pin: str) -> float:
        node = layout.node_of[component]
        return node.y + layout.insts[component].pin_pos(pin)[1]

    assert pin_y("J1", "P1") == pin_y("F1", "a")


def test_rail_and_ground_placement_keeps_power_on_top() -> None:
    layout = build_deterministic_layout(_fixture_circuit())
    resistor = layout.insts["R3"]
    assert resistor.pin_pos("a")[1] < resistor.pin_pos("b")[1]
    decor_texts = [prim.s for prim in resistor.decor if isinstance(prim, Text)]
    assert "VCC" in decor_texts


def test_labels_are_reserved_with_text_metrics() -> None:
    layout = build_deterministic_layout(_fixture_circuit())
    boxes = layout.label_boxes()
    assert boxes
    for box in boxes:
        assert isinstance(box, LabelBox)
        assert box.text
        assert box.box[2] > box.box[0] and box.box[3] > box.box[1]
    expected_width = 3 * layout.char_w + 0.2
    assert any(abs((box.box[2] - box.box[0]) - expected_width) < 1e-6 for box in boxes)
    nodes_by_component = {member.comp.id: node for node in layout.nodes for member in node.members}
    obstacle_boxes = [
        (node.x + box[0], node.y + box[1], node.x + box[2], node.y + box[3])
        for node in layout.nodes
        for box in node.obst
    ]
    for box in boxes:
        node = nodes_by_component[box.component_id]
        assert box.box[0] >= node.x + node.box[0] - 1e-9
        assert box.box[1] >= node.y + node.box[1] - 1e-9
        assert box.box[2] <= node.x + node.box[2] + 1e-9
        assert box.box[3] <= node.y + node.box[3] + 1e-9
        assert any(
            obstacle[0] <= box.box[0] + 1e-9
            and obstacle[1] <= box.box[1] + 1e-9
            and obstacle[2] >= box.box[2] - 1e-9
            and obstacle[3] >= box.box[3] - 1e-9
            for obstacle in obstacle_boxes
        )


def test_a3_fit_passes_fixture_and_oversize_fails_closed() -> None:
    layout = build_deterministic_layout(_fixture_circuit())
    fit = a3_fit(layout)
    assert isinstance(fit, A3Fit)
    assert fit.fits
    assert fit.width_mm > 0 and fit.height_mm > 0
    assert fit.width_mm <= 420.0 and fit.height_mm <= 297.0

    rows = ["title too wide", "ground GND"]
    rows += [f"R{index} res a=N{index} b=N{index + 1} 1k" for index in range(1, 160)]
    rows.append("input N1")
    rows.append("output N160")
    oversized = parse_diagen("\n".join(rows))
    with pytest.raises(SchematicLayoutError):
        build_deterministic_layout(oversized)


def test_search_options_random_and_wall_clock_are_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    baseline = _snapshot(build_deterministic_layout(_fixture_circuit()))
    noisy = build_deterministic_layout(
        _fixture_circuit(),
        {
            "swaps": [(0, 0)],
            "pinswaps": [("U1", "+", "-")],
            "flips": ["U1"],
            "spacing": 7,
            "xmin": True,
        },
    )
    assert _snapshot(noisy) == baseline

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError(f"forbidden deterministic placement dependency: {args} {kwargs}")

    import diagen.engine as engine

    monkeypatch.setattr(engine, "build_with_layout", fail)
    monkeypatch.setattr(engine, "search_budget", fail)
    monkeypatch.setattr(random, "random", fail)
    monkeypatch.setattr(random, "choice", fail)
    monkeypatch.setattr(random, "shuffle", fail)
    monkeypatch.setattr(time, "perf_counter", fail)
    monkeypatch.setattr(time, "monotonic", fail)
    monkeypatch.setattr(time, "time", fail)
    assert _snapshot(build_deterministic_layout(_fixture_circuit())) == baseline

    source = inspect.getsource(schematic_layout)
    tree = ast.parse(source)
    forbidden = {"random", "time", "build_with_layout", "search_budget", "SEARCH_TRIALS"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(alias.name.split(".")[0] in forbidden for alias in node.names)
        if isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden
        if isinstance(node, ast.Name):
            assert node.id not in forbidden
        if isinstance(node, ast.Attribute):
            assert node.attr not in forbidden


def test_components_from_different_regions_stay_in_separate_nodes() -> None:
    circuit = parse_diagen(
        "\n".join(
            [
                "title cross-region fixture",
                "option regions=a,b",
                "option region_layout=a:0,b:0",
                "rail VCC",
                "ground GND",
                "R1 res a=SIG b=VCC 10k region=a",
                "C1 capacitor a=SIG b=GND 100n region=b",
                "input SIG",
            ]
        )
    )
    layout = build_deterministic_layout(circuit)
    assert layout.node_of["R1"] is not layout.node_of["C1"]


def test_module_has_no_board_ids_or_board_paths() -> None:
    source = inspect.getsource(schematic_layout)
    assert "boards/" not in source
    board_ids = [
        str(yaml.safe_load(path.read_text(encoding="utf-8"))["id"])
        for path in (REPO / "boards").glob("*/board.yaml")
    ]
    assert board_ids
    assert not [board_id for board_id in board_ids if board_id in source]
