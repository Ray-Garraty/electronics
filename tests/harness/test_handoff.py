from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main
from harness.gates.fabrication import check_g6
from harness.gates.handoff import (
    POSTMORTEM_PATH,
    RUNBOOK_PATH,
    G8Result,
    HandoffError,
    check_g8,
)
from harness.gates.invariants import render_board
from harness.gates.layout_gate import G5Error, check_g5
from harness.gates.netlist import load_netlist
from harness.gates.schematic import export_netlist
from harness.render.handoff import RunbookData, RunbookFile, render_runbook
from harness.resolve.context import Context, resolve_context
from harness.stages.machine import derive_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
REPO_ROOT = Path(__file__).parents[2]
BOARD = Path("boards") / "synth_board"
DECISIONS = BOARD / "spec" / "decisions.md"
TEMPLATE = Path("lib") / "machine" / "synth_mill" / "millproject.template"
_HASH = re.compile(r"([a-z_]+_sha256)=([0-9a-f]{64})")

EXPECTED_G8_HASHES = {
    "board_sha256",
    "constraints_sha256",
    "isolation_sha256",
    "drill_sha256",
    "outline_sha256",
    "runbook_sha256",
}


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    shutil.copytree(REPO_ROOT / "lib" / "gcode", root / "lib" / "gcode")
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
    check_g6(root / BOARD, "synth_board", "milled_single_sided")


def _g8(root: Path) -> G8Result:
    return check_g8(
        root,
        root / BOARD,
        "synth_board",
        "synth_mill",
        "milled_single_sided",
    )


def _approve_g8(root: Path, hashes: dict[str, str]) -> None:
    _append(
        root,
        "\n```yaml\n"
        "gate: G8\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Milled and assembled the synthetic board.\n"
        f'board_sha256: "{hashes["board_sha256"]}"\n'
        f'constraints_sha256: "{hashes["constraints_sha256"]}"\n'
        f'isolation_sha256: "{hashes["isolation_sha256"]}"\n'
        f'drill_sha256: "{hashes["drill_sha256"]}"\n'
        f'outline_sha256: "{hashes["outline_sha256"]}"\n'
        f'runbook_sha256: "{hashes["runbook_sha256"]}"\n'
        "```\n",
    )


def _g8_pass(root: Path) -> G8Result:
    with pytest.raises(HandoffError) as failure:
        _g8(root)
    hashes = dict(_HASH.findall(str(failure.value)))
    assert set(hashes) == EXPECTED_G8_HASHES
    _approve_g8(root, hashes)
    return _g8(root)


def test_g8_passes_and_writes_runbook(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    result = _g8_pass(root)
    assert result.approval.gate == "G8"
    assert (root / BOARD / RUNBOOK_PATH).is_file()
    assert (root / BOARD / POSTMORTEM_PATH).is_file()
    assert result.isolation_sha256 == _sha256(root / BOARD / "gcode" / "isolation.nc")
    text = (root / BOARD / RUNBOOK_PATH).read_text(encoding="utf-8")
    assert result.runbook_sha256 == _sha256(root / BOARD / RUNBOOK_PATH)
    assert result.constraints_sha256 in text
    assert result.isolation_sha256 in text


def test_runbook_has_required_sections(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    result = _g8_pass(root)
    text = result.runbook_path.read_text(encoding="utf-8")
    for heading in (
        "## 1. Before you start",
        "## 2. Zeroing",
        "## 3. Height map",
        "## 4. File order and tool changes",
        "## 8. Rollback",
        "## 9. Operator confirmation (G8)",
    ):
        assert heading in text
    assert "`gcode/isolation.nc`" in text
    assert "`gcode/drill.nc`" in text
    assert "`gcode/outline.nc`" in text
    assert "Set the probe area" in text
    assert "tool change" in text
    assert "Material: FR-4 1.5 mm" in text
    assert "Back copper: floating" in text
    assert "Surface finish: chemical_tin" in text
    assert "### Surface finish" in text


def test_runbook_two_sided_adds_flip_and_back_hash() -> None:
    files = (
        RunbookFile(
            1,
            "gcode/isolation.nc",
            "isolation",
            "isolation V-bit",
            (0.1,),
            -0.12,
            350.0,
            12000,
            "a" * 64,
        ),
        RunbookFile(
            2,
            "gcode/isolation_back.nc",
            "isolation_back",
            "isolation V-bit",
            (0.1,),
            -0.12,
            350.0,
            12000,
            "b" * 64,
        ),
        RunbookFile(
            3, "gcode/drill.nc", "drill", "drill bits", (0.8,), -1.9, 200.0, 12000, "c" * 64
        ),
        RunbookFile(
            4,
            "gcode/outline.nc",
            "outline",
            "outline endmill",
            (2.0,),
            -1.9,
            350.0,
            12000,
            "d" * 64,
        ),
    )
    data = RunbookData(
        board_id="synth_board",
        process="milled_two_sided",
        machine="synth_mill",
        board_sha256="e" * 64,
        constraints_sha256="f" * 64,
        material_substrate="FR-4",
        material_thickness_mm=1.5,
        copper_um_per_side=18,
        material_sides=2,
        back_copper="signal",
        surface_finish="chemical_tin",
        stock_xy_mm=(100.0, 70.0),
        toolpath_x_mm=(0.0, 20.0),
        toolpath_y_mm=(0.0, 20.0),
        z_work_mm=-0.12,
        z_safe_mm=3.0,
        z_change_mm=25.0,
        max_z_cut_mm=-1.6,
        spindle_rpm=12000,
        max_feed_xy_mm_min=350.0,
        max_feed_z_mm_min=200.0,
        require_height_map=True,
        gcode_dialect="grbl_1_1",
        files=files,
        assembly_bom_path="fabrication/bom_assembly.csv",
        assembly_items=(),
    )
    text = render_runbook(data)
    assert "gcode/isolation_back.nc" in text
    assert "## 4a. Flip and registration" in text
    assert "registration datums" in text
    assert f'isolation_back_sha256: "{"b" * 64}"' in text


def test_g8_requires_postmortem(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    (root / BOARD / POSTMORTEM_PATH).unlink()
    with pytest.raises(HandoffError, match=r"postmortem\.md is missing"):
        _g8(root)


def test_g8_requires_approval(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    with pytest.raises(HandoffError, match="no G8 approval"):
        _g8(root)


def test_g8_refuses_stale_runbook(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    _g8_pass(root)
    path = root / DECISIONS
    text = path.read_text(encoding="utf-8")
    text = re.sub(r'runbook_sha256: "[0-9a-f]{64}"', f'runbook_sha256: "{"1" * 64}"', text)
    _write(path, text)
    with pytest.raises(HandoffError, match=r"runbook\.md hash"):
        _g8(root)


def test_g8_requires_cam_outputs(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _setup(root)
    _g5_pass(root)
    with pytest.raises(HandoffError, match="run pcb gerbers"):
        _g8(root)


def test_g8_refuses_non_relative_toolpath(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    path = root / TEMPLATE
    text = path.read_text(encoding="utf-8").replace("\nzero-start = 1\n", "\n")
    _write(path, text)
    with pytest.raises(HandoffError, match="negative coordinates"):
        _g8(root)


def test_cli_handoff_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path)
    _ready(root)
    _g8_pass(root)
    monkeypatch.chdir(root)
    assert main(["handoff"]) == 0
    out = capsys.readouterr().out
    assert "PASS: G8 runbook=boards/synth_board/gcode/runbook.md" in out
    assert "runbook_sha256=" in out
    assert "postmortem=boards/synth_board/reports/postmortem.md" in out
