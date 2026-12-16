from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board" / "design" / "board.kicad_pcb"

PLACEMENT = """schema_version: 1
board_size_mm: [50, 50]
edge_clearance_mm: 0.5
courtyard_clearance_mm: 0.2
grid_mm: 1.0
hard_rules: []
anchors:
  J1: {edge: left, position: 0.5}
  U1: {edge: right, position: 0.5}
  R4: {edge: left, position: 0.8}
mounting_holes:
  radius_mm: 1.0
  positions: []
zones:
  all: [0.0, 0.0, 50.0, 50.0]
groups: {}
loop:
  max_variants: 2
  attempts_per_variant: 1
  passes: [5]
  selections: [sequential]
  max_runtime_s: 60
  threads: 1
  seed_base: 0
"""


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "boards" / "synth_board" / "design" / "placement.yaml").write_text(
        PLACEMENT, encoding="utf-8"
    )
    monkeypatch.chdir(root)
    return root


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_layout_loop_dry_run_writes_evidence_and_does_not_promote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    board = root / BOARD
    before = _digest(board)
    run_dir = root / "output" / "routing-loop" / "dry"
    assert main(["layout", "loop", "--dry-run", "--run-dir", str(run_dir)]) == 0
    assert _digest(board) == before
    for name in ("variants.json", "candidates.json", "placement_report.json"):
        assert (run_dir / name).is_file()
    assert isinstance(json.loads((run_dir / "candidates.json").read_text()), dict)
    report = json.loads((run_dir / "placement_report.json").read_text())
    assert isinstance(report, list) and len(report) == 3
    assert report[0]["name"] == "keep"
    for row in report:
        for key in ("bends", "layer_conflicts", "surrogate", "via_cost", "layer_preference"):
            assert key in row


def test_layout_loop_reports_budget_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    run_dir = root / "output" / "routing-loop" / "dry"
    assert (
        main(
            [
                "layout",
                "loop",
                "--dry-run",
                "--run-dir",
                str(run_dir),
                "--max-variants",
                "1",
                "--max-attempts",
                "1",
            ]
        )
        == 0
    )
    report = json.loads((run_dir / "placement_report.json").read_text())
    assert len(report) == 2
    assert report[0]["name"] == "keep"


def test_ignored_drc_types_have_one_owner() -> None:
    from harness.layout import loop, verdict

    assert loop.IGNORED_DRC_TYPES is verdict.IGNORED_DRC_TYPES


def test_kicad_project_finder_is_shared(tmp_path: Path) -> None:
    from harness.common.kicad_project import KicadProjectError, single_project
    from harness.gates import drc, layout

    assert drc.single_project is single_project
    assert layout.single_project is single_project
    with pytest.raises(KicadProjectError, match="missing"):
        single_project(tmp_path)
    design = tmp_path / "design"
    design.mkdir()
    (design / "a.kicad_pro").write_text("{}", encoding="utf-8")
    (design / "b.kicad_pro").write_text("{}", encoding="utf-8")
    with pytest.raises(KicadProjectError, match="multiple"):
        single_project(tmp_path)
