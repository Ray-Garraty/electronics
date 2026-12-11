from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from harness.stages.circuit_check import CircuitCheckError, check_circuit
from harness.stages.circuit_source import promote_circuit

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"

SELECTED = (
    "ref,variant,block,vendor,sku,price_rub,stock,rationale\n"
    "U1,synth_opamp,amp,chipdip,SKU1,100,10,low offset\n"
    "R1,synth_resistor,passive,chipdip,SKU4,10,20,precision\n"
    "R2,synth_resistor,passive,chipdip,SKU5,10,20,precision\n"
)
PLACEMENT = """schema_version: 1
board_size_mm: [40, 30]
edge_clearance_mm: 0.5
courtyard_clearance_mm: 0.3
grid_mm: 1.0
hard_rules: []
anchors: {}
fixed:
  U1: [10.0, 10.0, 0]
  R1: [20.0, 10.0, 0]
  R2: [25.0, 10.0, 0]
  J9: [30.0, 10.0, 0]
mounting_holes:
  radius_mm: 2.0
  positions: []
zones:
  all: [0.0, 0.0, 40.0, 30.0]
groups:
  all:
    zone: all
    refs: [U1, R1, R2, J9]
loop:
  seed: 1
  placements: 1
  routing_attempts: 1
  max_variants: 1
  time_budget_s: 1
"""
LAYOUT = """sheets:
  amp: [U1]
  passive: [R1, R2]
  io: [J9]
diagen:
  regions: [amp, passive, io]
  rails:
    +5V: pos
    GND: gnd
"""


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    manifest = root / BOARD / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace("local_parts: []", "local_parts: [J9]")
    manifest.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _seed_inputs(root: Path) -> Path:
    board = root / BOARD
    (board / "bom").mkdir(parents=True, exist_ok=True)
    (board / "bom" / "selected.csv").write_text(SELECTED, encoding="utf-8")
    (board / "design" / "placement.yaml").write_text(PLACEMENT, encoding="utf-8")
    (board / "design" / "schematic_layout.yaml").write_text(LAYOUT, encoding="utf-8")
    promote_circuit(root, board)
    return board


def test_clean_circuit_passes(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board = _seed_inputs(root)
    result = check_circuit(root, board)
    assert result.components == 4
    assert result.nets == 5
    assert result.schematic_sha256
    assert result.svg_sha256


def test_drifted_schematic_fails(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board = _seed_inputs(root)
    schematic = board / "design" / "schematic.kicad_sch"
    text = schematic.read_text(encoding="utf-8")
    schematic.write_text(
        text.replace('(property "Value" "20k"', '(property "Value" "21k"', 1), encoding="utf-8"
    )
    with pytest.raises(CircuitCheckError, match="drift"):
        check_circuit(root, board)


def test_drifted_netlist_fails(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board = _seed_inputs(root)
    netlist = board / "design" / "netlist.net"
    text = netlist.read_text(encoding="utf-8")
    injected = text.replace('(name "/MID")', '(name "/WRONG")', 1)
    netlist.write_text(injected, encoding="utf-8")
    with pytest.raises(CircuitCheckError, match=r"canonical nets|component set"):
        check_circuit(root, board)


def test_orphan_bom_ref_fails(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board = _seed_inputs(root)
    selected = board / "bom" / "selected.csv"
    selected.write_text(
        selected.read_text(encoding="utf-8")
        + "Z9,synth_resistor,passive,chipdip,SKU9,10,20,orphan\n",
        encoding="utf-8",
    )
    with pytest.raises(CircuitCheckError, match=r"not in design/circuit\.yaml"):
        check_circuit(root, board)


def test_orphan_placement_ref_fails(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board = _seed_inputs(root)
    placement = board / "design" / "placement.yaml"
    placement.write_text(
        placement.read_text(encoding="utf-8").replace(
            "  J9: [30.0, 10.0, 0]\n",
            "  J9: [30.0, 10.0, 0]\n  Z9: [5.0, 5.0, 0]\n",
        ),
        encoding="utf-8",
    )
    with pytest.raises(CircuitCheckError, match="references ref"):
        check_circuit(root, board)


def test_missing_drawing_intent_fails(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board = _seed_inputs(root)
    layout = board / "design" / "schematic_layout.yaml"
    layout.write_text(
        layout.read_text(encoding="utf-8").replace("  io: [J9]\n", ""),
        encoding="utf-8",
    )
    promote_circuit(root, board)
    with pytest.raises(CircuitCheckError, match="drawing-intent"):
        check_circuit(root, board)
