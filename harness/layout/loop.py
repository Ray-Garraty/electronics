from __future__ import annotations

import hashlib
import json
import shutil
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

from harness.layout.board import apply_placement
from harness.layout.placement import (
    Candidate,
    LoopConfig,
    PlacementSpec,
    generate_variants,
    load_feet,
    load_spec,
    prepare_base,
    ranked_report,
    search_moves,
)
from harness.layout.single_layer import AttemptConfig, AttemptResult, run_attempt

VariantSource = Callable[[Path, Path, int, int], list[Candidate]]
AttemptRunner = Callable[[Path, Path, Path, AttemptConfig], AttemptResult]
IGNORED_DRC_TYPES = frozenset(
    {"lib_footprint_issues", "silk_overlap", "silk_over_copper", "silk_edge_clearance"}
)


class LoopError(Exception):
    """The placement/routing loop cannot start, resume or record its evidence."""


@dataclass(frozen=True)
class LoopSummary:
    run_dir: Path
    clean: bool
    stopping_reason: str
    variants_tried: int
    attempts: int
    config_sha256: str
    seed_base: int
    clean_board: Path | None
    best: dict[str, object] | None


def _schedule(loop: LoopConfig, index: int) -> AttemptConfig:
    passes = loop.passes[index % len(loop.passes)] + (index // len(loop.passes)) * 10
    selection = loop.selections[index % len(loop.selections)]
    return AttemptConfig(passes=passes, selection=selection, threads=loop.threads)


def _config_sha256(board_root: Path, spec: PlacementSpec) -> str:
    source = board_root / "design" / "placement.yaml"
    digest = hashlib.sha256(source.read_bytes())
    digest.update(json.dumps(asdict(spec.loop), sort_keys=True).encode("utf-8"))
    placed = (
        spec.board_size,
        spec.edge_clearance,
        spec.courtyard_clearance,
        spec.grid,
    )
    digest.update(repr(placed).encode("utf-8"))
    return digest.hexdigest()


def _relevant(result: AttemptResult) -> list[str]:
    return sorted(
        {kind for kind in (*result.errors, *result.warnings) if kind not in IGNORED_DRC_TYPES}
    )


def _record(
    result: AttemptResult, variant: str, attempt: int, config_sha256: str
) -> dict[str, object]:
    return {
        "variant": variant,
        "attempt": attempt,
        "config_sha256": config_sha256,
        "passes": result.config.passes,
        "selection": result.config.selection,
        "threads": result.config.threads,
        "unconnected": result.unconnected,
        "track_width": result.track_width,
        "tracks_on_bcu": result.tracks_on_bcu,
        "vias": result.vias,
        "widened": result.widened,
        "sub_width": result.sub_width,
        "dsn_sha256": result.dsn_sha256,
        "transform_version": result.transform_version,
        "relevant_violations": _relevant(result),
        "ignored_violations": len(result.errors) + len(result.warnings) - len(_relevant(result)),
        "verdict_reasons": list(result.verdict.reasons) if result.verdict else [],
        "clean": result.clean,
        "board": str(result.board),
    }


def _record_score(record: dict[str, object]) -> tuple[int, int, int, int, int]:
    violations = record.get("relevant_violations", [])
    return (
        int(cast(int, record["unconnected"])),
        int(cast(int, record["track_width"])),
        len(cast(list[object], violations)) if isinstance(violations, list) else 0,
        int(cast(int, record["tracks_on_bcu"])),
        int(cast(int, record["vias"])),
    )


def _load_completed(
    path: Path, config_sha256: str
) -> tuple[set[tuple[str, int]], dict[str, object] | None]:
    completed: set[tuple[str, int]] = set()
    best_record: dict[str, object] | None = None
    best_score: tuple[int, int, int, int, int] | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = cast(dict[str, object], json.loads(line))
        if record.get("config_sha256") != config_sha256:
            raise LoopError(
                f"{path}: resume config hash {record.get('config_sha256')} does not match "
                f"the current {config_sha256}"
            )
        completed.add((str(record["variant"]), int(cast(int, record["attempt"]))))
        score = _record_score(record)
        if best_score is None or score < best_score:
            best_score = score
            best_record = record
    return completed, best_record


def _source_for(spec: PlacementSpec, variant_source: VariantSource | None) -> VariantSource:
    if variant_source is not None:
        return variant_source

    def source(board_root: Path, board_path: Path, count: int, seed_base: int) -> list[Candidate]:
        return generate_variants(board_root, board_path, count, seed_base, spec=spec)

    return source


def _write_summary(run_dir: Path, summary: LoopSummary) -> None:
    payload = {
        "clean": summary.clean,
        "stopping_reason": summary.stopping_reason,
        "variants_tried": summary.variants_tried,
        "attempts": summary.attempts,
        "config_sha256": summary.config_sha256,
        "seed_base": summary.seed_base,
        "clean_board": str(summary.clean_board) if summary.clean_board else None,
        "best": summary.best,
    }
    (run_dir / "summary.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def run_loop(
    board_root: Path,
    board_path: Path,
    run_dir: Path,
    spec: PlacementSpec | None = None,
    *,
    variant_source: VariantSource | None = None,
    attempt_runner: AttemptRunner | None = None,
    resume: bool = False,
) -> LoopSummary:
    spec = spec if spec is not None else load_spec(board_root)
    loop = spec.loop
    run_dir.mkdir(parents=True, exist_ok=True)
    config_sha256 = _config_sha256(board_root, spec)
    attempts_path = run_dir / "attempts.jsonl"
    completed: set[tuple[str, int]] = set()
    best_record: dict[str, object] | None = None
    if resume and attempts_path.is_file():
        completed, best_record = _load_completed(attempts_path, config_sha256)
    else:
        attempts_path.write_text("", encoding="utf-8")
    max_attempts = loop.max_attempts or loop.max_variants * loop.attempts_per_variant
    best_score = _record_score(best_record) if best_record is not None else None

    source = _source_for(spec, variant_source)
    runner = attempt_runner or run_attempt
    variants = source(board_root, board_path, loop.max_variants, loop.seed_base)
    (run_dir / "variants.json").write_text(
        json.dumps(
            [
                {
                    "name": candidate.name,
                    "seed": candidate.seed,
                    "hpwl": round(candidate.hpwl, 2),
                    "crossings": candidate.crossings,
                    "moves": {
                        ref: [round(value, 3) for value in move]
                        for ref, move in candidate.moves.items()
                    },
                }
                for candidate in variants
            ],
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    feet = load_feet(board_path)
    (run_dir / "candidates.json").write_text(
        json.dumps(search_moves(variants), indent=2) + "\n", encoding="utf-8"
    )
    (run_dir / "placement_report.json").write_text(
        json.dumps(ranked_report(spec, feet, variants), indent=2) + "\n", encoding="utf-8"
    )
    base = prepare_base(board_root, board_path, spec, run_dir / "base.kicad_pcb")
    deadline = time.monotonic() + loop.max_runtime_s
    attempts = 0
    variants_tried = 0
    stopping = "attempts"
    stopped = False

    with attempts_path.open("a", encoding="utf-8") as ledger:
        for candidate in variants:
            if stopped:
                break
            variants_tried += 1
            variant_dir = run_dir / "variants" / candidate.name
            variant_dir.mkdir(parents=True, exist_ok=True)
            placed = variant_dir / "placed.kicad_pcb"
            apply_placement(base, candidate.moves, placed)
            for attempt in range(loop.attempts_per_variant):
                if time.monotonic() >= deadline:
                    stopping = "runtime"
                    stopped = True
                    break
                if (candidate.name, attempt) in completed:
                    continue
                if len(completed) + attempts >= max_attempts:
                    stopping = "attempts"
                    stopped = True
                    break
                config = _schedule(loop, attempt)
                work = variant_dir / f"attempt_{attempt:02d}"
                result = runner(board_root, placed, work, config)
                record = _record(result, candidate.name, attempt, config_sha256)
                record["crossings"] = candidate.crossings
                record["hpwl"] = round(candidate.hpwl, 2)
                ledger.write(json.dumps(record) + "\n")
                ledger.flush()
                attempts += 1
                score = _record_score(record)
                if best_score is None or score < best_score:
                    best_score = score
                    best_record = record
                if result.clean:
                    clean_board = run_dir / "clean.kicad_pcb"
                    shutil.copy2(result.board, clean_board)
                    summary = LoopSummary(
                        run_dir=run_dir,
                        clean=True,
                        stopping_reason="clean",
                        variants_tried=variants_tried,
                        attempts=attempts,
                        config_sha256=config_sha256,
                        seed_base=loop.seed_base,
                        clean_board=clean_board,
                        best=record,
                    )
                    _write_summary(run_dir, summary)
                    return summary
    summary = LoopSummary(
        run_dir=run_dir,
        clean=False,
        stopping_reason=stopping,
        variants_tried=variants_tried,
        attempts=attempts,
        config_sha256=config_sha256,
        seed_base=loop.seed_base,
        clean_board=None,
        best=best_record,
    )
    _write_summary(run_dir, summary)
    return summary


__all__ = ["LoopError", "LoopSummary", "run_loop"]
