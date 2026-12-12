from __future__ import annotations

import hashlib
import json
import shutil
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

from harness.gates.constraints import ConstraintsError, LoadedConstraints, load_constraints
from harness.gates.invariants import Invariants, InvariantsError, load_invariants
from harness.layout.board import apply_placement
from harness.layout.placement import (
    SURROGATE_VERSION,
    Candidate,
    EscalationConfig,
    LoopConfig,
    PlacementSpec,
    distribution_nets,
    generate_variants,
    load_feet,
    load_spec,
    prepare_base,
    ranked_report,
    search_moves,
)
from harness.layout.preflight import preflight_board
from harness.layout.scoring import (
    DEFAULT_OBJECTIVE,
    ENGINE_VERSION,
    RouteMetrics,
    route_key,
)
from harness.layout.single_layer import (
    TRANSFORM_VERSION,
    TWO_LAYER_TRANSFORM_VERSION,
    AttemptConfig,
    AttemptResult,
    run_attempt,
)
from harness.layout.topology import RingSpec, TopologyError, author_topology, guard_ring_spec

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
    escalated: bool = False
    escalation_attempts: int = 0


def _schedule(
    passes: tuple[int, ...],
    selections: tuple[str, ...],
    threads: int,
    index: int,
    *,
    allow_bcu: bool = False,
    allow_vias: bool = False,
    optimize: bool = True,
    optimize_budget: int = 16,
) -> AttemptConfig:
    step = passes[index % len(passes)] + (index // len(passes)) * 10
    selection = selections[index % len(selections)]
    return AttemptConfig(
        passes=step,
        selection=selection,
        threads=threads,
        allow_bcu=allow_bcu,
        allow_vias=allow_vias,
        optimize=optimize,
        optimize_budget=optimize_budget,
    )


def _config_sha256(board_root: Path, spec: PlacementSpec) -> str:
    source = board_root / "design" / "placement.yaml"
    digest = hashlib.sha256(source.read_bytes())
    digest.update(ENGINE_VERSION.encode("utf-8"))
    digest.update(TRANSFORM_VERSION.encode("utf-8"))
    digest.update(TWO_LAYER_TRANSFORM_VERSION.encode("utf-8"))
    digest.update(SURROGATE_VERSION.encode("utf-8"))
    digest.update(json.dumps(asdict(spec.loop), sort_keys=True).encode("utf-8"))
    if spec.escalation is not None:
        digest.update(json.dumps(asdict(spec.escalation), sort_keys=True).encode("utf-8"))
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
    result: AttemptResult,
    variant: str,
    attempt: int,
    config_sha256: str,
    routing_source: Path,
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
        "track_length_mm": round(result.track_length_mm, 3),
        "dsn_sha256": result.dsn_sha256,
        "transform_version": result.transform_version,
        "relevant_violations": _relevant(result),
        "ignored_violations": len(result.errors) + len(result.warnings) - len(_relevant(result)),
        "verdict_reasons": list(result.verdict.reasons) if result.verdict else [],
        "clean": result.clean,
        "board": str(result.board),
        "routing_source": str(routing_source),
    }


def _metrics(record: dict[str, object]) -> RouteMetrics:
    violations = record.get("relevant_violations", [])
    return RouteMetrics(
        clean=bool(record.get("clean", False)),
        unconnected=int(cast(int, record["unconnected"])),
        violations=len(cast(list[object], violations)) if isinstance(violations, list) else 0,
        track_width=int(cast(int, record["track_width"])),
        sub_width=int(cast(int, record.get("sub_width", 0))),
        vias=int(cast(int, record["vias"])),
        track_length_mm=float(cast(float, record.get("track_length_mm", 0.0))),
        tracks_on_bcu=int(cast(int, record["tracks_on_bcu"])),
    )


def _record_score(
    record: dict[str, object], objective: str = DEFAULT_OBJECTIVE
) -> tuple[float, ...]:
    return route_key(_metrics(record), objective)


def _load_completed(
    path: Path, config_sha256: str
) -> tuple[set[tuple[str, int]], dict[str, object] | None]:
    completed: set[tuple[str, int]] = set()
    best_record: dict[str, object] | None = None
    best_score: tuple[float, ...] | None = None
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


def _recorded_source(record: dict[str, object], run_dir: Path) -> Path | None:
    value = record.get("routing_source")
    if not isinstance(value, str) or not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        path = run_dir / path
    return path if path.is_file() else None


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
        "escalated": summary.escalated,
        "escalation_attempts": summary.escalation_attempts,
    }
    (run_dir / "summary.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _write_escalation_summary(
    esc_dir: Path,
    escalation: EscalationConfig,
    best: dict[str, object] | None,
    attempts: int,
    *,
    clean: bool,
) -> None:
    via_warning: str | None = None
    if best is not None:
        vias = int(cast(int, best.get("vias", 0)))
        if vias > escalation.report_vias_above:
            via_warning = (
                f"{vias} vias exceeds the report threshold {escalation.report_vias_above}; "
                "operator review required"
            )
    payload = {
        "clean": clean,
        "attempts": attempts,
        "report_vias_above": escalation.report_vias_above,
        "via_warning": via_warning,
        "best": best,
    }
    (esc_dir / "summary.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


@dataclass(frozen=True)
class _PlanarOutcome:
    clean_summary: LoopSummary | None
    stopping: str
    variants_tried: int
    attempts: int
    best_record: dict[str, object] | None
    best_placed: Path | None


def _ring_context(
    board_root: Path, spec: PlacementSpec
) -> tuple[Invariants, LoadedConstraints, RingSpec] | None:
    if spec.ring is None:
        return None
    try:
        invariants = load_invariants(board_root)
        constraints = load_constraints(board_root, board_root.name)
    except (InvariantsError, ConstraintsError) as exc:
        raise LoopError(f"guard-ring topology cannot start: {exc}") from exc
    ring = guard_ring_spec(invariants)
    if ring is None:
        raise LoopError("placement.yaml declares a ring but invariants.yaml has no geometry_ring")
    return (invariants, constraints, ring)


def _search_planar(
    board_root: Path,
    variants: list[Candidate],
    base: Path,
    run_dir: Path,
    loop: LoopConfig,
    spec: PlacementSpec,
    attempts_path: Path,
    config_sha256: str,
    completed: set[tuple[str, int]],
    best_record: dict[str, object] | None,
    best_score: tuple[float, ...] | None,
    best_placed: Path | None,
    runner: AttemptRunner,
    max_attempts: int,
    deadline: float,
    *,
    optimize: bool = True,
    optimize_budget: int = 16,
) -> _PlanarOutcome:
    attempts = 0
    variants_tried = 0
    stopping = "attempts"
    topology_failures: list[dict[str, object]] = []
    ring_context = _ring_context(board_root, spec)
    with attempts_path.open("a", encoding="utf-8") as ledger:
        for candidate in variants:
            variants_tried += 1
            variant_dir = run_dir / "variants" / candidate.name
            variant_dir.mkdir(parents=True, exist_ok=True)
            placed = variant_dir / "placed.kicad_pcb"
            apply_placement(base, candidate.moves, placed)
            routing_source = placed
            if ring_context is not None:
                invariants, constraints, _ring = ring_context
                routing_source = variant_dir / "placed_ring.kicad_pcb"
                try:
                    tie_component = spec.tie.component if spec.tie is not None else None
                    tie_nets = spec.tie.nets if spec.tie is not None else ()
                    author_topology(
                        placed,
                        routing_source,
                        invariants,
                        constraints.min_width_mm,
                        constraints.min_clearance_mm,
                        spec.edge_clearance,
                        tie_component,
                        tie_nets,
                    )
                except TopologyError as exc:
                    topology_failures.append({"variant": candidate.name, "reason": str(exc)})
                    (run_dir / "topology.json").write_text(
                        json.dumps(topology_failures, indent=2) + "\n", encoding="utf-8"
                    )
                    continue
            for attempt in range(loop.attempts_per_variant):
                if time.monotonic() >= deadline:
                    stopping = "runtime"
                    return _PlanarOutcome(
                        None, stopping, variants_tried, attempts, best_record, best_placed
                    )
                if (candidate.name, attempt) in completed:
                    continue
                if len(completed) + attempts >= max_attempts:
                    stopping = "attempts"
                    return _PlanarOutcome(
                        None, stopping, variants_tried, attempts, best_record, best_placed
                    )
                config = _schedule(
                    loop.passes,
                    loop.selections,
                    loop.threads,
                    attempt,
                    allow_bcu=loop.allow_bcu,
                    allow_vias=loop.allow_vias,
                    optimize=optimize,
                    optimize_budget=optimize_budget,
                )
                work = variant_dir / f"attempt_{attempt:02d}"
                result = runner(board_root, routing_source, work, config)
                record = _record(result, candidate.name, attempt, config_sha256, routing_source)
                record["crossings"] = candidate.crossings
                record["hpwl"] = round(candidate.hpwl, 2)
                ledger.write(json.dumps(record) + "\n")
                ledger.flush()
                attempts += 1
                score = _record_score(record)
                if best_score is None or score < best_score:
                    best_score = score
                    best_record = record
                    best_placed = routing_source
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
                    return _PlanarOutcome(
                        summary, "clean", variants_tried, attempts, best_record, best_placed
                    )
    return _PlanarOutcome(None, stopping, variants_tried, attempts, best_record, best_placed)


@dataclass(frozen=True)
class _EscalationOutcome:
    attempts: int
    stopping_reason: str
    best: dict[str, object] | None
    clean_board: Path | None


def _run_escalation(
    board_root: Path,
    best_placed: Path,
    best_record: dict[str, object],
    run_dir: Path,
    escalation: EscalationConfig,
    threads: int,
    config_sha256: str,
    runner: AttemptRunner,
    *,
    optimize: bool = True,
    optimize_budget: int = 16,
) -> _EscalationOutcome:
    esc_dir = run_dir / "escalation"
    esc_dir.mkdir(parents=True, exist_ok=True)
    esc_attempts_path = esc_dir / "attempts.jsonl"
    esc_attempts_path.write_text("", encoding="utf-8")
    deadline = time.monotonic() + escalation.max_runtime_s
    best_esc: dict[str, object] | None = None
    best_score: tuple[float, ...] | None = None
    clean_record: dict[str, object] | None = None
    clean_score: tuple[float, ...] | None = None
    stopping = "escalation_attempts"
    attempts = 0
    best_variant = str(best_record["variant"])
    crossings = int(cast(int, best_record.get("crossings", 0)))
    hpwl = float(cast(float, best_record.get("hpwl", 0.0)))
    with esc_attempts_path.open("a", encoding="utf-8") as ledger:
        for attempt in range(escalation.max_attempts):
            if time.monotonic() >= deadline:
                stopping = "escalation_runtime"
                break
            config = _schedule(
                escalation.passes,
                escalation.selections,
                threads,
                attempt,
                allow_bcu=True,
                allow_vias=True,
                optimize=optimize,
                optimize_budget=optimize_budget,
            )
            result = runner(board_root, best_placed, esc_dir / f"attempt_{attempt:02d}", config)
            record = _record(result, best_variant, attempt, config_sha256, best_placed)
            record["crossings"] = crossings
            record["hpwl"] = hpwl
            ledger.write(json.dumps(record) + "\n")
            ledger.flush()
            attempts += 1
            score = _record_score(record)
            if best_score is None or score < best_score:
                best_score = score
                best_esc = record
            if result.clean and (clean_score is None or score < clean_score):
                clean_score = score
                clean_record = record
            if result.clean and result.vias <= 1:
                stopping = "escalated_clean"
                break
    if clean_record is not None:
        clean_board = run_dir / "clean.kicad_pcb"
        shutil.copy2(str(clean_record["board"]), clean_board)
        _write_escalation_summary(esc_dir, escalation, clean_record, attempts, clean=True)
        return _EscalationOutcome(attempts, "escalated_clean", clean_record, clean_board)
    _write_escalation_summary(esc_dir, escalation, best_esc, attempts, clean=False)
    return _EscalationOutcome(attempts, stopping, best_esc, None)


def run_loop(
    board_root: Path,
    board_path: Path,
    run_dir: Path,
    spec: PlacementSpec | None = None,
    *,
    variant_source: VariantSource | None = None,
    attempt_runner: AttemptRunner | None = None,
    resume: bool = False,
    optimize: bool = True,
    optimize_budget: int = 16,
) -> LoopSummary:
    spec = spec if spec is not None else load_spec(board_root)
    loop = spec.loop
    run_dir.mkdir(parents=True, exist_ok=True)
    preflight = preflight_board(board_root)
    (run_dir / "preflight.json").write_text(
        json.dumps(preflight.payload(), indent=2) + "\n", encoding="utf-8"
    )
    if not preflight.passed:
        details = "; ".join(finding.message for finding in preflight.findings)
        raise LoopError(f"routing preflight failed before routing: {details}")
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
    best_placed: Path | None = None
    if best_record is not None:
        best_placed = _recorded_source(best_record, run_dir)

    source = _source_for(spec, variant_source)
    runner = attempt_runner or run_attempt
    variants = sorted(
        source(board_root, board_path, loop.max_variants, loop.seed_base),
        key=lambda candidate: (
            candidate.surrogate,
            candidate.crossings,
            candidate.hpwl,
            candidate.name,
        ),
    )
    (run_dir / "variants.json").write_text(
        json.dumps(
            [
                {
                    "name": candidate.name,
                    "seed": candidate.seed,
                    "hpwl": round(candidate.hpwl, 2),
                    "crossings": candidate.crossings,
                    "bends": candidate.bends,
                    "escapes": round(candidate.escapes, 3),
                    "layer_conflicts": candidate.layer_conflicts,
                    "surrogate": round(candidate.surrogate, 3),
                    "diversity": asdict(candidate.diversity) if candidate.diversity else None,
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
        json.dumps(
            ranked_report(
                spec,
                feet,
                variants,
                exclude_nets=distribution_nets(board_root, spec),
            ),
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    base = prepare_base(board_root, board_path, spec, run_dir / "base.kicad_pcb")
    deadline = time.monotonic() + loop.max_runtime_s
    planar = _search_planar(
        board_root,
        variants,
        base,
        run_dir,
        loop,
        spec,
        attempts_path,
        config_sha256,
        completed,
        best_record,
        best_score,
        best_placed,
        runner,
        max_attempts,
        deadline,
        optimize=optimize,
        optimize_budget=optimize_budget,
    )
    if planar.clean_summary is not None:
        _write_summary(run_dir, planar.clean_summary)
        return planar.clean_summary
    best_record = planar.best_record
    best_placed = planar.best_placed
    attempts = planar.attempts
    variants_tried = planar.variants_tried
    stopping = planar.stopping
    escalation_attempts = 0
    escalated = False
    if spec.escalation is not None and best_record is not None:
        if best_placed is None or not best_placed.is_file():
            raise LoopError("escalation requires the best planar placement board, which is missing")
        outcome = _run_escalation(
            board_root,
            best_placed,
            best_record,
            run_dir,
            spec.escalation,
            loop.threads,
            config_sha256,
            runner,
            optimize=optimize,
            optimize_budget=optimize_budget,
        )
        escalated = True
        escalation_attempts = outcome.attempts
        if outcome.clean_board is not None:
            summary = LoopSummary(
                run_dir=run_dir,
                clean=True,
                stopping_reason="escalated_clean",
                variants_tried=variants_tried,
                attempts=attempts + escalation_attempts,
                config_sha256=config_sha256,
                seed_base=loop.seed_base,
                clean_board=outcome.clean_board,
                best=outcome.best,
                escalated=True,
                escalation_attempts=escalation_attempts,
            )
            _write_summary(run_dir, summary)
            return summary
        if outcome.best is not None:
            best_record = outcome.best
        stopping = outcome.stopping_reason
    summary = LoopSummary(
        run_dir=run_dir,
        clean=False,
        stopping_reason=stopping,
        variants_tried=variants_tried,
        attempts=attempts + escalation_attempts,
        config_sha256=config_sha256,
        seed_base=loop.seed_base,
        clean_board=None,
        best=best_record,
        escalated=escalated,
        escalation_attempts=escalation_attempts,
    )
    _write_summary(run_dir, summary)
    return summary


__all__ = ["LoopError", "LoopSummary", "run_loop"]
