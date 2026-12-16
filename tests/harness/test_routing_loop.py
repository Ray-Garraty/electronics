from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pytest

import harness.layout.loop as loop_module
from harness.gates.pcb import Pcb
from harness.layout.loop import LoopError, run_loop
from harness.layout.placement import Candidate
from harness.layout.preflight import (
    PreflightFinding,
    PreflightReport,
    check_routing_preflight,
)
from harness.layout.single_layer import AttemptConfig, AttemptResult
from harness.layout.tie import TieError
from harness.schemas.manifest import ROUTING_LOOP_SUMMARY_SCHEMA, validation_errors

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"


@pytest.fixture(autouse=True)
def _passing_preflight(monkeypatch: pytest.MonkeyPatch) -> None:
    report = check_routing_preflight(
        Pcb(footprints=(), segments=(), vias=(), zones=(), outline=()),
        min_width_mm=0.2,
        min_clearance_mm=0.14,
    )
    monkeypatch.setattr(loop_module, "preflight_board", lambda _root: report)


PLACEMENT = """schema_version: 1
board_size_mm: [20, 20]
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


def _workspace(tmp_path: Path, placement: str = PLACEMENT) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    (root / BOARD / "design" / "placement.yaml").write_text(placement, encoding="utf-8")
    return root


def _placement(
    max_variants: int,
    attempts: int,
    max_attempts: int | None = None,
    escalation: bool = False,
) -> str:
    budget = "" if max_attempts is None else f"  max_attempts: {max_attempts}\n"
    escalation_block = (
        "escalation:\n"
        "  max_runtime_s: 300\n"
        "  max_attempts: 3\n"
        "  passes: [5]\n"
        "  selections: [sequential]\n"
        "  report_vias_above: 1\n"
        if escalation
        else ""
    )
    return (
        "schema_version: 1\n"
        "board_size_mm: [20, 20]\n"
        "edge_clearance_mm: 0.5\n"
        "courtyard_clearance_mm: 0.2\n"
        "grid_mm: 1.0\n"
        "hard_rules: []\n"
        "anchors:\n"
        "  J1: {edge: left, position: 0.5}\n"
        "  U1: {edge: right, position: 0.5}\n"
        "  R4: {edge: left, position: 0.8}\n"
        "mounting_holes:\n"
        "  radius_mm: 1.0\n"
        "  positions: []\n"
        "zones:\n"
        "  all: [0.0, 0.0, 20.0, 20.0]\n"
        "groups: {}\n"
        "loop:\n"
        f"  max_variants: {max_variants}\n"
        f"  attempts_per_variant: {attempts}\n"
        "  passes: [5]\n"
        "  selections: [sequential]\n"
        "  max_runtime_s: 300\n"
        f"{budget}"
        "  threads: 1\n"
        "  seed_base: 0\n"
        f"{escalation_block}"
    )


def _variant(board_root: Path, board_path: Path, count: int, seed_base: int) -> list[Candidate]:
    return [Candidate(name="v0", seed=seed_base, moves={}, hpwl=0.0, crossings=0)]


def _result(
    work_dir: Path,
    source: Path,
    config: AttemptConfig,
    clean: bool,
    *,
    vias: int = 0,
    tracks_on_bcu: int = 0,
    track_length_mm: float = 0.0,
    bends: int = 0,
) -> AttemptResult:
    work_dir.mkdir(parents=True, exist_ok=True)
    board = work_dir / "routed.kicad_pcb"
    shutil.copy2(source, board)
    return AttemptResult(
        config=config,
        unconnected=0 if clean else 3,
        errors=(),
        warnings=(),
        track_width=0,
        tracks_on_bcu=tracks_on_bcu,
        vias=vias,
        clean=clean,
        dsn=work_dir / "board_single.dsn",
        ses=work_dir / "board.ses",
        log=work_dir / "freerouting.log",
        board=board,
        track_length_mm=track_length_mm,
        bends=bends,
    )


def _parallel_runner(
    board_root: Path, source: Path, work: Path, config: AttemptConfig
) -> AttemptResult:
    attempt = int(work.name.rsplit("_", 1)[1])
    time.sleep(0.05)
    return _result(work, source, config, clean=attempt == 1)


def _variant_vias_runner(
    board_root: Path, source: Path, work: Path, config: AttemptConfig
) -> AttemptResult:
    vias = 5 if work.parent.name == "v0" else 2
    return _result(work, source, config, clean=True, vias=vias, track_length_mm=10.0)


def _tie_failing_runner(
    board_root: Path, source: Path, work: Path, config: AttemptConfig
) -> AttemptResult:
    attempt = int(work.name.rsplit("_", 1)[1])
    if attempt == 0:
        raise TieError("no legal tie point")
    return _result(work, source, config, clean=True)


def _bends_runner(
    board_root: Path, source: Path, work: Path, config: AttemptConfig
) -> AttemptResult:
    attempt = int(work.name.rsplit("_", 1)[1])
    return _result(
        work,
        source,
        config,
        clean=True,
        vias=1,
        track_length_mm=10.0,
        bends=9 if attempt == 0 else 4,
    )


def test_loop_selects_best_clean_after_budget(tmp_path: Path) -> None:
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
    assert summary.attempts == 2
    assert summary.variants_tried == 1
    assert summary.clean_board is not None and summary.clean_board.is_file()
    assert len(calls) == 2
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
    assert second.best is not None


def test_outer_loop_retries_next_variant(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=2, attempts=1))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    seen: list[str] = []

    def variants(board_root: Path, board_path: Path, count: int, seed_base: int) -> list[Candidate]:
        return [
            Candidate(name=f"v{index}", seed=index, moves={}, hpwl=0.0, crossings=0)
            for index in range(2)
        ]

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        seen.append(work.parent.name)
        return _result(work, source, config, clean=work.parent.name == "v1")

    summary = run_loop(
        board_root, board, tmp_path / "run", variant_source=variants, attempt_runner=runner
    )
    assert summary.clean is True
    assert summary.variants_tried == 2
    assert summary.attempts == 2
    assert seen == ["v0", "v1"]


def test_no_fallback_on_exhaustion(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=1, attempts=2))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        return _result(work, source, config, clean=False)

    summary = run_loop(
        board_root, board, tmp_path / "run", variant_source=_variant, attempt_runner=runner
    )
    assert summary.clean is False
    assert summary.clean_board is None
    assert summary.stopping_reason == "attempts"
    assert summary.best is not None


def test_max_attempts_budget_stops_outer_loop(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=5, attempts=5, max_attempts=1))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    calls: list[int] = []

    def variants(board_root: Path, board_path: Path, count: int, seed_base: int) -> list[Candidate]:
        return [
            Candidate(name=f"v{index}", seed=index, moves={}, hpwl=0.0, crossings=0)
            for index in range(5)
        ]

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        calls.append(1)
        return _result(work, source, config, clean=False)

    summary = run_loop(
        board_root, board, tmp_path / "run", variant_source=variants, attempt_runner=runner
    )
    assert summary.attempts == 1
    assert len(calls) == 1
    assert summary.stopping_reason == "attempts"


def test_escalation_promotes_clean_two_sided_candidate(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=1, attempts=1, escalation=True))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    allow_flags: list[bool] = []

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        allow_flags.append(config.allow_bcu)
        if config.allow_bcu:
            return _result(work, source, config, clean=True, vias=1, tracks_on_bcu=1)
        return _result(work, source, config, clean=False)

    summary = run_loop(
        board_root, board, tmp_path / "run", variant_source=_variant, attempt_runner=runner
    )
    assert summary.clean is True
    assert summary.stopping_reason == "escalated_clean"
    assert summary.escalated is True
    assert summary.escalation_attempts == 1
    assert summary.attempts == 2
    assert summary.clean_board is not None and summary.clean_board.is_file()
    assert allow_flags == [False, True]
    escalation = json.loads(
        (tmp_path / "run" / "escalation" / "summary.json").read_text(encoding="utf-8")
    )
    assert escalation["clean"] is True
    assert escalation["via_warning"] is None
    _assert_summary_schema(tmp_path / "run" / "summary.json")


def test_escalation_minimizes_via_count(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=1, attempts=1, escalation=True))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    plan = [(3, 3), (2, 2), (4, 4)]
    index = 0

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        nonlocal index
        if config.allow_bcu:
            vias, tracks = plan[index]
            index += 1
            return _result(work, source, config, clean=True, vias=vias, tracks_on_bcu=tracks)
        return _result(work, source, config, clean=False)

    summary = run_loop(
        board_root, board, tmp_path / "run", variant_source=_variant, attempt_runner=runner
    )
    assert summary.clean is True
    assert summary.escalation_attempts == 3
    assert summary.best is not None
    assert summary.best["vias"] == 2
    _assert_summary_schema(tmp_path / "run" / "summary.json")


def test_escalation_stops_without_clean(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=1, attempts=1, escalation=True))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        return _result(
            work,
            source,
            config,
            clean=False,
            vias=2 if config.allow_bcu else 0,
            tracks_on_bcu=2 if config.allow_bcu else 0,
        )

    summary = run_loop(
        board_root, board, tmp_path / "run", variant_source=_variant, attempt_runner=runner
    )
    assert summary.clean is False
    assert summary.escalated is True
    assert summary.escalation_attempts == 3
    assert summary.stopping_reason == "escalation_attempts"
    assert summary.clean_board is None
    _assert_summary_schema(tmp_path / "run" / "summary.json")


def test_escalation_reports_via_threshold(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=1, attempts=1, escalation=True))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        if config.allow_bcu:
            return _result(work, source, config, clean=True, vias=5, tracks_on_bcu=5)
        return _result(work, source, config, clean=False)

    run_loop(board_root, board, tmp_path / "run", variant_source=_variant, attempt_runner=runner)
    escalation = json.loads(
        (tmp_path / "run" / "escalation" / "summary.json").read_text(encoding="utf-8")
    )
    assert escalation["via_warning"] is not None
    assert "5 vias" in escalation["via_warning"]


def test_loop_is_deterministic_and_writes_evidence(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=2, attempts=2))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    run_dir = tmp_path / "run"

    def variants(board_root: Path, board_path: Path, count: int, seed_base: int) -> list[Candidate]:
        return [
            Candidate(name=f"v{index}", seed=index, moves={}, hpwl=1.0, crossings=0)
            for index in range(2)
        ]

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        return _result(work, source, config, clean=False)

    first = run_loop(board_root, board, run_dir, variant_source=variants, attempt_runner=runner)
    first_ledger = (run_dir / "attempts.jsonl").read_text(encoding="utf-8")
    second = run_loop(board_root, board, run_dir, variant_source=variants, attempt_runner=runner)
    second_ledger = (run_dir / "attempts.jsonl").read_text(encoding="utf-8")
    assert first_ledger == second_ledger
    assert first.attempts == second.attempts
    assert first.stopping_reason == second.stopping_reason
    for name in (
        "summary.json",
        "attempts.jsonl",
        "variants.json",
        "candidates.json",
        "placement_report.json",
        "preflight.json",
    ):
        assert (run_dir / name).is_file()
    assert isinstance(json.loads((run_dir / "candidates.json").read_text()), dict)
    assert isinstance(json.loads((run_dir / "placement_report.json").read_text()), list)


def test_preflight_failure_stops_before_routing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _workspace(tmp_path)
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    run_dir = tmp_path / "run"
    finding = PreflightFinding(
        reference="U1",
        pads=("1", "2"),
        nets=("A", "B"),
        pitch_mm=0.5,
        required_mm=0.685,
        message="U1 pads 1/2 sit 0.500 mm apart",
    )
    failing = PreflightReport(
        min_width_mm=0.4,
        min_clearance_mm=0.142,
        required_pitch_mm=0.685,
        checked_footprints=1,
        findings=(finding,),
    )
    monkeypatch.setattr(loop_module, "preflight_board", lambda _root: failing)

    called = False

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        nonlocal called
        called = True
        return _result(work, source, config, clean=True)

    with pytest.raises(LoopError, match="routing preflight failed"):
        run_loop(board_root, board, run_dir, variant_source=_variant, attempt_runner=runner)
    assert called is False
    document = json.loads((run_dir / "preflight.json").read_text(encoding="utf-8"))
    assert document["passed"] is False
    assert document["findings"][0]["reference"] == "U1"


def test_variants_are_tried_by_crossings(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=3, attempts=1))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    seen: list[str] = []

    def variants(board_root: Path, board_path: Path, count: int, seed_base: int) -> list[Candidate]:
        return [
            Candidate(name="v0", seed=0, moves={}, hpwl=1.0, crossings=5),
            Candidate(name="v1", seed=1, moves={}, hpwl=1.0, crossings=0),
            Candidate(name="v2", seed=2, moves={}, hpwl=1.0, crossings=2),
        ]

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        seen.append(work.parent.name)
        return _result(work, source, config, clean=False)

    run_loop(board_root, board, tmp_path / "run", variant_source=variants, attempt_runner=runner)
    assert seen == ["v1", "v2", "v0"]


def test_record_persists_length_and_routing_source(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    run_dir = tmp_path / "run"

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        return _result(work, source, config, clean=False, track_length_mm=12.5)

    run_loop(board_root, board, run_dir, variant_source=_variant, attempt_runner=runner)
    records = [
        json.loads(line)
        for line in (run_dir / "attempts.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert records
    assert records[0]["track_length_mm"] == 12.5
    assert Path(records[0]["routing_source"]).is_file()


def test_resume_rejects_changed_engine_hash(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    run_dir = tmp_path / "run"

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        return _result(work, source, config, clean=False)

    run_loop(board_root, board, run_dir, variant_source=_variant, attempt_runner=runner)
    ledger = run_dir / "attempts.jsonl"
    records = [
        json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    for record in records:
        record["config_sha256"] = "0" * 64
    ledger.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")

    with pytest.raises(LoopError, match="config hash"):
        run_loop(
            board_root,
            board,
            run_dir,
            variant_source=_variant,
            attempt_runner=runner,
            resume=True,
        )


def test_resume_uses_recorded_routing_source(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=1, attempts=1, escalation=True))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    run_dir = tmp_path / "run"

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        return _result(work, source, config, clean=False)

    run_loop(board_root, board, run_dir, variant_source=_variant, attempt_runner=runner)
    ledger = run_dir / "attempts.jsonl"
    records = [
        json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    original = Path(records[0]["routing_source"])
    custom = original.parent / "custom_source.kicad_pcb"
    shutil.copy2(original, custom)
    records[0]["routing_source"] = str(custom)
    ledger.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")

    seen: list[Path] = []

    def escalation_runner(
        board_root: Path, source: Path, work: Path, config: AttemptConfig
    ) -> AttemptResult:
        seen.append(source)
        return _result(work, source, config, clean=False)

    run_loop(
        board_root,
        board,
        run_dir,
        variant_source=_variant,
        attempt_runner=escalation_runner,
        resume=True,
    )
    assert seen
    assert seen[0] == custom


def test_parallel_loop_matches_sequential_selection(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    (board_root / "design" / "placement.yaml").write_text(
        _placement(max_variants=1, attempts=2), encoding="utf-8"
    )
    sequential = run_loop(
        board_root,
        board,
        tmp_path / "sequential",
        variant_source=_variant,
        attempt_runner=_parallel_runner,
        workers=1,
    )
    parallel = run_loop(
        board_root,
        board,
        tmp_path / "parallel",
        variant_source=_variant,
        attempt_runner=_parallel_runner,
        workers=2,
    )
    assert sequential.clean is True and parallel.clean is True
    assert sequential.best is not None and parallel.best is not None
    assert sequential.best["attempt"] == parallel.best["attempt"] == 1
    sequential_lines = (sequential.run_dir / "attempts.jsonl").read_text().splitlines()
    parallel_lines = (parallel.run_dir / "attempts.jsonl").read_text().splitlines()
    assert [
        (json.loads(line)["variant"], json.loads(line)["attempt"]) for line in sequential_lines
    ] == [(json.loads(line)["variant"], json.loads(line)["attempt"]) for line in parallel_lines]


def test_parallel_selection_is_worker_independent(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=2, attempts=1))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"

    def variants(board_root: Path, board_path: Path, count: int, seed_base: int) -> list[Candidate]:
        return [
            Candidate(name=f"v{index}", seed=index, moves={}, hpwl=0.0, crossings=0)
            for index in range(2)
        ]

    sequential = run_loop(
        board_root,
        board,
        tmp_path / "sequential",
        variant_source=variants,
        attempt_runner=_variant_vias_runner,
        workers=1,
    )
    parallel = run_loop(
        board_root,
        board,
        tmp_path / "parallel",
        variant_source=variants,
        attempt_runner=_variant_vias_runner,
        workers=2,
    )
    assert sequential.best is not None and parallel.best is not None
    assert sequential.best["variant"] == parallel.best["variant"] == "v1"
    assert sequential.best["vias"] == parallel.best["vias"] == 2
    sequential_lines = (sequential.run_dir / "attempts.jsonl").read_text().splitlines()
    parallel_lines = (parallel.run_dir / "attempts.jsonl").read_text().splitlines()
    assert [
        (json.loads(line)["variant"], json.loads(line)["attempt"]) for line in sequential_lines
    ] == [(json.loads(line)["variant"], json.loads(line)["attempt"]) for line in parallel_lines]


def test_resume_returns_previously_selected_clean_candidate(tmp_path: Path) -> None:
    root = _workspace(tmp_path, _placement(max_variants=1, attempts=1))
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    run_dir = tmp_path / "run"

    def runner(board_root: Path, source: Path, work: Path, config: AttemptConfig) -> AttemptResult:
        return _result(work, source, config, clean=True, vias=2, track_length_mm=10.0)

    first = run_loop(board_root, board, run_dir, variant_source=_variant, attempt_runner=runner)
    assert first.clean is True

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
    assert second.clean is True
    assert second.attempts == 0
    assert second.best is not None and first.best is not None
    assert second.best["variant"] == first.best["variant"]
    assert second.clean_board is not None and second.clean_board.is_file()


def test_parallel_loop_isolates_tie_failure(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    (board_root / "design" / "placement.yaml").write_text(
        _placement(max_variants=1, attempts=2), encoding="utf-8"
    )
    summary = run_loop(
        board_root,
        board,
        tmp_path / "parallel",
        variant_source=_variant,
        attempt_runner=_tie_failing_runner,
        workers=2,
    )
    assert summary.clean is True
    failures = json.loads((summary.run_dir / "tie_failures.json").read_text())
    assert failures[0]["attempt"] == 0


def test_bends_objective_selects_the_smoother_candidate(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board_root = root / BOARD
    board = board_root / "design" / "board.kicad_pcb"
    (board_root / "design" / "placement.yaml").write_text(
        _placement(max_variants=1, attempts=2), encoding="utf-8"
    )
    default = run_loop(
        board_root,
        board,
        tmp_path / "default",
        variant_source=_variant,
        attempt_runner=_bends_runner,
        workers=2,
    )
    bent = run_loop(
        board_root,
        board,
        tmp_path / "bent",
        variant_source=_variant,
        attempt_runner=_bends_runner,
        workers=2,
        objective="vias_then_length_then_bends",
    )
    assert default.best is not None and bent.best is not None
    assert default.best["attempt"] == 0
    assert bent.best["attempt"] == 1
