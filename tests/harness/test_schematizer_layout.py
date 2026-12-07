from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from harness.gates.netlist import Netlist
from harness.stages.schematizer_layout import (
    LAYOUT_PRESETS,
    LayoutConfig,
    LayoutOptions,
    SchematizerLayoutError,
    _check_candidate_geometry,
    build_generic_netlist,
    load_layout_config,
    promote_ground_symbols,
    render_candidate,
    resolve_layout_options,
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
          (at -5.08 0 0)
          (length 2)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27)))))
        (pin passive line
          (at 5.08 0 180)
          (length 2)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "2" (effects (font (size 1.27 1.27)))))))
    (symbol "local:U"
      (property "Reference" "U")
      (property "Value" "U")
      (symbol "U_1_1"
        (pin power_in line
          (at 0 -5.08 90)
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
    kicad_dir, svg_dir = render_candidate(document, tmp_path / "out", seed=42, check_geometry=False)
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


def test_layout_options_defaults() -> None:
    options = LayoutOptions()
    assert options.seed == 42
    assert options.tries == 3
    assert options.sheet_tries == 1
    assert options.auto_stub is False
    assert options.label_local_nets is True
    assert options.power_symbols is True
    assert options.nudge is True
    assert options.preplace is True
    assert options.flatness == 1.0
    assert options.reuse_layouts is True
    assert options.mode == "normal"


def test_load_layout_config_reads_layout_options(tmp_path: Path) -> None:
    board = tmp_path / "board"
    (board / "design").mkdir(parents=True)
    (board / "design" / "schematic_layout.yaml").write_text(
        "layout:\n"
        "  seed: 7\n"
        "  tries: 5\n"
        "  sheet_tries: 2\n"
        "  auto_stub: 3\n"
        "  nudge: false\n"
        "  flatness: 0.5\n",
        encoding="utf-8",
    )
    config = load_layout_config(board)
    assert config.layout == LayoutOptions(
        seed=7, tries=5, sheet_tries=2, auto_stub=3, nudge=False, flatness=0.5
    )


def test_load_layout_config_rejects_invalid_layout(tmp_path: Path) -> None:
    board = tmp_path / "board"
    (board / "design").mkdir(parents=True)
    path = board / "design" / "schematic_layout.yaml"
    path.write_text("layout:\n  tries: 0\n", encoding="utf-8")
    with pytest.raises(SchematizerLayoutError, match="tries"):
        load_layout_config(board)
    path.write_text("layout:\n  mystery: true\n", encoding="utf-8")
    with pytest.raises(SchematizerLayoutError, match="mystery"):
        load_layout_config(board)


def test_resolve_layout_options_applies_preset_then_overrides() -> None:
    compact = resolve_layout_options(LayoutOptions(tries=1), preset="compact")
    for name, value in LAYOUT_PRESETS["compact"].items():
        assert getattr(compact, name) == value
    overridden = resolve_layout_options(compact, overrides={"tries": 2, "power_symbols": False})
    assert overridden.tries == 2
    assert overridden.power_symbols is False
    assert overridden.sheet_tries == LAYOUT_PRESETS["compact"]["sheet_tries"]


def test_resolve_layout_options_rejects_unknown_names() -> None:
    with pytest.raises(SchematizerLayoutError, match="unknown layout preset"):
        resolve_layout_options(LayoutOptions(), preset="missing")
    with pytest.raises(SchematizerLayoutError, match="unknown layout option"):
        resolve_layout_options(LayoutOptions(), overrides={"missing": 1})


def test_render_candidate_records_effective_options(tmp_path: Path) -> None:
    document = build_generic_netlist(SCHEMATIC, NETLIST, top_name="demo")
    options = LayoutOptions(seed=7, tries=1, auto_stub=2)
    render_candidate(
        document, tmp_path / "out", options=options, check_netlist=False, check_geometry=False
    )
    recorded = json.loads((tmp_path / "out" / "layout_options.json").read_text(encoding="utf-8"))
    assert recorded == asdict(options)


def test_render_candidate_is_deterministic(tmp_path: Path) -> None:
    document = build_generic_netlist(SCHEMATIC, NETLIST, top_name="demo")
    options = LayoutOptions(seed=11, tries=1)
    first = tmp_path / "first"
    second = tmp_path / "second"
    render_candidate(document, first, options=options, check_netlist=False, check_geometry=False)
    render_candidate(document, second, options=options, check_netlist=False, check_geometry=False)

    def snapshot(directory: Path) -> dict[str, bytes]:
        suffixes = {".kicad_sch", ".svg", ".json"}
        return {
            path.relative_to(directory).as_posix(): path.read_bytes()
            for path in sorted(directory.rglob("*"))
            if path.is_file() and path.suffix in suffixes
        }

    assert snapshot(first) == snapshot(second)


def test_compact_candidate_writes_files_and_preserves_document(tmp_path: Path) -> None:
    document = build_generic_netlist(SCHEMATIC, NETLIST, top_name="demo")
    before = json.loads(json.dumps(document))
    options = resolve_layout_options(LayoutOptions(), preset="compact")
    kicad_dir, svg_dir = render_candidate(
        document, tmp_path / "out", options=options, check_geometry=False
    )
    assert list(kicad_dir.glob("*.kicad_sch"))
    assert list(svg_dir.glob("*.svg"))
    assert document == before
    recorded = json.loads((tmp_path / "out" / "layout_options.json").read_text(encoding="utf-8"))
    assert recorded == asdict(options)


def test_render_candidate_geometry_check_accepts_clean_candidate(tmp_path: Path) -> None:
    netlist = Netlist(
        components={"R1": frozenset({"1", "2"})},
        nets={
            "N1": frozenset({("R1", "1")}),
            "N2": frozenset({("R1", "2")}),
        },
    )
    document = build_generic_netlist(SCHEMATIC, netlist, top_name="demo")
    render_candidate(document, tmp_path / "out", check_netlist=False)


OFF_GRID_SCHEMATIC = """(kicad_sch
  (version 20250114)
  (paper "A4")
  (lib_symbols)
  (wire (pts (xy 12.7 12.7) (xy 13.0 12.7)) (stroke (width 0) (type default)))
  (global_label "A" (at 12.7 12.7 180))
  (global_label "B" (at 13.0 12.7 0)))
"""


def test_candidate_geometry_check_rejects_off_grid_schematic(tmp_path: Path) -> None:
    kicad_dir = tmp_path / "kicad"
    svg_dir = tmp_path / "svg"
    kicad_dir.mkdir()
    svg_dir.mkdir()
    (kicad_dir / "demo.kicad_sch").write_text(OFF_GRID_SCHEMATIC, encoding="utf-8")
    (svg_dir / "demo.svg").write_text("<svg/>", encoding="utf-8")
    with pytest.raises(SchematizerLayoutError, match="§2: wire endpoint"):
        _check_candidate_geometry(kicad_dir, svg_dir, "demo")


def test_default_candidate_is_a_single_flat_sheet(tmp_path: Path) -> None:
    document = build_generic_netlist(
        SCHEMATIC, NETLIST, top_name="demo", sheet_map={"power": ["U1"]}
    )
    kicad_dir, svg_dir = render_candidate(
        document, tmp_path / "out", check_netlist=False, check_geometry=False
    )
    assert [path.name for path in kicad_dir.glob("*.kicad_sch")] == ["demo.kicad_sch"]
    assert [path.name for path in svg_dir.glob("*.svg")] == ["demo.svg"]
    recorded = json.loads((tmp_path / "out" / "layout_options.json").read_text(encoding="utf-8"))
    assert recorded["flatness"] == 1.0


def test_render_candidate_records_quality_evidence(tmp_path: Path) -> None:
    document = build_generic_netlist(SCHEMATIC, NETLIST, top_name="demo")
    render_candidate(
        document,
        tmp_path / "out",
        check_netlist=False,
        check_geometry=False,
        sheets=("input", "afe"),
    )
    quality = json.loads((tmp_path / "out" / "quality.json").read_text(encoding="utf-8"))
    assert quality["sheets"] == ["input", "afe"]
    assert "options" in quality
    assert "seed" in quality
    assert "metrics" in quality


def test_readable_preset_exists_for_the_fidelity_plan() -> None:
    assert "readable" in LAYOUT_PRESETS
    options = resolve_layout_options(LayoutOptions(), preset="readable")
    assert options.label_local_nets is False
    assert options.place_fields is True
    assert options.tries >= 8
    assert options.sheet_tries >= 8


NORMALIZE_SOURCE = """(kicad_sch
  (version 20250114)
  (paper "A4")
  (lib_symbols
    (symbol "test:IC"
      (pin_numbers (hide yes))
      (symbol "IC_0_1"
        (rectangle (start -1 -1) (end 1 1)
          (stroke (width 0) (type default)) (fill (type none))))))
  (wire (pts (xy 50.8 50.8) (xy 60.96 50.8)) (stroke (width 0) (type default)))
  (wire (pts (xy 50.8 50.8) (xy 40.64 50.8)) (stroke (width 0) (type default)))
  (wire (pts (xy 50.8 50.8) (xy 50.8 40.64)) (stroke (width 0) (type default)))
  (label "RAIL" (at 50.8 40.64 90) (effects (font (size 1.27 1.27)) (justify left)))
)
"""


def test_normalize_candidate_adds_junctions_and_unrotates_labels() -> None:
    from harness.stages.schematizer_layout import normalize_candidate_schematic

    normalized = normalize_candidate_schematic(NORMALIZE_SOURCE)
    assert "(junction" in normalized
    assert "(at 50.8 40.64 0)" in normalized
    assert '(label "RAIL"' in normalized
    normalized_again = normalize_candidate_schematic(normalized)
    assert normalized_again == normalized


def test_normalize_candidate_sets_pin_number_visibility_by_kind() -> None:
    from harness.stages.schematizer_layout import normalize_candidate_schematic

    visible = normalize_candidate_schematic(NORMALIZE_SOURCE, kinds_by_lib={"test:IC": "ic"})
    assert "(pin_numbers" not in visible
    hidden = normalize_candidate_schematic(NORMALIZE_SOURCE, kinds_by_lib={"test:IC": "resistor"})
    assert "(pin_numbers (hide yes))" in hidden
