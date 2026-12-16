from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

import harness.layout.route_workflow as workflow
from harness.layout.metrics import RoutingMetrics
from harness.layout.optimize import OptimizeResult
from harness.layout.route import RouteResult
from harness.layout.verdict import AttemptVerdict, VerdictItem


def _route_result(output: Path) -> RouteResult:
    return RouteResult(
        board_path=output,
        log_path=output.parent / "freerouting.log",
        passes=13,
        unrouted=3,
        violations=1,
    )


def _metrics() -> RoutingMetrics:
    return RoutingMetrics(
        length_mm=12.5,
        vias=2,
        bends=1,
        cycles=0,
        reversals=0,
        detour_ratio=1.0,
    )


def test_route_layout_board_runs_the_ordered_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    board = tmp_path / "board.kicad_pcb"
    board_root = tmp_path / "boards" / "demo"
    work = board_root / "design" / "reports" / "layout_route"
    output = work / "routed.kicad_pcb"

    def fake_route(
        board_path: Path,
        base_root: Path,
        work_dir: Path,
        *,
        passes: int,
        output_path: Path,
        cache: bool,
    ) -> RouteResult:
        calls.append("route")
        assert (board_path, base_root, work_dir) == (board, board_root, work)
        assert (passes, output_path, cache) == (13, output, False)
        return _route_result(output_path)

    def fake_widen(path: Path, min_width: float) -> int:
        calls.append("widen")
        assert (path, min_width) == (output, 0.35)
        return 2

    def fake_snap(source: Path, target: Path) -> int:
        calls.append("snap")
        assert (source, target) == (output, output)
        return 4

    def fake_evaluate(
        repo_root: Path,
        base_root: Path,
        candidate: Path,
        *,
        allow_bcu: bool,
        allow_vias: bool,
    ) -> AttemptVerdict:
        calls.append("verify")
        assert (repo_root, base_root, candidate) == (tmp_path, board_root, output)
        assert (allow_bcu, allow_vias) == (True, True)
        return AttemptVerdict(items=(VerdictItem("DRC", True, "clean"),))

    def fake_optimize(
        path: Path,
        target: Path,
        *,
        verify: Callable[[Path], bool],
        budget: int,
    ) -> OptimizeResult:
        calls.append("optimize")
        assert (path, target, budget) == (output, output, 9)
        assert verify(output) is True
        return OptimizeResult(
            board_path=target,
            accepted=1,
            rejected=2,
            before=_metrics(),
            after=_metrics(),
        )

    def fake_drc(path: Path, base_root: Path, work_dir: Path) -> tuple[int, int, int]:
        calls.append("drc")
        assert (path, base_root, work_dir) == (output, board_root, work)
        return 5, 6, 7

    monkeypatch.setattr(workflow, "route_board", fake_route)
    monkeypatch.setattr(workflow, "widen_tracks", fake_widen)
    monkeypatch.setattr(workflow, "snap_dangling_ends", fake_snap)
    monkeypatch.setattr(workflow, "evaluate_verdict", fake_evaluate)
    monkeypatch.setattr(workflow, "optimize_board", fake_optimize)
    monkeypatch.setattr(workflow, "drc_counts", fake_drc)

    result = workflow.route_layout_board(
        board,
        board_root,
        work,
        passes=13,
        output_path=output,
        machine_min_width=0.35,
        optimize=True,
        optimize_budget=9,
        cache=False,
        repo_root=tmp_path,
    )

    assert calls == ["route", "widen", "snap", "optimize", "verify", "drc"]
    assert result == workflow.RouteWorkflowResult(
        routed=output,
        unrouted=3,
        violations=1,
        drc_errors=5,
        drc_warnings=6,
        unconnected=7,
        optimizer=workflow.OptimizerSummary(accepted=1, vias=2, length_mm=12.5),
    )


def test_route_layout_board_skips_the_optimizer_when_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    board = tmp_path / "board.kicad_pcb"
    board_root = tmp_path / "boards" / "demo"
    work = board_root / "design" / "reports" / "layout_route"
    output = work / "routed.kicad_pcb"

    def fake_route(
        board_path: Path,
        base_root: Path,
        work_dir: Path,
        *,
        passes: int,
        output_path: Path,
        cache: bool,
    ) -> RouteResult:
        calls.append("route")
        return _route_result(output_path)

    def fake_widen(path: Path, min_width: float) -> int:
        calls.append("widen")
        return 0

    def fake_snap(source: Path, target: Path) -> int:
        calls.append("snap")
        return 0

    def fake_optimize(
        path: Path,
        target: Path,
        *,
        verify: Callable[[Path], bool],
        budget: int,
    ) -> OptimizeResult:
        raise AssertionError("optimizer must not run")

    def fake_drc(path: Path, base_root: Path, work_dir: Path) -> tuple[int, int, int]:
        calls.append("drc")
        return 0, 0, 0

    monkeypatch.setattr(workflow, "route_board", fake_route)
    monkeypatch.setattr(workflow, "widen_tracks", fake_widen)
    monkeypatch.setattr(workflow, "snap_dangling_ends", fake_snap)
    monkeypatch.setattr(workflow, "optimize_board", fake_optimize)
    monkeypatch.setattr(workflow, "drc_counts", fake_drc)

    result = workflow.route_layout_board(
        board,
        board_root,
        work,
        passes=1,
        output_path=output,
        machine_min_width=0.2,
        optimize=False,
        optimize_budget=1,
    )

    assert calls == ["route", "widen", "snap", "drc"]
    assert result.optimizer is None
    assert (result.unrouted, result.violations, result.drc_errors, result.unconnected) == (
        3,
        1,
        0,
        0,
    )
