from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from harness.layout.optimize import OptimizeResult, optimize_board
from harness.layout.route import RouteResult, drc_counts, route_board
from harness.layout.single_layer import widen_tracks
from harness.layout.topology import snap_dangling_ends
from harness.layout.verdict import VerdictError, evaluate_verdict


@dataclass(frozen=True)
class OptimizerSummary:
    accepted: int
    vias: int
    length_mm: float


@dataclass(frozen=True)
class RouteWorkflowResult:
    routed: Path
    unrouted: int
    violations: int
    drc_errors: int
    drc_warnings: int
    unconnected: int
    optimizer: OptimizerSummary | None = None


def _optimizer_summary(result: OptimizeResult) -> OptimizerSummary:
    return OptimizerSummary(
        accepted=result.accepted,
        vias=result.after.vias,
        length_mm=result.after.length_mm,
    )


def route_layout_board(
    board: Path,
    board_root: Path,
    work: Path,
    *,
    passes: int,
    output_path: Path,
    machine_min_width: float,
    optimize: bool,
    optimize_budget: int,
    cache: bool = True,
    repo_root: Path | None = None,
) -> RouteWorkflowResult:
    route: RouteResult = route_board(
        board,
        board_root,
        work,
        passes=passes,
        output_path=output_path,
        cache=cache,
    )
    widen_tracks(output_path, machine_min_width)
    snap_dangling_ends(output_path, output_path)
    summary: OptimizerSummary | None = None
    if optimize:
        root = repo_root if repo_root is not None else board_root.parent.parent

        def verify(candidate: Path) -> bool:
            try:
                return evaluate_verdict(
                    root,
                    board_root,
                    candidate,
                    allow_bcu=True,
                    allow_vias=True,
                ).clean
            except VerdictError:
                return False

        optimized = optimize_board(
            output_path,
            output_path,
            verify=verify,
            budget=optimize_budget,
        )
        summary = _optimizer_summary(optimized)
    errors, warnings, unconnected = drc_counts(output_path, board_root, work)
    return RouteWorkflowResult(
        routed=output_path,
        unrouted=route.unrouted,
        violations=route.violations,
        drc_errors=errors,
        drc_warnings=warnings,
        unconnected=unconnected,
        optimizer=summary,
    )


__all__ = [
    "OptimizerSummary",
    "RouteWorkflowResult",
    "route_layout_board",
]
