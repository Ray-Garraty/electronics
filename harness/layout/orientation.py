"""Automatic orientation search for symmetric two-pin passives.

Freerouting routes with the footprint orientation fixed and never rotates a
part; KiCad has no auto-orient either. For a symmetric two-pin passive (0603 /
0805 resistor or capacitor) a 180 deg flip is electrically a no-op but swaps
which end each net approaches, which changes routing and the resulting via
count. This module automates the manual flip search:

* only two-pin ``R``/``C`` parts with two distinct non-empty nets are candidates;
* the flip keeps the same axis (0<->180 or 90<->270), never a 90 deg re-orient;
* a flip is accepted only when the fully routed board is DRC/invariant clean and
  the via count strictly improves (tie-break: fewer B.Cu tracks);
* the search is a deterministic coordinate descent over a route/runtime budget;
* it never promotes a board and never accepts an unclean candidate.

The routing step is injected as a callback, so the search logic is testable
without KiCad or freerouting. The board adapters at the bottom need ``pcbnew``.
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from harness.layout.single_layer import AttemptConfig, AttemptResult, run_attempt
from harness.layout.tools import load_board, save_board

PASSIVE_PREFIXES = frozenset({"R", "C"})


class OrientationError(Exception):
    """The orientation search cannot start or cannot evaluate a candidate."""


@dataclass(frozen=True)
class Part:
    ref: str
    rotation: float
    pad_nets: tuple[str, ...]


@dataclass(frozen=True)
class RouteScore:
    vias: int
    tracks_on_bcu: int
    clean: bool
    board: Path | None = None


@dataclass(frozen=True)
class Budget:
    max_routes: int
    max_runtime_s: float


@dataclass(frozen=True)
class Decision:
    ref: str
    from_rotation: float
    to_rotation: float
    accepted: bool
    vias: int
    clean: bool


@dataclass(frozen=True)
class OrientationResult:
    baseline_vias: int
    best_vias: int
    rotations: dict[str, float]
    decisions: tuple[Decision, ...]
    routes_used: int
    stopping_reason: str
    best_board: Path | None = field(default=None)


RouteFn = Callable[[dict[str, float], str], RouteScore]


def is_flippable(part: Part) -> bool:
    if not part.ref or part.ref[0].upper() not in PASSIVE_PREFIXES:
        return False
    if len(part.pad_nets) != 2:
        return False
    first, second = part.pad_nets
    return bool(first) and bool(second) and first != second


def flippables(parts: Iterable[Part]) -> tuple[Part, ...]:
    return tuple(sorted((part for part in parts if is_flippable(part)), key=lambda p: p.ref))


def alternate_rotation(rotation: float) -> float:
    return (rotation + 180.0) % 360.0


def _safe_label(label: str) -> str:
    return "".join(char if char.isalnum() or char in "-_." else "_" for char in label)


def coordinate_descent(
    parts: tuple[Part, ...],
    baseline: dict[str, float],
    baseline_score: RouteScore,
    route: RouteFn,
    budget: Budget,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> OrientationResult:
    """Greedy flips in deterministic ref order until no improvement or budget out."""
    if budget.max_routes < 0 or budget.max_runtime_s <= 0:
        raise OrientationError("orientation budget must be non-negative")
    start = clock()
    best = dict(baseline)
    best_vias = baseline_score.vias
    best_bcu = baseline_score.tracks_on_bcu
    best_board = baseline_score.board
    decisions: list[Decision] = []
    routes = 0
    stopping = "exhausted"
    improved = True
    while improved:
        improved = False
        for part in parts:
            if routes >= budget.max_routes:
                stopping = "routes"
                return _finish(
                    baseline_score, best, best_vias, best_board, decisions, routes, stopping
                )
            if clock() - start >= budget.max_runtime_s:
                stopping = "runtime"
                return _finish(
                    baseline_score, best, best_vias, best_board, decisions, routes, stopping
                )
            target = alternate_rotation(best[part.ref])
            trial = dict(best)
            trial[part.ref] = target
            score = route(trial, f"{part.ref}_{target:g}")
            routes += 1
            accepted = score.clean and (
                score.vias < best_vias
                or (score.vias == best_vias and score.tracks_on_bcu < best_bcu)
            )
            decisions.append(
                Decision(part.ref, best[part.ref], target, accepted, score.vias, score.clean)
            )
            if accepted:
                best = trial
                best_vias = score.vias
                best_bcu = score.tracks_on_bcu
                best_board = score.board
                improved = True
    return _finish(baseline_score, best, best_vias, best_board, decisions, routes, stopping)


def _finish(
    baseline_score: RouteScore,
    best: dict[str, float],
    best_vias: int,
    best_board: Path | None,
    decisions: list[Decision],
    routes: int,
    stopping: str,
) -> OrientationResult:
    return OrientationResult(
        baseline_vias=baseline_score.vias,
        best_vias=best_vias,
        rotations=best,
        decisions=tuple(decisions),
        routes_used=routes,
        stopping_reason=stopping,
        best_board=best_board,
    )


def parts_from_board(board_path: Path) -> tuple[Part, ...]:
    board = load_board(board_path)
    return tuple(
        Part(
            ref=footprint.GetReference(),
            rotation=float(footprint.GetOrientationDegrees()),
            pad_nets=tuple(pad.GetNetname() for pad in footprint.Pads()),
        )
        for footprint in board.GetFootprints()
    )


def apply_rotations(board_path: Path, rotations: dict[str, float], output_path: Path) -> Path:
    board = load_board(board_path)
    for ref, rotation in rotations.items():
        footprint = board.FindFootprintByReference(ref)
        if footprint is None:
            raise OrientationError(f"board has no footprint '{ref}'")
        footprint.SetOrientationDegrees(rotation)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    save_board(board, output_path)
    return output_path


def make_route_fn(
    board_root: Path,
    source_board: Path,
    work_root: Path,
    config: AttemptConfig,
    *,
    runner: Callable[..., AttemptResult] = run_attempt,
    repo_root: Path | None = None,
) -> RouteFn:
    """Return a route callback that applies rotations, routes and scores the board."""
    projects = sorted((board_root / "design").glob("*.kicad_pro"))
    if len(projects) != 1:
        raise OrientationError(
            f"{board_root / 'design'} must contain exactly one .kicad_pro for routing"
        )
    project = projects[0]

    def route(rotations: dict[str, float], label: str) -> RouteScore:
        work = work_root / _safe_label(label)
        board = work / "candidate.kicad_pcb"
        apply_rotations(source_board, rotations, board)
        shutil.copy2(project, work / "candidate.kicad_pro")
        result = runner(board_root, board, work / "route", config, repo_root=repo_root)
        return RouteScore(
            vias=result.vias,
            tracks_on_bcu=result.tracks_on_bcu,
            clean=result.clean,
            board=result.board,
        )

    return route


def optimize_board(
    board_root: Path,
    source_board: Path,
    work_root: Path,
    config: AttemptConfig,
    budget: Budget,
    *,
    runner: Callable[..., AttemptResult] = run_attempt,
    repo_root: Path | None = None,
) -> OrientationResult:
    """Route the baseline, then run the flip search from it."""
    parts = flippables(parts_from_board(source_board))
    rotations = {part.ref: part.rotation for part in parts}
    route = make_route_fn(
        board_root, source_board, work_root, config, runner=runner, repo_root=repo_root
    )
    baseline = route(dict(rotations), "baseline")
    if not baseline.clean:
        raise OrientationError(
            "baseline board is not clean; fix routing before searching orientations"
        )
    return coordinate_descent(parts, rotations, baseline, route, budget)


__all__ = [
    "Budget",
    "Decision",
    "OrientationError",
    "OrientationResult",
    "Part",
    "RouteScore",
    "alternate_rotation",
    "apply_rotations",
    "coordinate_descent",
    "flippables",
    "is_flippable",
    "make_route_fn",
    "optimize_board",
    "parts_from_board",
]
