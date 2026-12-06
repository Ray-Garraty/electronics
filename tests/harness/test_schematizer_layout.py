from __future__ import annotations

from pathlib import Path

from harness.gates.netlist import Netlist
from harness.stages.schematizer_layout import (
    LayoutConfig,
    build_generic_netlist,
    load_layout_config,
    promote_ground_symbols,
    render_candidate,
)

SCHEMATIC = """(kicad_sch
  (title_block (title "adapter demo"))
  (lib_symbols
    (symbol "local:R"
      (property "Reference" "R")
      (property "Value" "R")
      (symbol "R_0_1"
        (polyline
          (pts (xy 0 -2) (xy 0 2))
          (stroke (width 0) (type default))
          (fill (type none))))
      (symbol "R_1_1"
        (pin passive line
          (at -5 0 0)
          (length 2)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27)))))
        (pin passive line
          (at 5 0 180)
          (length 2)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "2" (effects (font (size 1.27 1.27)))))))
    (symbol "local:U"
      (property "Reference" "U")
      (property "Value" "U")
      (symbol "U_1_1"
        (pin power_in line
          (at 0 -5 90)
          (length 2)
          (name "V+" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27)))))))
    (symbol "local:PWR_FLAG"
      (property "Reference" "#FLG")
      (symbol "PWR_FLAG_0_0"
        (pin power_out line
          (at 0 0 90)
          (length 0)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27))))))))
  (symbol
    (lib_id "local:R")
    (at 10 10 0)
    (property "Reference" "R1")
    (property "Value" "10k")
    (property "Footprint" "local:R"))
  (symbol
    (lib_id "local:U")
    (at 20 10 0)
    (property "Reference" "U1")
    (property "Value" "U")
    (property "Footprint" "local:U")))
"""

NETLIST = Netlist(
    components={"R1": frozenset({"1", "2"}), "U1": frozenset({"1"})},
    nets={
        "N1": frozenset({("R1", "1")}),
        "N2": frozenset({("R1", "2")}),
        "+5V": frozenset({("U1", "1")}),
    },
)


def test_build_generic_netlist_maps_pins_nets_and_sheets() -> None:
    document = build_generic_netlist(
        SCHEMATIC,
        NETLIST,
        top_name="demo",
        sheet_map={"power": ["U1"]},
    )
    components = {record["ref"]: record for record in document["components"]}
    assert set(components) == {"R1", "U1", "#FLG1"}
    assert components["R1"]["pins"] == [
        {"num": "1", "unit": 1, "net": "N1", "pintype": "PASSIVE"},
        {"num": "2", "unit": 1, "net": "N2", "pintype": "PASSIVE"},
    ]
    assert components["U1"]["hiertuple"] == ["", "power"]
    assert components["#FLG1"]["pins"][0]["net"] == "+5V"
    assert document["sheets"] == [[""], ["", "power"]]
    assert "local:R" in document["symbols"]


def test_build_generic_netlist_flags_power_in_net() -> None:
    document = build_generic_netlist(SCHEMATIC, NETLIST, top_name="demo")
    nets = {record["name"]: record for record in document["nets"]}
    assert {node["ref"] for node in nets["+5V"]["nodes"]} == {"U1", "#FLG1"}
    flag = next(node for node in nets["+5V"]["nodes"] if node["ref"] == "#FLG1")
    assert flag["pintype"] == "POWER_OUT"


def test_load_layout_config_reads_sheets_and_substitutions(tmp_path: Path) -> None:
    board = tmp_path / "board"
    (board / "design").mkdir(parents=True)
    (board / "design" / "schematic_layout.yaml").write_text(
        "sheets:\n  afe: [U1, C1]\nsymbol_substitutions:\n  local:U: Device:U\n",
        encoding="utf-8",
    )
    assert load_layout_config(board) == LayoutConfig(
        sheets={"afe": ["U1", "C1"]},
        symbol_substitutions={"local:U": "Device:U"},
    )


def test_load_layout_config_defaults_to_empty(tmp_path: Path) -> None:
    assert load_layout_config(tmp_path) == LayoutConfig(sheets={}, symbol_substitutions={})


def test_render_candidate_writes_kicad_and_svg(tmp_path: Path) -> None:
    document = build_generic_netlist(SCHEMATIC, NETLIST, top_name="demo")
    kicad_dir, svg_dir = render_candidate(document, tmp_path / "out", seed=42)
    assert list(kicad_dir.glob("*.kicad_sch"))
    assert list(svg_dir.glob("*.svg"))


def test_build_generic_netlist_flags_custom_ground_without_power_pin() -> None:
    netlist = Netlist(
        components={"R1": frozenset({"1", "2"})},
        nets={
            "AGND": frozenset({("R1", "1")}),
            "N2": frozenset({("R1", "2")}),
        },
    )
    document = build_generic_netlist(SCHEMATIC, netlist, top_name="demo")
    flags = [record["ref"] for record in document["components"] if record["ref"].startswith("#")]
    assert flags == ["#FLG1"]
    nets = {record["name"]: record for record in document["nets"]}
    assert any(node["ref"] == "#FLG1" for node in nets["AGND"]["nodes"])


LABEL_SCHEMATIC = """(kicad_sch
  (uuid root-uuid)
  (lib_symbols
  )
  (global_label "AGND"
    (shape bidirectional)
    (at 10 20 270)
    (uuid label-agnd))
  (global_label "SIG"
    (shape input)
    (at 30 40 0)
    (uuid label-sig)))
"""


def test_promote_ground_symbols_replaces_ground_labels_and_localizes_signal_labels() -> None:
    promoted = promote_ground_symbols(LABEL_SCHEMATIC, project="demo")
    assert '(global_label "AGND"' not in promoted
    assert '(global_label "SIG"' not in promoted
    assert '(label "SIG"' in promoted
    assert '(lib_id "power:AGND")' in promoted
    assert '(symbol "power:AGND"' in promoted
    assert promoted == promote_ground_symbols(LABEL_SCHEMATIC, project="demo")
