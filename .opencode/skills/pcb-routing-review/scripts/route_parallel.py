#!/usr/bin/env python3
"""Run concurrent Freerouting attempts with distinct parameter combinations.

The script strips existing routing from one or more source boards, runs a grid
of pass-count/selection combinations in parallel worker processes (each worker
starts its own Freerouting instance), enforces the requested time budget, and
writes candidates plus a machine-readable summary. It never promotes a board.

Exit codes: 0 = at least one clean candidate, 1 = no clean candidate or
runtime failure, 2 = usage error (including a missing time budget).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_SELECTIONS = ("sequential", "prioritized")
_MAX_WORKERS_DEFAULT = 4
_POLL_SECONDS = 0.2
_TERMINATE_GRACE_SECONDS = 2.0
_TAIL_CHARS = 1200
_LABEL_CLEAN = re.compile(r"[^a-z0-9_-]+")


class RouteParallelError(Exception):
    """The parallel routing run cannot be prepared or completed."""


@dataclass(frozen=True)
class SourceInfo:
    label: str
    source: str
    stripped: str
    stripped_tracks: int


def _say(message: str) -> None:
    sys.stdout.write(message + "\n")


def _err(message: str) -> None:
    sys.stderr.write(message + "\n")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run several concurrent Freerouting instances with different passes/selection "
            "parameters and keep candidate boards for review"
        )
    )
    parser.add_argument("--board", help="board id override")
    parser.add_argument(
        "--budget-min",
        type=float,
        metavar="MIN",
        help="routing time budget in minutes (mandatory; ask the operator first)",
    )
    parser.add_argument(
        "--source",
        action="append",
        metavar="PATH",
        help="placed source board to strip and route; repeat for alternate placements",
    )
    parser.add_argument(
        "--run-dir",
        metavar="DIR",
        help="evidence directory (default: boards/<id>/output/routing-review/<timestamp>)",
    )
    parser.add_argument(
        "--passes",
        default="20,40",
        metavar="LIST",
        help="comma-separated Freerouting max-pass values (default: 20,40)",
    )
    parser.add_argument(
        "--selections",
        default="sequential,prioritized",
        metavar="LIST",
        help="comma-separated Freerouting -is selections (default: sequential,prioritized)",
    )
    parser.add_argument(
        "--configs",
        metavar="LIST",
        help=(
            "explicit comma-separated PASSES:SELECTION pairs, e.g. "
            "'20:sequential,40:prioritized'; overrides the --passes x --selections matrix"
        ),
    )
    parser.add_argument(
        "--workers",
        type=int,
        metavar="N",
        help="concurrent Freerouting instances (default: min(4, configs), minimum 2)",
    )
    parser.add_argument(
        "--threads-per-instance",
        type=int,
        default=1,
        metavar="N",
        help="Freerouting -mt threads inside each concurrent instance (default: 1)",
    )
    parser.add_argument(
        "--optimize-budget",
        type=int,
        default=16,
        metavar="N",
        help="post-route optimizer change budget per attempt (default: 16)",
    )
    parser.add_argument("--no-optimize", action="store_true", help="skip post-route optimization")
    parser.add_argument(
        "--cache",
        action="store_true",
        help="allow SES cache hits; default always starts fresh Freerouting instances",
    )
    parser.add_argument(
        "--objective",
        default=None,
        help="ranking objective (default: routing engine default)",
    )
    parser.add_argument(
        "--allow-vias",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="allow vias (default: follows the board fabrication process)",
    )
    parser.add_argument(
        "--allow-bcu",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="allow bottom copper (default: follows the board fabrication process)",
    )
    parser.add_argument(
        "--allow-preflight-findings",
        action="store_true",
        help="continue past failed preflight only with an explicit operator rationale",
    )
    parser.add_argument(
        "--preflight-reason",
        metavar="TEXT",
        help="operator-approved rationale recorded with a preflight override",
    )
    return parser


def _label(text: str) -> str:
    cleaned = _LABEL_CLEAN.sub("_", text.lower()).strip("_-")
    return cleaned or "source"


def _parse_passes(text: str) -> tuple[int, ...]:
    values: list[int] = []
    for token in text.split(","):
        item = token.strip()
        if not item:
            continue
        try:
            value = int(item)
        except ValueError as exc:
            raise RouteParallelError(f"--passes values must be integers, got '{item}'") from exc
        if value < 1:
            raise RouteParallelError(f"--passes values must be >= 1, got {value}")
        if value not in values:
            values.append(value)
    if not values:
        raise RouteParallelError("--passes must contain at least one positive integer")
    return tuple(values)


def _parse_selections(text: str) -> tuple[str, ...]:
    values: list[str] = []
    for token in text.split(","):
        item = token.strip()
        if not item:
            continue
        if item not in _SELECTIONS:
            supported = ", ".join(_SELECTIONS)
            raise RouteParallelError(
                f"unknown Freerouting selection '{item}'; supported: {supported}"
            )
        if item not in values:
            values.append(item)
    if not values:
        raise RouteParallelError("--selections must contain at least one selection mode")
    return tuple(values)


def _parse_configs(text: str) -> list[tuple[int, str]]:
    pairs: list[tuple[int, str]] = []
    for token in text.split(","):
        item = token.strip()
        if not item:
            continue
        pass_text, sep, selection = item.partition(":")
        if not sep:
            raise RouteParallelError(f"--configs entry must be PASSES:SELECTION, got '{item}'")
        parsed = _parse_passes(pass_text)
        if len(parsed) != 1:
            raise RouteParallelError(f"--configs entry must name one pass count, got '{item}'")
        selected = _parse_selections(selection)
        if len(selected) != 1:
            raise RouteParallelError(f"--configs entry must name one selection, got '{item}'")
        pair = (parsed[0], selected[0])
        if pair not in pairs:
            pairs.append(pair)
    if len(pairs) < 2:
        raise RouteParallelError(
            "parallel routing requires at least two distinct (passes, selection) combinations"
        )
    return pairs


def _parameter_pairs(passes: tuple[int, ...], selections: tuple[str, ...]) -> list[tuple[int, str]]:
    pairs = [(item, selection) for item in passes for selection in selections]
    if len(pairs) < 2:
        raise RouteParallelError(
            "parallel routing requires at least two distinct (passes, selection) combinations"
        )
    return pairs


def _prepare_sources(
    sources: list[Path],
    run_dir: Path,
    *,
    default_source: Path,
) -> list[SourceInfo]:
    from harness.layout.board import strip_routing

    prepared_dir = run_dir / "sources"
    prepared_dir.mkdir(parents=True, exist_ok=True)
    records: list[SourceInfo] = []
    used: dict[str, int] = {}
    for index, source in enumerate(sources):
        if not source.is_file():
            raise RouteParallelError(f"source board does not exist: {source}")
        base_label = "keep" if source.resolve() == default_source.resolve() else _label(source.stem)
        used[base_label] = used.get(base_label, 0) + 1
        label = base_label if used[base_label] == 1 else f"{base_label}_{used[base_label]}"
        target = prepared_dir / f"{index:02d}_{label}_unrouted.kicad_pcb"
        try:
            removed = strip_routing(source, target)
        except Exception as exc:
            raise RouteParallelError(f"cannot strip routing from {source}: {exc}") from exc
        records.append(
            SourceInfo(
                label=label,
                source=str(source.resolve()),
                stripped=str(target.resolve()),
                stripped_tracks=removed,
            )
        )
    return records


def _preflight_gate(
    board_root: Path,
    run_dir: Path,
    *,
    allow_findings: bool,
    reason: str | None,
) -> dict[str, object]:
    from harness.layout.preflight import preflight_board

    report = preflight_board(board_root)
    payload = report.payload()
    (run_dir / "preflight.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    if report.passed:
        return payload
    if not allow_findings:
        findings = payload.get("findings", [])
        messages = "; ".join(
            str(item.get("message", item)) if isinstance(item, dict) else str(item)
            for item in cast(list[object], findings)
        )
        raise RouteParallelError(
            "preflight failed: "
            f"{messages}. Ask the operator via the Question Tool how to handle the findings, "
            "then rerun with --allow-preflight-findings --preflight-reason TEXT only if the "
            "operator explicitly authorizes that local exception"
        )
    if reason is None or not reason.strip():
        raise RouteParallelError("--allow-preflight-findings requires --preflight-reason TEXT")
    override = {
        "actor": "operator",
        "reason": reason.strip(),
        "findings": payload.get("findings", []),
        "preflight": payload,
    }
    (run_dir / "preflight_override.json").write_text(
        json.dumps(override, indent=2) + "\n", encoding="utf-8"
    )
    return payload


def _build_jobs(
    sources: list[SourceInfo],
    passes: tuple[int, ...],
    selections: tuple[str, ...],
    *,
    run_dir: Path,
    board_root: Path,
    repo_root: Path,
    local_parts: tuple[str, ...],
    threads: int,
    optimize: bool,
    optimize_budget: int,
    cache: bool,
    allow_bcu: bool,
    allow_vias: bool,
    pairs: list[tuple[int, str]] | None = None,
    timeout_seconds: int | None = None,
) -> list[dict[str, Any]]:
    if pairs is None:
        pairs = _parameter_pairs(passes, selections)
    jobs: list[dict[str, Any]] = []
    for source in sources:
        for pass_count, selection in pairs:
            opt = f"o{optimize_budget}" if optimize else "noopt"
            label = f"{source.label}_p{pass_count}_{selection}_{opt}"
            work_dir = run_dir / "jobs" / label
            jobs.append(
                {
                    "label": label,
                    "source_label": source.label,
                    "source": source.stripped,
                    "original_source": source.source,
                    "stripped_tracks": source.stripped_tracks,
                    "work_dir": str(work_dir),
                    "result_path": str(work_dir / "result.json"),
                    "job_path": str(work_dir / "job.json"),
                    "worker_log": str(work_dir / "worker.log"),
                    "board_root": str(board_root),
                    "repo_root": str(repo_root),
                    "local_parts": list(local_parts),
                    "passes": pass_count,
                    "selection": selection,
                    "threads": threads,
                    "optimize": optimize,
                    "optimize_budget": optimize_budget,
                    "cache": cache,
                    "allow_bcu": allow_bcu,
                    "allow_vias": allow_vias,
                    "timeout_seconds": timeout_seconds,
                }
            )
    return jobs


def _tail(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text.strip()[-_TAIL_CHARS:]


def _launch_worker(job: dict[str, Any], run_dir: Path) -> subprocess.Popen[bytes]:
    work_dir = Path(cast(str, job["work_dir"]))
    work_dir.mkdir(parents=True, exist_ok=True)
    Path(cast(str, job["job_path"])).write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")
    log_path = Path(cast(str, job["worker_log"]))
    with log_path.open("wb") as log_handle:
        proc = subprocess.Popen(  # noqa: S603  # explicit argv; provisioned interpreter
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "_worker",
                str(job["job_path"]),
            ],
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            cwd=str(work_dir),
        )
    return proc


def _terminate_process(proc: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=_TERMINATE_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            return
        proc.wait()


def _copy_candidate(record: dict[str, Any], job: dict[str, Any], run_dir: Path) -> None:
    if record.get("status") != "ok":
        return
    raw_board = record.get("board")
    if not isinstance(raw_board, str):
        return
    board = Path(raw_board)
    if not board.is_file():
        return
    target = run_dir / "candidates" / f"{job['label']}.kicad_pcb"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(board, target)
    record["candidate"] = str(target)
    record["candidate_sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()


def _finish_worker(job: dict[str, Any], proc: Any, run_dir: Path) -> dict[str, Any]:
    result_path = Path(cast(str, job["result_path"]))
    returncode = proc.poll()
    if not result_path.is_file():
        return {
            "label": job["label"],
            "source_label": job["source_label"],
            "passes": job["passes"],
            "selection": job["selection"],
            "status": "error",
            "returncode": returncode,
            "error": "worker exited without a result file",
            "worker_log": job["worker_log"],
            "log_tail": _tail(Path(cast(str, job["worker_log"]))),
        }
    try:
        record = cast(dict[str, Any], json.loads(result_path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "label": job["label"],
            "source_label": job["source_label"],
            "passes": job["passes"],
            "selection": job["selection"],
            "status": "error",
            "returncode": returncode,
            "error": f"cannot read worker result: {exc}",
            "worker_log": job["worker_log"],
        }
    record["label"] = job["label"]
    record["source_label"] = job["source_label"]
    record["passes"] = job["passes"]
    record["selection"] = job["selection"]
    record["returncode"] = returncode
    record["worker_log"] = job["worker_log"]
    _copy_candidate(record, job, run_dir)
    return record


def _timeout_worker(job: dict[str, Any], proc: Any, run_dir: Path) -> dict[str, Any]:
    del proc, run_dir
    return {
        "label": job["label"],
        "source_label": job["source_label"],
        "passes": job["passes"],
        "selection": job["selection"],
        "status": "timeout",
        "error": "routing time budget exhausted",
        "worker_log": job["worker_log"],
        "log_tail": _tail(Path(cast(str, job["worker_log"]))),
    }


def _skipped_worker(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "label": job["label"],
        "source_label": job["source_label"],
        "passes": job["passes"],
        "selection": job["selection"],
        "status": "budget_skipped",
        "error": "not started before the routing time budget expired",
        "worker_log": job["worker_log"],
    }


def _execute_jobs(
    jobs: list[dict[str, Any]],
    *,
    workers: int,
    deadline: float,
    run_dir: Path,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    active: dict[str, tuple[dict[str, Any], Any]] = {}
    pending = deque(jobs)
    while pending or active:
        while pending and len(active) < workers and clock() < deadline:
            job = pending.popleft()
            proc = _launch_worker(job, run_dir)
            active[str(job["label"])] = (job, proc)
        for label in list(active):
            job, proc = active[label]
            if proc.poll() is not None:
                records[label] = _finish_worker(job, proc, run_dir)
                del active[label]
        now = clock()
        if now >= deadline:
            for label in list(active):
                job, proc = active[label]
                if proc.poll() is not None:
                    records[label] = _finish_worker(job, proc, run_dir)
                else:
                    _terminate_process(proc)
                    records[label] = _timeout_worker(job, proc, run_dir)
                del active[label]
            while pending:
                job = pending.popleft()
                records[str(job["label"])] = _skipped_worker(job)
            break
        if active:
            sleep(min(_POLL_SECONDS, max(0.01, deadline - now)))
    return [records[str(job["label"])] for job in jobs]


def _attempt_record(job: dict[str, Any], result: Any) -> dict[str, Any]:
    from harness.layout.verdict import IGNORED_DRC_TYPES

    relevant = sorted(
        {kind for kind in (*result.errors, *result.warnings) if kind not in IGNORED_DRC_TYPES}
    )
    verdict_reasons = list(result.verdict.reasons) if result.verdict is not None else []
    return {
        "status": "ok",
        "label": job["label"],
        "passes": result.config.passes,
        "selection": result.config.selection,
        "threads": result.config.threads,
        "optimize": result.config.optimize,
        "optimize_budget": result.config.optimize_budget,
        "cache": result.config.cache,
        "cache_hit": result.cache_hit,
        "clean": bool(result.clean),
        "unconnected": result.unconnected,
        "errors": list(result.errors),
        "warnings": list(result.warnings),
        "relevant_violations": relevant,
        "verdict_reasons": verdict_reasons,
        "vias": result.vias,
        "tracks_on_bcu": result.tracks_on_bcu,
        "track_width": result.track_width,
        "sub_width": result.sub_width,
        "track_length_mm": round(float(result.track_length_mm), 3),
        "bends": result.bends,
        "widened": result.widened,
        "optimizer_accepted": result.optimizer_accepted,
        "optimizer_rejected": result.optimizer_rejected,
        "bridge_mm": round(float(result.bridge_mm), 3),
        "boundary_crossings": result.boundary_crossings,
        "board": str(result.board),
        "log": str(result.log),
    }


def _worker_main(argv: list[str]) -> int:
    if len(argv) != 1:
        _err("FAIL: _worker expects one job JSON path")
        return 2
    job_path = Path(argv[0])
    try:
        job = cast(dict[str, Any], json.loads(job_path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        _err(f"FAIL: cannot read job JSON: {exc}")
        return 2
    result_path = Path(cast(str, job["result_path"]))
    result_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from harness.layout import single_layer
        from harness.layout.single_layer import AttemptConfig

        config = AttemptConfig(
            passes=int(job["passes"]),
            selection=str(job["selection"]),
            threads=int(job["threads"]),
            allow_bcu=bool(job["allow_bcu"]),
            allow_vias=bool(job["allow_vias"]),
            optimize=bool(job["optimize"]),
            optimize_budget=int(job["optimize_budget"]),
            cache=bool(job["cache"]),
            timeout_seconds=int(job.get("timeout_seconds") or 1200),
        )
        result = single_layer.run_attempt(
            Path(cast(str, job["board_root"])),
            Path(cast(str, job["source"])),
            Path(cast(str, job["work_dir"])),
            config,
            repo_root=Path(cast(str, job["repo_root"])),
            local_parts=tuple(cast(list[str], job.get("local_parts", []))),
        )
        record = _attempt_record(job, result)
        exit_code = 0
    except Exception as exc:
        record = {
            "status": "error",
            "label": job.get("label"),
            "passes": job.get("passes"),
            "selection": job.get("selection"),
            "error": f"{type(exc).__name__}: {exc}",
        }
        exit_code = 1
    result_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return exit_code


def _metrics_payload(record: dict[str, Any]) -> dict[str, object]:
    return {
        "label": record.get("label"),
        "status": record.get("status"),
        "clean": bool(record.get("clean", False)),
        "vias": int(record.get("vias", 0)),
        "track_length_mm": record.get("track_length_mm"),
        "bends": int(record.get("bends", 0)),
        "tracks_on_bcu": int(record.get("tracks_on_bcu", 0)),
        "optimizer_accepted": int(record.get("optimizer_accepted", 0)),
        "source_label": record.get("source_label"),
        "passes": record.get("passes"),
        "selection": record.get("selection"),
        "candidate": record.get("candidate"),
        "error": record.get("error"),
    }


def _rank_results(
    records: list[dict[str, Any]], objective: str
) -> tuple[list[dict[str, Any]], str | None]:
    from harness.layout.scoring import OBJECTIVES, RouteMetrics, route_key

    if objective not in OBJECTIVES:
        raise RouteParallelError(
            f"unknown objective '{objective}'; choose one of: {', '.join(OBJECTIVES)}"
        )
    clean: list[dict[str, Any]] = []
    for record in records:
        if record.get("status") != "ok" or not record.get("clean"):
            continue
        metrics = RouteMetrics(
            clean=True,
            unconnected=int(record.get("unconnected", 0)),
            violations=len(cast(list[object], record.get("relevant_violations", []))),
            track_width=int(record.get("track_width", 0)),
            sub_width=int(record.get("sub_width", 0)),
            vias=int(record.get("vias", 0)),
            track_length_mm=float(record.get("track_length_mm", 0.0)),
            tracks_on_bcu=int(record.get("tracks_on_bcu", 0)),
            bends=int(record.get("bends", 0)),
        )
        record["_score"] = list(route_key(metrics, objective))
        clean.append(record)
    clean.sort(key=lambda item: (tuple(cast(list[float], item["_score"])), str(item["label"])))
    for rank, record in enumerate(clean, 1):
        record["rank"] = rank
    best = str(clean[0]["label"]) if clean else None
    for record in clean:
        record.pop("_score", None)
    return clean, best


def _run(args: argparse.Namespace) -> int:
    from harness.gates.process import get_process
    from harness.layout.scoring import DEFAULT_OBJECTIVE
    from harness.resolve.context import resolve_context

    passes = _parse_passes(args.passes)
    selections = _parse_selections(args.selections)
    pairs = _parse_configs(args.configs) if args.configs else _parameter_pairs(passes, selections)
    objective = str(args.objective or DEFAULT_OBJECTIVE)
    if args.threads_per_instance < 1:
        raise RouteParallelError("--threads-per-instance must be >= 1")
    if args.optimize_budget < 0:
        raise RouteParallelError("--optimize-budget must be >= 0")
    if args.workers is not None and args.workers < 2:
        raise RouteParallelError(
            "at least two concurrent Freerouting instances are required; use --workers >= 2"
        )
    context = resolve_context(ROOT, args.board)
    default_source = context.root / "design" / "board.kicad_pcb"
    sources = (
        [Path(item).expanduser().resolve() for item in args.source]
        if args.source
        else [default_source]
    )
    if args.run_dir:
        run_dir = Path(args.run_dir).expanduser().resolve()
        if run_dir.exists():
            raise RouteParallelError(f"run directory already exists: {run_dir}")
    else:
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        run_dir = context.root / "output" / "routing-review" / stamp
        if run_dir.exists():
            raise RouteParallelError(f"run directory already exists: {run_dir}")
    run_dir.mkdir(parents=True, exist_ok=True)
    prepared = _prepare_sources(sources, run_dir, default_source=default_source)
    preflight = _preflight_gate(
        context.root,
        run_dir,
        allow_findings=bool(args.allow_preflight_findings),
        reason=cast(str | None, args.preflight_reason),
    )
    bottom_side = get_process(context.process).bottom_side
    allow_bcu = bottom_side if args.allow_bcu is None else bool(args.allow_bcu)
    allow_vias = bottom_side if args.allow_vias is None else bool(args.allow_vias)
    jobs = _build_jobs(
        prepared,
        passes,
        selections,
        run_dir=run_dir,
        board_root=context.root,
        repo_root=ROOT,
        local_parts=context.local_parts,
        threads=int(args.threads_per_instance),
        optimize=not bool(args.no_optimize),
        optimize_budget=int(args.optimize_budget),
        cache=bool(args.cache),
        allow_bcu=allow_bcu,
        allow_vias=allow_vias,
        pairs=pairs,
        timeout_seconds=int(math.ceil(float(args.budget_min) * 60.0)) + 120,
    )
    workers = args.workers if args.workers is not None else min(_MAX_WORKERS_DEFAULT, len(jobs))
    if workers < 2:
        raise RouteParallelError(
            "at least two concurrent Freerouting instances are required; use --workers >= 2"
        )
    workers = min(workers, len(jobs))
    started_monotonic = time.monotonic()
    started_at = datetime.now(UTC)
    deadline = started_monotonic + float(args.budget_min) * 60.0
    deadline_at = started_at + timedelta(minutes=float(args.budget_min))
    records = _execute_jobs(
        jobs,
        workers=workers,
        deadline=deadline,
        run_dir=run_dir,
    )
    elapsed = round(time.monotonic() - started_monotonic, 3)
    clean, best = _rank_results(records, objective)
    summary = {
        "board": context.board_id,
        "root": str(context.root),
        "process": context.process,
        "run_dir": str(run_dir),
        "budget_min": float(args.budget_min),
        "started_at": started_at.isoformat().replace("+00:00", "Z"),
        "deadline_at": deadline_at.isoformat().replace("+00:00", "Z"),
        "elapsed_s": elapsed,
        "budget_exhausted": any(
            record.get("status") in {"timeout", "budget_skipped"} for record in records
        ),
        "workers": workers,
        "threads_per_instance": int(args.threads_per_instance),
        "objective": objective,
        "cache": bool(args.cache),
        "allow_bcu": allow_bcu,
        "allow_vias": allow_vias,
        "sources": [asdict(item) for item in prepared],
        "preflight": preflight,
        "preflight_override": (run_dir / "preflight_override.json").is_file(),
        "configs": [
            {
                "label": job["label"],
                "source": job["source_label"],
                "passes": job["passes"],
                "selection": job["selection"],
                "threads": job["threads"],
                "optimize": job["optimize"],
                "optimize_budget": job["optimize_budget"],
                "cache": job["cache"],
            }
            for job in jobs
        ],
        "results": records,
        "ranking": [record["label"] for record in clean],
        "best": best,
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    _say(f"run_dir={run_dir}")
    _say(
        f"board={context.board_id} budget_min={args.budget_min:g} "
        f"elapsed_s={elapsed:g} workers={workers} preflight_override={summary['preflight_override']}"
    )
    for record in records:
        metrics = _metrics_payload(record)
        _say(
            f"{metrics['label']}: status={metrics['status']} clean={metrics['clean']} "
            f"vias={metrics['vias']} len={metrics['track_length_mm']} "
            f"bends={metrics['bends']}" + (f" error={metrics['error']}" if metrics["error"] else "")
        )
    if best is not None:
        _say(f"best={best}")
    else:
        _say("no clean candidate")
    _say(f"next: render_review.py --board {context.board_id} --run-dir {run_dir}")
    return 0 if best is not None else 1


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "_worker":
        return _worker_main(arguments[1:])
    parser = _parser()
    args = parser.parse_args(arguments)
    if args.budget_min is None or not math.isfinite(args.budget_min) or args.budget_min <= 0:
        _err(
            "FAIL: --budget-min is required and must be > 0; if the operator did not state "
            "a time budget, ask via the Question Tool before routing"
        )
        return 2
    try:
        return _run(args)
    except RouteParallelError as exc:
        _err(f"FAIL: {exc}")
        return 1
    except Exception as exc:
        _err(f"FAIL: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
