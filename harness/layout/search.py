from __future__ import annotations

import json
import multiprocessing
import re
import shutil
from collections.abc import Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.common.paths import BOARD_PATH
from harness.layout.board import apply_placement
from harness.layout.route import RouteResult, drc_counts, route_board
from harness.layout.tools import LayoutToolError

_NAME = re.compile(r"[^A-Za-z0-9_.-]+")


@dataclass(frozen=True)
class Candidate:
    name: str
    moves: Mapping[str, tuple[float, float, float]]


@dataclass(frozen=True)
class SearchResult:
    candidate: Candidate
    route: RouteResult
    errors: int
    warnings: int
    unconnected: int
    board_path: Path

    @property
    def score(self) -> tuple[int, int, int, int]:
        return (self.errors, self.unconnected, self.route.unrouted, self.warnings)


def _moves(value: object, label: str) -> dict[str, tuple[float, float, float]]:
    if not isinstance(value, dict):
        raise LayoutToolError(f"candidate '{label}' must be a mapping of ref -> [x, y, rotation]")
    moves: dict[str, tuple[float, float, float]] = {}
    for reference, entry in cast(dict[str, object], value).items():
        values = cast(list[object], entry) if isinstance(entry, list) else None
        if (
            values is None
            or len(values) not in {2, 3}
            or not all(
                isinstance(item, int | float) and not isinstance(item, bool) for item in values
            )
        ):
            raise LayoutToolError(
                f"candidate '{label}' entry '{reference}' must be [x, y] or [x, y, rotation]"
            )
        rotation = float(cast(int | float, values[2])) if len(values) == 3 else 0.0
        moves[reference] = (
            float(cast(int | float, values[0])),
            float(cast(int | float, values[1])),
            rotation,
        )
    return moves


def load_candidates(path: Path) -> list[Candidate]:
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise LayoutToolError(f"{path} cannot be read as JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise LayoutToolError(f"{path} must contain an object of named candidates")
    candidates: list[Candidate] = []
    for name, value in cast(dict[str, object], raw).items():
        candidates.append(Candidate(name=name, moves=_moves(value, name)))
    if not candidates:
        raise LayoutToolError(f"{path} has no candidates")
    return candidates


def _slug(name: str) -> str:
    return _NAME.sub("_", name).strip("_") or "candidate"


@dataclass(frozen=True)
class _SearchTask:
    candidate: Candidate
    board: Path
    board_root: Path
    work_dir: Path
    passes: int
    cache: bool = True


def _search_one(task: _SearchTask) -> SearchResult:
    candidate_dir = task.work_dir / _slug(task.candidate.name)
    candidate_dir.mkdir(parents=True, exist_ok=True)
    placed = candidate_dir / "placed.kicad_pcb"
    apply_placement(task.board, task.candidate.moves, placed)
    routed = candidate_dir / "routed.kicad_pcb"
    route = route_board(
        placed,
        task.board_root,
        candidate_dir / "route",
        task.passes,
        routed,
        cache=task.cache,
    )
    errors, warnings, unconnected = drc_counts(routed, task.board_root, candidate_dir)
    return SearchResult(
        candidate=task.candidate,
        route=route,
        errors=errors,
        warnings=warnings,
        unconnected=unconnected,
        board_path=routed,
    )


def _run_search_batch(tasks: list[_SearchTask], workers: int) -> list[SearchResult]:
    if workers <= 1 or len(tasks) == 1:
        return [_search_one(task) for task in tasks]
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=min(workers, len(tasks)), mp_context=context) as pool:
        futures = [pool.submit(_search_one, task) for task in tasks]
        return [future.result() for future in futures]


def search_placements(
    board_root: Path,
    candidates: list[Candidate],
    passes: int,
    work_dir: Path,
    report_path: Path | None = None,
    best_path: Path | None = None,
    workers: int = 1,
    cache: bool = True,
) -> list[SearchResult]:
    if workers < 1:
        raise LayoutToolError("workers must be >= 1")
    board_root = board_root.resolve()
    board = board_root / BOARD_PATH
    if not board.is_file():
        raise LayoutToolError(f"{board} is missing; author the Stage 5 layout first")
    work_dir = work_dir.resolve()
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True)
    tasks = [
        _SearchTask(
            candidate=candidate,
            board=board,
            board_root=board_root,
            work_dir=work_dir,
            passes=passes,
            cache=cache,
        )
        for candidate in candidates
    ]
    results = _run_search_batch(tasks, workers)
    if report_path is not None:
        report_path = report_path.resolve()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [
            {
                "name": result.candidate.name,
                "moves": {
                    ref: list(value) for ref, value in sorted(result.candidate.moves.items())
                },
                "unrouted": result.route.unrouted,
                "routing_violations": result.route.violations,
                "drc_errors": result.errors,
                "drc_warnings": result.warnings,
                "unconnected": result.unconnected,
                "board": result.board_path.as_posix(),
                "log": result.route.log_path.as_posix(),
            }
            for result in results
        ]
        report_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if best_path is not None:
        best = min(results, key=lambda item: item.score)
        best_path = best_path.resolve()
        best_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(best.board_path, best_path)
    return results
