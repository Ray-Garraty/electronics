from __future__ import annotations

import json
import shutil
from pathlib import Path

from harness.layout.loop import run_loop
from harness.layout.placement import Candidate
from harness.layout.single_layer import AttemptConfig, AttemptResult
from harness.schemas.manifest import ROUTING_LOOP_SUMMARY_SCHEMA, validation_errors

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"

PLACEMENT = """schema_version: 1
board_size_mm: [20, 20]
edge_clearance_mm: 0.5
courtyard_clearance_mm: 0.2
grid_mm: 1.0
anchors:
  J1: {edge: left, position: 0.5}
  U1: {edge: right, position: 0.5}
  R4: {edge: left, position: 0.8}
mounting_holes:
  radius_mm: 1.0
  positions: []
zones:
  all: [0.0, 0.0, 20.0, 20.0]
groups: {}
loop:
  max_variants: 1
  attempts_per_variant: 2
  passes: [5]
  selections: [sequential]
  max_runtime_s: 300
  threads: 1
  seed_base: 0
"""


def _assert_summary_schema(path: Path) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    assert validation_errors(document, ROUTING_LOOP_SUMMARY_SCHEMA) == []


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    (root / BOARD / "design" / "placement.yaml").write_text(PLACEMENT, encoding="utf-8")
    return root


def _variant(board_root: Path, board_path: Path, count: int, seed_base: int) -> list[Candidate]:
    return [Candidate(name="v0", seed=seed_base, moves={}, hpwl=0.0, crossings=0)]


def _result(work_dir: Path, source: Path, config: AttemptConfig, clean: bool) -> AttemptResult:
    work_dir.mkdir(parents=True, exist_ok=True)
    board = work_dir / "routed.kicad_pcb"
    shutil.copy2(source, board)
    return AttemptResult(
        config=config,
        unconnected=0 if clean else 3,
        errors=(),
        warnings=(),
        track_width=0,
        tracks_on_bcu=0,
        vias=0,
        clean=clean,
        dsn=work_dir / "board_single.dsn",
        ses=work_dir / "board.ses",
        log=work_dir / "freerouting.log",
        board=board,
    )


def test_loop_stops_on_clean_candidate(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    calls = []

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        calls.append(config)
        return _result(work, source, config, clean=True)

    summary = run_loop(
        board_root, board, tmp_path / "run", variant_source=_variant, attempt_runner=runner
    )
    assert summary.clean is True
    assert summary.stopping_reason == "clean"
    assert summary.attempts == 1
    assert summary.variants_tried == 1
    assert summary.clean_board is not None and summary.clean_board.is_file()
    assert len(calls) == 1
    _assert_summary_schema(summary.run_dir / "summary.json")


def test_loop_stops_on_attempt_budget(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    calls = []

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        calls.append(config)
        return _result(work, source, config, clean=False)

    summary = run_loop(
        board_root, board, tmp_path / "run", variant_source=_variant, attempt_runner=runner
    )
    assert summary.clean is False
    assert summary.stopping_reason == "attempts"
    assert summary.attempts == 2
    assert summary.best is not None
    assert len(calls) == 2
    _assert_summary_schema(summary.run_dir / "summary.json")


def test_loop_resume_skips_completed_attempts(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    run_dir = tmp_path / "run"

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        return _result(work, source, config, clean=False)

    first = run_loop(board_root, board, run_dir, variant_source=_variant, attempt_runner=runner)
    assert first.attempts == 2

    def forbidden(
        board_root: Path, source: Path, work: Path, config: AttemptConfig
    ) -> AttemptResult:
        raise AssertionError("resume must not repeat a logged attempt")

    second = run_loop(
        board_root,
        board,
        run_dir,
        variant_source=_variant,
        attempt_runner=forbidden,
        resume=True,
    )
    assert second.attempts == 0
    assert second.stopping_reason == "attempts"
