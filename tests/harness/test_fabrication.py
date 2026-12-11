from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main
from harness.gates.fabrication import (
    BOM_PATH,
    MANIFEST_PATH,
    DrillFile,
    DrillHit,
    DrillTool,
    FabricationError,
    Outline,
    _check_drills_inside,
    _check_stock,
    _outline,
    _parse_drill,
    check_g6,
)
from harness.gates.invariants import render_board
from harness.gates.layout_gate import G5Error, check_g5
from harness.gates.netlist import load_netlist
from harness.gates.pcb import Footprint, Pad, Pcb, Point, Segment, parse_pcb
from harness.gates.process import get_process
from harness.gates.schematic import export_netlist
from harness.resolve.context import Context, resolve_context
from harness.stages.machine import derive_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"
DECISIONS = BOARD / "spec" / "decisions.md"
PCB = BOARD / "design" / "board.kicad_pcb"
GERBERS = BOARD / "fabrication" / "gerbers"
DRILL = BOARD / "fabrication" / "drill"
_HASH = re.compile(r"([a-z_]+_sha256)=([0-9a-f]{64})")


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _context(root: Path) -> Context:
    return resolve_context(root, "synth_board", {})


def _append(root: Path, text: str) -> None:
    path = root / DECISIONS
    existing = path.read_text(encoding="utf-8") if path.is_file() else "# Decision log\n"
    _write(path, existing + text)


def _approve_g1(root: Path) -> None:
    rendered = render_board(root / BOARD)
    _append(
        root,
        "\n```yaml\n"
        "gate: G1\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the invariant checklist.\n"
        f'invariants_sha256: "{rendered.invariants_sha256}"\n'
        f'invariants_md_sha256: "{rendered.invariants_md_sha256}"\n'
        "```\n",
    )


def _approve_g3(root: Path) -> None:
    board = root / BOARD
    export_netlist(board)
    netlist_sha = hashlib.sha256(load_netlist(board).canonical().encode("utf-8")).hexdigest()
    schematic_sha = _sha256(board / "design" / "schematic.kicad_sch")
    _append(
        root,
        "\n```yaml\n"
        "gate: G3\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the schematic.\n"
        f'schematic_sha256: "{schematic_sha}"\n'
        f'netlist_sha256: "{netlist_sha}"\n'
        f'svg_sha256: "{"0" * 64}"\n'
        "```\n",
    )


def _write_bom(root: Path) -> None:
    _write(
        root / BOARD / "bom" / "selected.csv",
        "ref,variant,block,vendor,sku,price_rub,stock,rationale\n"
        "U1,synth_opamp,amp,chipdip,SKU1,100,10,low offset\n"
        "R4,synth_resistor,passive,chipdip,SKU4,10,20,precision\n"
        "J1,synth_header,conn,chipdip,SKU3,50,20,standard header\n",
    )


def _setup(root: Path) -> None:
    _write_bom(root)
    derive_board(root, _context(root))
    _approve_g1(root)
    _approve_g3(root)


def _approve_g5(root: Path, hashes: dict[str, str]) -> None:
    _append(
        root,
        "\n```yaml\n"
        "gate: G5\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the routed layout.\n"
        f'board_sha256: "{hashes["board_sha256"]}"\n'
        f'svg_sha256: "{hashes["svg_sha256"]}"\n'
        f'constraints_sha256: "{hashes["constraints_sha256"]}"\n'
        "```\n",
    )


def _g5_pass(root: Path) -> None:
    with pytest.raises(G5Error) as failure:
        check_g5(root, _context(root))
    hashes = dict(_HASH.findall(str(failure.value)))
    assert set(hashes) == {"board_sha256", "svg_sha256", "constraints_sha256"}
    _approve_g5(root, hashes)


def _ready(root: Path) -> None:
    _setup(root)
    _g5_pass(root)


def _rect_segment(start: tuple[float, float], end: tuple[float, float]) -> Segment:
    return Segment(
        start=Point(*start),
        end=Point(*end),
        width=0.0,
        layer="Edge.Cuts",
        net="",
    )


def _rect_outline() -> tuple[Segment, ...]:
    return (
        _rect_segment((0, 0), (60, 0)),
        _rect_segment((60, 0), (60, 40)),
        _rect_segment((60, 40), (0, 40)),
        _rect_segment((0, 40), (0, 0)),
    )


def _pcb(outline: tuple[Segment, ...]) -> Pcb:
    pad = Pad(number="1", net="GND", position=Point(5, 5), size=(1, 1), through_hole=True)
    footprint = Footprint(reference="J1", lib_id="local:PIN", position=Point(5, 5), pads=(pad,))
    return Pcb(footprints=(footprint,), segments=(), vias=(), zones=(), outline=outline)


def test_g6_exports_only_process_layers(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    result = check_g6(root, root / BOARD, "synth_board", "milled_single_sided")
    assert result.process.id == "milled_single_sided"
    assert [item.layer.filename for item in result.layers] == [
        "copper_front.gbr",
        "outline.gbr",
    ]
    present = {path.name for path in (root / GERBERS).iterdir()}
    assert present == {"copper_front.gbr", "outline.gbr"}
    assert not any("Mask" in name or "Silk" in name for name in present)
    assert result.drill.tools
    assert (root / BOARD / MANIFEST_PATH).is_file()
    assert (root / BOARD / BOM_PATH).is_file()
    manifest = json.loads((root / BOARD / MANIFEST_PATH).read_text(encoding="utf-8"))
    assert manifest["process"] == "milled_single_sided"
    assert [layer["file"] for layer in manifest["layers"]] == [
        "fabrication/gerbers/copper_front.gbr",
        "fabrication/gerbers/outline.gbr",
    ]
    assert manifest["outline"]["closed"] is True
    assert manifest["drill"]["tools"]


def test_g6_rejects_ground_plane_on_single_sided(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    manifest = root / BOARD / "board.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "back_copper: floating", "back_copper: ground_plane"
        ),
        encoding="utf-8",
    )
    _ready(root)
    with pytest.raises(FabricationError, match="ground_plane"):
        check_g6(root, root / BOARD, "synth_board", "milled_single_sided")


def test_g6_requires_g5_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    with pytest.raises(FabricationError, match="no G5 approval"):
        check_g6(root, root / BOARD, "synth_board", "milled_single_sided")


def test_g6_refuses_stale_board(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    board = root / PCB
    board.write_text(board.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(FabricationError, match=r"board\.kicad_pcb hash"):
        check_g6(root, root / BOARD, "synth_board", "milled_single_sided")


def test_g6_refuses_missing_constraints(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    (root / BOARD / "design" / "machine_constraints.json").unlink()
    with pytest.raises(FabricationError, match="machine derive"):
        check_g6(root, root / BOARD, "synth_board", "milled_single_sided")


def test_g6_rejects_unknown_process(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    with pytest.raises(FabricationError, match="not defined"):
        check_g6(root, root / BOARD, "synth_board", "hand_etched")


def test_outline_closed_loop() -> None:
    outline = _outline(_pcb(_rect_outline()))
    assert outline.width_mm == 60
    assert outline.height_mm == 40
    assert len(outline.polygon) == 4


def test_outline_open_fails() -> None:
    open_outline = _rect_outline()[:3]
    with pytest.raises(FabricationError, match="not closed"):
        _outline(_pcb(open_outline))


def test_outline_split_loop_fails() -> None:
    split = (
        *_rect_outline(),
        _rect_segment((10, 10), (20, 10)),
        _rect_segment((20, 10), (20, 20)),
        _rect_segment((20, 20), (10, 10)),
    )
    with pytest.raises(FabricationError, match="more than one closed loop"):
        _outline(_pcb(split))


def test_drill_inside_outline() -> None:
    outline = _outline(_pcb(_rect_outline()))
    drill = DrillFile(
        hits=(DrillHit(x_mm=5, y_mm=5, diameter_mm=0.8),),
        tools=(DrillTool(diameter_mm=0.8, hits=1),),
    )
    _check_drills_inside(outline, drill)


def test_drill_outside_outline_fails() -> None:
    outline = _outline(_pcb(_rect_outline()))
    drill = DrillFile(
        hits=(DrillHit(x_mm=80, y_mm=5, diameter_mm=0.8),),
        tools=(DrillTool(diameter_mm=0.8, hits=1),),
    )
    with pytest.raises(FabricationError, match="outside the board outline"):
        _check_drills_inside(outline, drill)


def test_outline_too_large_for_stock_fails() -> None:
    outline = Outline(polygon=(), width_mm=90, height_mm=80)
    with pytest.raises(FabricationError, match="does not fit stock"):
        _check_stock(outline, (100, 70))


def test_outline_fits_stock_when_rotated() -> None:
    outline = Outline(polygon=(), width_mm=60, height_mm=90)
    _check_stock(outline, (100, 70))


def test_parse_drill_flips_y_and_counts_tools(tmp_path: Path) -> None:
    path = tmp_path / "board.drl"
    path.write_text(
        "M48\n"
        "METRIC\n"
        "T1C0.800\n"
        "T2C1.000\n"
        "G90\n"
        "T1\n"
        "X15.0Y-10.0\n"
        "X15.0Y-12.54\n"
        "T2\n"
        "X20.0Y-5.0\n"
        "M30\n",
        encoding="utf-8",
    )
    drill = _parse_drill(path)
    assert [(hit.x_mm, hit.y_mm) for hit in drill.hits] == [
        (15.0, 10.0),
        (15.0, 12.54),
        (20.0, 5.0),
    ]
    assert drill.tools == (
        DrillTool(diameter_mm=0.8, hits=2),
        DrillTool(diameter_mm=1.0, hits=1),
    )


def test_process_definitions_forbid_mask_and_silk() -> None:
    process = get_process("milled_single_sided")
    assert {"F.Mask", "B.Mask", "F.SilkS", "B.SilkS"} <= set(process.forbidden_layers)
    assert {layer.kicad_layer for layer in process.fabrication_layers()} == {
        "F.Cu",
        "Edge.Cuts",
    }


def test_two_sided_process_exports_bottom_copper() -> None:
    process = get_process("milled_two_sided")
    assert process.bottom_side is True
    assert {layer.kicad_layer for layer in process.fabrication_layers()} == {
        "F.Cu",
        "B.Cu",
        "Edge.Cuts",
    }


def test_g6_rejects_signal_on_single_sided(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    manifest = root / BOARD / "board.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "back_copper: floating", "back_copper: signal"
        ),
        encoding="utf-8",
    )
    _ready(root)
    with pytest.raises(FabricationError, match="signal"):
        check_g6(root, root / BOARD, "synth_board", "milled_single_sided")


def test_g6_exports_two_sided_layers(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    manifest = root / BOARD / "board.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            "back_copper: floating", "back_copper: signal"
        ),
        encoding="utf-8",
    )
    _ready(root)
    result = check_g6(root, root / BOARD, "synth_board", "milled_two_sided")
    assert result.process.id == "milled_two_sided"
    assert [item.layer.filename for item in result.layers] == [
        "copper_front.gbr",
        "copper_back.gbr",
        "outline.gbr",
    ]
    present = {path.name for path in (root / GERBERS).iterdir()}
    assert "copper_back.gbr" in present


def test_parse_pcb_reads_footprint_value(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    pcb = parse_pcb((root / PCB).read_text(encoding="utf-8"))
    values = {footprint.reference: footprint.value for footprint in pcb.footprints}
    assert values["J1"] == "SYNTH_HEADER"


def test_cli_gerbers_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    monkeypatch.chdir(root)
    assert main(["gerbers"]) == 0
    out = capsys.readouterr().out
    assert "PASS: G6 process=milled_single_sided" in out
    assert "outline_closed=true" in out
    assert "constraints_sha256=" in out
