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

import itertools
import multiprocessing
import shutil
import time
from collections.abc import Callable, Iterable
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path

from harness.layout.board import strip_routing
from harness.layout.scoring import DEFAULT_OBJECTIVE, RouteMetrics, route_key
from harness.layout.single_layer import AttemptConfig, AttemptResult, run_attempt
from harness.layout.tools import load_board, save_board

PASSIVE_PREFIXES = frozenset({"R", "C"})
OBJECTIVES = ("vias_then_length", "length_then_vias")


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
    length_mm: float = 0.0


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


@dataclass(frozen=True)
class OrientationCandidate:
    label: str
    rotations: dict[str, float]
    score: RouteScore


@dataclass(frozen=True)
class ExhaustiveResult:
    candidates: tuple[OrientationCandidate, ...]
    best: OrientationCandidate | None
    routes_used: int
    stopping_reason: str


@dataclass(frozen=True)
class RouteContext:
    board_root: Path
    base: Path
    project: Path
    work_root: Path
    config: AttemptConfig
    repo_root: Path | None = None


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


def enumerate_rotations(base: float, step_deg: float) -> tuple[float, ...]:
    """Absolute angles for one part, starting at its current rotation."""
    if step_deg <= 0:
        raise OrientationError("orientation step must be positive")
    count = round(360.0 / step_deg)
    if count < 1 or abs(360.0 / step_deg - count) > 1e-9:
        raise OrientationError("orientation step must divide 360 exactly")
    return tuple((base + index * step_deg) % 360.0 for index in range(count))


def score_key(score: RouteScore, objective: str) -> tuple[float, ...]:
    """Lexicographic selection key; every clean candidate beats every unclean one."""
    if objective not in OBJECTIVES:
        raise OrientationError(f"unknown objective '{objective}'")
    return route_key(
        RouteMetrics(
            clean=score.clean,
            unconnected=0,
            violations=0,
            track_width=0,
            sub_width=0,
            vias=score.vias,
            track_length_mm=score.length_mm,
            tracks_on_bcu=score.tracks_on_bcu,
        ),
        objective,
    )


def exhaustive_search(
    parts: tuple[Part, ...],
    route: RouteFn,
    budget: Budget,
    *,
    step_deg: float = 90.0,
    objective: str = "vias_then_length",
    clock: Callable[[], float] = time.monotonic,
) -> ExhaustiveResult:
    """Route every absolute orientation combination and keep the best clean one."""
    if not parts:
        raise OrientationError("orientation search needs at least one part")
    if objective not in OBJECTIVES:
        raise OrientationError(f"unknown objective '{objective}'")
    if budget.max_routes < 0 or budget.max_runtime_s <= 0:
        raise OrientationError("orientation budget must be non-negative")
    combinations = _combinations(parts, step_deg)
    total = len(combinations)
    start = clock()
    candidates: list[OrientationCandidate] = []
    best: OrientationCandidate | None = None
    best_key: tuple[float, ...] | None = None
    routes = 0
    stopping = "exhausted"
    for rotations, label in combinations:
        if routes >= budget.max_routes:
            stopping = "routes"
            break
        if clock() - start >= budget.max_runtime_s:
            stopping = "runtime"
            break
        score = route(dict(rotations), label)
        candidate = OrientationCandidate(label=label, rotations=rotations, score=score)
        candidates.append(candidate)
        routes += 1
        key = score_key(score, objective)
        if score.clean and (best_key is None or key < best_key):
            best = candidate
            best_key = key
    if best is None and routes >= total:
        stopping = "no_clean"
    return ExhaustiveResult(
        candidates=tuple(candidates),
        best=best,
        routes_used=routes,
        stopping_reason=stopping,
    )


def _combinations(
    parts: tuple[Part, ...], step_deg: float
) -> tuple[tuple[dict[str, float], str], ...]:
    axes = [enumerate_rotations(part.rotation, step_deg) for part in parts]
    combinations: list[tuple[dict[str, float], str]] = []
    for combination in itertools.product(*axes):
        rotations = {part.ref: angle for part, angle in zip(parts, combination, strict=True)}
        label = "__".join(
            f"{part.ref}_{angle:g}" for part, angle in zip(parts, combination, strict=True)
        )
        combinations.append((rotations, label))
    return tuple(combinations)


def _routing_context(board_root: Path, source_board: Path, work_root: Path) -> tuple[Path, Path]:
    projects = sorted((board_root / "design").glob("*.kicad_pro"))
    if len(projects) != 1:
        raise OrientationError(
            f"{board_root / 'design'} must contain exactly one .kicad_pro for routing"
        )
    base = work_root / "unrouted_base.kicad_pcb"
    strip_routing(source_board, base)
    return projects[0], base


def _route_from_context(
    context: RouteContext, rotations: dict[str, float], label: str
) -> RouteScore:
    work = context.work_root / _safe_label(label)
    board = work / "candidate.kicad_pcb"
    apply_rotations(context.base, rotations, board)
    shutil.copy2(context.project, work / "candidate.kicad_pro")
    result = run_attempt(
        context.board_root, board, work / "route", context.config, repo_root=context.repo_root
    )
    return RouteScore(
        vias=result.vias,
        tracks_on_bcu=result.tracks_on_bcu,
        clean=result.clean,
        board=result.board,
        length_mm=result.track_length_mm,
    )


def _prefer(
    index: int,
    key: tuple[float, ...],
    best_index: int | None,
    best_key: tuple[float, ...] | None,
) -> bool:
    if best_key is None:
        return True
    if key != best_key:
        return key < best_key
    return best_index is None or index < best_index


def _validate_search(parts: tuple[Part, ...], budget: Budget, objective: str, workers: int) -> None:
    if not parts:
        raise OrientationError("orientation search needs at least one part")
    if objective not in OBJECTIVES:
        raise OrientationError(f"unknown objective '{objective}'")
    if budget.max_routes < 0 or budget.max_runtime_s <= 0:
        raise OrientationError("orientation budget must be non-negative")
    if workers < 1:
        raise OrientationError("orientation workers must be >= 1")


def _submit_batch(
    pool: ProcessPoolExecutor,
    context: RouteContext,
    combinations: tuple[tuple[dict[str, float], str], ...],
    pending: dict[Future[RouteScore], int],
    submitted: int,
    limit: int,
    workers: int,
    budget: Budget,
    start: float,
    clock: Callable[[], float],
) -> tuple[int, bool]:
    runtime_hit = False
    while submitted < limit and len(pending) < workers:
        if clock() - start >= budget.max_runtime_s:
            runtime_hit = True
            break
        rotations, label = combinations[submitted]
        pending[pool.submit(_route_from_context, context, rotations, label)] = submitted
        submitted += 1
    return submitted, runtime_hit


def _collect_done(
    done: set[Future[RouteScore]],
    pending: dict[Future[RouteScore], int],
    scores: list[RouteScore | None],
    objective: str,
    best_index: int | None,
    best_key: tuple[float, ...] | None,
) -> tuple[int, int | None, tuple[float, ...] | None]:
    completed = 0
    for future in done:
        index = pending.pop(future)
        score = future.result()
        scores[index] = score
        completed += 1
        key = score_key(score, objective)
        if score.clean and _prefer(index, key, best_index, best_key):
            best_index = index
            best_key = key
    return completed, best_index, best_key


def _finish_parallel(
    combinations: tuple[tuple[dict[str, float], str], ...],
    scores: list[RouteScore | None],
    best_index: int | None,
    completed: int,
    submitted: int,
    stopping: str,
) -> ExhaustiveResult:
    candidates = tuple(
        OrientationCandidate(
            label=combinations[index][1], rotations=combinations[index][0], score=score
        )
        for index, score in enumerate(scores)
        if score is not None
    )
    best = None
    if best_index is not None:
        score = scores[best_index]
        if score is not None:
            rotations, label = combinations[best_index]
            best = OrientationCandidate(label=label, rotations=rotations, score=score)
    if stopping == "exhausted" and submitted < len(combinations):
        stopping = "routes"
    if best is None and completed >= len(combinations):
        stopping = "no_clean"
    return ExhaustiveResult(
        candidates=candidates,
        best=best,
        routes_used=completed,
        stopping_reason=stopping,
    )


def _parallel_search(
    parts: tuple[Part, ...],
    context: RouteContext,
    budget: Budget,
    workers: int,
    *,
    step_deg: float = 90.0,
    objective: str = "vias_then_length",
    clock: Callable[[], float] = time.monotonic,
) -> ExhaustiveResult:
    """Evaluate combinations in worker processes; scoring stays in this process."""
    _validate_search(parts, budget, objective, workers)
    combinations = _combinations(parts, step_deg)
    limit = min(len(combinations), budget.max_routes)
    start = clock()
    scores: list[RouteScore | None] = [None] * limit
    pending: dict[Future[RouteScore], int] = {}
    best_index: int | None = None
    best_key: tuple[float, ...] | None = None
    submitted = 0
    completed = 0
    stopping = "exhausted"
    with ProcessPoolExecutor(
        max_workers=workers, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        while submitted < limit or pending:
            submitted, runtime_hit = _submit_batch(
                pool,
                context,
                combinations,
                pending,
                submitted,
                limit,
                workers,
                budget,
                start,
                clock,
            )
            if runtime_hit:
                stopping = "runtime"
            if not pending:
                break
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            count, best_index, best_key = _collect_done(
                done, pending, scores, objective, best_index, best_key
            )
            completed += count
    return _finish_parallel(combinations, scores, best_index, completed, submitted, stopping)


def coordinate_descent(
    parts: tuple[Part, ...],
    baseline: dict[str, float],
    baseline_score: RouteScore,
    route: RouteFn,
    budget: Budget,
    *,
    objective: str = DEFAULT_OBJECTIVE,
    clock: Callable[[], float] = time.monotonic,
) -> OrientationResult:
    """Greedy flips in deterministic ref order until no improvement or budget out."""
    if budget.max_routes < 0 or budget.max_runtime_s <= 0:
        raise OrientationError("orientation budget must be non-negative")
    if objective not in OBJECTIVES:
        raise OrientationError(f"unknown objective '{objective}'")
    start = clock()
    best = dict(baseline)
    best_vias = baseline_score.vias
    best_board = baseline_score.board
    best_key = score_key(baseline_score, objective)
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
            key = score_key(score, objective)
            accepted = score.clean and key < best_key
            decisions.append(
                Decision(part.ref, best[part.ref], target, accepted, score.vias, score.clean)
            )
            if accepted:
                best = trial
                best_vias = score.vias
                best_board = score.board
                best_key = key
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
    project, base = _routing_context(board_root, source_board, work_root)

    def route(rotations: dict[str, float], label: str) -> RouteScore:
        work = work_root / _safe_label(label)
        board = work / "candidate.kicad_pcb"
        apply_rotations(base, rotations, board)
        shutil.copy2(project, work / "candidate.kicad_pro")
        result = runner(board_root, board, work / "route", config, repo_root=repo_root)
        return RouteScore(
            vias=result.vias,
            tracks_on_bcu=result.tracks_on_bcu,
            clean=result.clean,
            board=result.board,
            length_mm=result.track_length_mm,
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
    objective: str = DEFAULT_OBJECTIVE,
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
    return coordinate_descent(parts, rotations, baseline, route, budget, objective=objective)


def selected_parts(board_path: Path, refs: Iterable[str]) -> tuple[Part, ...]:
    """Return the named footprints in the requested order (fail closed if missing)."""
    available = {part.ref: part for part in parts_from_board(board_path)}
    missing = [ref for ref in refs if ref not in available]
    if missing:
        raise OrientationError(f"board has no footprint(s): {', '.join(missing)}")
    return tuple(available[ref] for ref in refs)


def exhaustive_board(
    board_root: Path,
    source_board: Path,
    refs: tuple[str, ...],
    work_root: Path,
    config: AttemptConfig,
    budget: Budget,
    *,
    step_deg: float = 90.0,
    objective: str = "vias_then_length",
    workers: int = 1,
    runner: Callable[..., AttemptResult] = run_attempt,
    repo_root: Path | None = None,
) -> ExhaustiveResult:
    """Run the exhaustive orientation search for the named refs on a board.

    ``workers > 1`` routes combinations in separate Freerouting processes; each
    process keeps the injected routing config (use one Freerouting thread per
    process for determinism). The injected ``runner`` is only used when
    ``workers == 1``.
    """
    parts = selected_parts(source_board, refs)
    if workers > 1:
        project, base = _routing_context(board_root, source_board, work_root)
        context = RouteContext(
            board_root=board_root,
            base=base,
            project=project,
            work_root=work_root,
            config=config,
            repo_root=repo_root,
        )
        return _parallel_search(
            parts, context, budget, workers, step_deg=step_deg, objective=objective
        )
    route = make_route_fn(
        board_root, source_board, work_root, config, runner=runner, repo_root=repo_root
    )
    return exhaustive_search(parts, route, budget, step_deg=step_deg, objective=objective)


__all__ = [
    "Budget",
    "Decision",
    "ExhaustiveResult",
    "OrientationCandidate",
    "OrientationError",
    "OrientationResult",
    "Part",
    "RouteContext",
    "RouteScore",
    "alternate_rotation",
    "apply_rotations",
    "coordinate_descent",
    "enumerate_rotations",
    "exhaustive_board",
    "exhaustive_search",
    "flippables",
    "is_flippable",
    "make_route_fn",
    "optimize_board",
    "parts_from_board",
    "score_key",
    "selected_parts",
]
