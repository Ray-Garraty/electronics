"""Build and run a Candle-compatible probing grid on one session.

The reference point is probed first; every stored value is a Z delta from it.
A failed point, an alarm or a missing probe report aborts the whole map and
leaves a cleared, re-baselined session (plan 005 D-2/D-6/D-8).
"""

from __future__ import annotations

import contextlib
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from harness.common.hashing import sha256_bytes
from tools.cnc_sender.job import JobPlan
from tools.cnc_sender.mapfile import CandleMap, write_map
from tools.cnc_sender.probe_config import ProbeConfig
from tools.cnc_sender.session import Session, SessionError

_PRB = re.compile(
    r"\[PRB:([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)),"
    r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)),"
    r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))"
    r"(?:,[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))?:([01])\]"
)
_MOVING = frozenset({"Run", "Jog", "Home"})


class ProbeError(ValueError):
    """The probing cycle cannot produce a safe, complete map."""


@dataclass(frozen=True)
class Border:
    x: float
    y: float
    width: float
    height: float


_XY_WORD = re.compile(r"([XY])([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))", re.IGNORECASE)


def border_from_job(plan: JobPlan, margin: float) -> Border:
    """Return the probing border that covers every X/Y move in ``plan``."""
    if not math.isfinite(margin) or margin < 0:
        raise ProbeError("the border margin must be a non-negative finite number")
    xs: list[float] = []
    ys: list[float] = []
    for line in plan.wire_lines:
        for match in _XY_WORD.finditer(line.text):
            value = float(match.group(2))
            (xs if match.group(1).upper() == "X" else ys).append(value)
    if not xs or not ys:
        raise ProbeError("the job has no X/Y moves to border")
    return Border(
        x=min(xs) - margin,
        y=min(ys) - margin,
        width=max(xs) - min(xs) + 2 * margin,
        height=max(ys) - min(ys) + 2 * margin,
    )


@dataclass(frozen=True)
class ProbePoint:
    index: int
    kind: str
    row: int | None
    column: int | None
    x: float
    y: float


@dataclass(frozen=True)
class ProbeStep:
    kind: str
    line: str
    point: ProbePoint | None = None


@dataclass(frozen=True)
class ProbePlan:
    config: ProbeConfig
    border: Border
    reference: ProbePoint
    points: tuple[ProbePoint, ...]
    steps: tuple[ProbeStep, ...]


@dataclass(frozen=True)
class ProbeResult:
    map: CandleMap
    path: Path
    sha256: str
    points_done: int
    points_total: int


def _mm(value: float) -> str:
    return f"{value:.3f}"


def _safe_z_line(config: ProbeConfig) -> str:
    return f"G1 Z{_mm(config.safe_z_mm)} F{_mm(config.probe_feed_mm_min)}"


def _validate_border(border: Border) -> None:
    if border.width <= 0 or border.height <= 0:
        raise ProbeError("the probing border must have a positive size")
    if not all(math.isfinite(value) for value in (border.x, border.y, border.width, border.height)):
        raise ProbeError("the probing border must be finite")


def _points(config: ProbeConfig, border: Border) -> tuple[ProbePoint, ...]:
    step_x = border.width / (config.grid_points_x - 1)
    step_y = border.height / (config.grid_points_y - 1)
    points = [
        ProbePoint(
            index=0,
            kind="reference",
            row=None,
            column=None,
            x=config.reference_x_mm,
            y=config.reference_y_mm,
        )
    ]
    index = 1
    for row in range(config.grid_points_y):
        columns = range(config.grid_points_x)
        if row % 2 == 1:
            columns = range(config.grid_points_x - 1, -1, -1)
        for column in columns:
            points.append(
                ProbePoint(
                    index=index,
                    kind="grid",
                    row=row,
                    column=column,
                    x=border.x + step_x * column,
                    y=border.y + step_y * row,
                )
            )
            index += 1
    return tuple(points)


def build_probe_plan(config: ProbeConfig, border: Border) -> ProbePlan:
    """Create the reference plus serpentine grid program."""
    _validate_border(border)
    points = _points(config, border)
    feed = _mm(config.probe_feed_mm_min)
    depth = _mm(config.probe_depth_mm)
    safe_line = _safe_z_line(config)
    reference = points[0]
    steps: list[ProbeStep] = [
        ProbeStep("setup", f"G21 G90 G94 F{feed}"),
        ProbeStep("move", f"G0 X{_mm(reference.x)} Y{_mm(reference.y)}"),
        ProbeStep("move", safe_line),
        ProbeStep("probe", f"G38.2 Z{depth}", reference),
        ProbeStep("move", safe_line),
    ]
    for point in points[1:]:
        steps.append(ProbeStep("move", f"G0 X{_mm(point.x)} Y{_mm(point.y)}", point))
        steps.append(ProbeStep("probe", f"G38.2 Z{depth}", point))
        steps.append(ProbeStep("move", safe_line, point))
    return ProbePlan(
        config=config,
        border=border,
        reference=reference,
        points=points,
        steps=tuple(steps),
    )


def _error_line(responses: tuple[str, ...]) -> str | None:
    for response in responses:
        if response.startswith(("error:", "ALARM:")):
            return response
    return None


def _prb(responses: tuple[str, ...]) -> tuple[float, float, float, int] | None:
    for response in reversed(responses):
        match = _PRB.fullmatch(response)
        if match is not None:
            return (
                float(match.group(1)),
                float(match.group(2)),
                float(match.group(3)),
                int(match.group(4)),
            )
    return None


def _command(
    session: Session,
    actor: str,
    step: ProbeStep,
) -> tuple[str, ...]:
    metadata: dict[str, object] = {"probe_kind": step.kind}
    if step.point is not None:
        metadata["probe_index"] = step.point.index
        metadata["point_kind"] = step.point.kind
    try:
        return session.command(
            step.line,
            actor=actor,
            subsystem="probe",
            metadata=metadata,
        )
    except SessionError as exc:
        raise ProbeError(f"probe command failed: {exc}") from exc


def _recover(session: Session, actor: str) -> None:
    with contextlib.suppress(SessionError):
        alarm = session.machine.state == "Alarm"
        if session.machine.state in _MOVING:
            session.realtime(b"!", actor=actor)
        if alarm:
            session.command("$X", actor=actor, subsystem="probe")
        session.soft_reset("probe_fail", actor=actor)


def _abort(session: Session, actor: str, map_path: Path, reason: str, done: int) -> None:
    with contextlib.suppress(SessionError):
        session.record(
            "probe_fail",
            subsystem="probe",
            actor=actor,
            payload={
                "reason": reason,
                "map_path": str(map_path),
                "points_done": done,
            },
        )
    _recover(session, actor)


def _write_map(
    session: Session,
    actor: str,
    plan: ProbePlan,
    values: list[list[float]],
    map_path: Path,
    done: int,
) -> ProbeResult:
    if any(math.isnan(value) for row in values for value in row):
        raise ProbeError("the probing grid is incomplete")
    heightmap = CandleMap(
        border_x=plan.border.x,
        border_y=plan.border.y,
        border_width=plan.border.width,
        border_height=plan.border.height,
        origin_x=plan.reference.x,
        origin_y=plan.reference.y,
        grid_x=plan.config.grid_points_x,
        grid_y=plan.config.grid_points_y,
        z_bottom=plan.config.probe_depth_mm,
        z_top=plan.config.safe_z_mm,
        probe_feed=plan.config.probe_feed_mm_min,
        interpolation_kind=plan.config.interpolation_kind,
        interpolation_points_x=plan.config.interpolation_points_x,
        interpolation_points_y=plan.config.interpolation_points_y,
        values=tuple(tuple(row) for row in values),
    )
    map_path.parent.mkdir(parents=True, exist_ok=True)
    temp = map_path.with_name(map_path.name + ".tmp")
    try:
        write_map(heightmap, temp)
        temp.replace(map_path)
        sha = sha256_bytes(map_path.read_bytes())
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise ProbeError(f"cannot write the height map: {exc}") from exc
    bound = replace(heightmap, path=map_path, sha256=sha)
    session.record(
        "probe_end",
        subsystem="probe",
        actor=actor,
        payload={
            "map_path": str(map_path),
            "map_sha256": sha,
            "points_done": done,
            "points_total": len(plan.points),
        },
    )
    return ProbeResult(
        map=bound,
        path=map_path,
        sha256=sha,
        points_done=done,
        points_total=len(plan.points),
    )


def _consume_probe(
    session: Session,
    actor: str,
    responses: tuple[str, ...],
    step: ProbeStep,
    values: list[list[float]],
    reference_z: float | None,
    done: int,
    plan: ProbePlan,
) -> tuple[float | None, int]:
    point = step.point
    if point is None:
        raise ProbeError("a probe step has no point")
    result = _prb(responses)
    if result is None:
        result = _prb(_command(session, actor, ProbeStep("fallback", "$#")))
    if result is None:
        raise ProbeError(f"probe line '{step.line}' returned no [PRB:]")
    x, y, z, success = result
    if success != 1:
        raise ProbeError(f"probe point {point.index} did not contact the work")
    if point.kind == "reference":
        reference_z = z
        delta = 0.0
    else:
        if reference_z is None:
            raise ProbeError("the reference probe did not complete")
        if point.row is None or point.column is None:
            raise ProbeError("a grid probe point has no row or column")
        delta = z - reference_z
        values[point.row][point.column] = delta
    done += 1
    session.record(
        "probe_point",
        subsystem="probe",
        actor=actor,
        payload={
            "index": point.index,
            "kind": point.kind,
            "row": point.row,
            "column": point.column,
            "x": x,
            "y": y,
            "z": z,
            "delta": delta,
            "points_done": done,
            "points_total": len(plan.points),
        },
    )
    return reference_z, done


def _consume_step(
    session: Session,
    actor: str,
    step: ProbeStep,
    values: list[list[float]],
    reference_z: float | None,
    done: int,
    plan: ProbePlan,
) -> tuple[float | None, int]:
    responses = _command(session, actor, step)
    error = _error_line(responses)
    if error is not None:
        raise ProbeError(f"probe line '{step.line}' returned {error}")
    if step.kind != "probe":
        return reference_z, done
    return _consume_probe(session, actor, responses, step, values, reference_z, done, plan)


def run_probe(
    session: Session,
    plan: ProbePlan,
    *,
    map_path: Path,
    actor: str = "probe",
    progress: Callable[[int, int], None] | None = None,
) -> ProbeResult:
    """Probe the whole grid and write one map, or abort with no map."""
    grid_x = plan.config.grid_points_x
    grid_y = plan.config.grid_points_y
    values = [[math.nan for _ in range(grid_x)] for _ in range(grid_y)]
    reference_z: float | None = None
    done = 0
    session.record(
        "probe_start",
        subsystem="probe",
        actor=actor,
        payload={
            "map_path": str(map_path),
            "border": [plan.border.x, plan.border.y, plan.border.width, plan.border.height],
            "reference": [plan.reference.x, plan.reference.y],
            "grid": [grid_x, grid_y],
            "points_total": len(plan.points),
        },
    )
    try:
        for step in plan.steps:
            reference_z, done = _consume_step(session, actor, step, values, reference_z, done, plan)
            if progress is not None and step.kind == "probe":
                progress(done, len(plan.points))
        if reference_z is None:
            raise ProbeError("the reference probe did not complete")
        return _write_map(session, actor, plan, values, map_path, done)
    except ProbeError as exc:
        _abort(session, actor, map_path, str(exc), done)
        raise


def _require_idle(session: Session, action: str, actor: str) -> None:
    state = session.poll_status(actor=actor)
    if state.state != "Idle":
        raise ProbeError(f"{action} requires Idle, machine is {state.state}")


def _g92_line(responses: tuple[str, ...]) -> str | None:
    return next((response for response in responses if response.startswith("[G92:")), None)


def _z_command(
    session: Session,
    actor: str,
    line: str,
    kind: str = "move",
) -> tuple[str, ...]:
    responses = _command(session, actor, ProbeStep(kind, line))
    error = _error_line(responses)
    if error is not None:
        raise ProbeError(f"probe line '{line}' returned {error}")
    return responses


def _abort_z(session: Session, actor: str, reason: str) -> None:
    with contextlib.suppress(SessionError):
        session.record(
            "z_probe_fail",
            subsystem="probe",
            actor=actor,
            payload={"reason": reason},
        )
    _recover(session, actor)


def _run_z_probe(session: Session, actor: str, config: ProbeConfig) -> float:
    feed = _mm(config.probe_feed_mm_min)
    safe_line = _safe_z_line(config)
    _z_command(session, actor, safe_line)
    responses = _z_command(
        session,
        actor,
        f"G38.2 Z{_mm(config.probe_depth_mm)} F{feed}",
        "probe",
    )
    result = _prb(responses)
    if result is None:
        raise ProbeError("the Z probe returned no [PRB:]")
    x, y, z, success = result
    if success != 1:
        raise ProbeError("the Z probe did not contact the work")
    _z_command(session, actor, "G92 Z0", "offset")
    _z_command(session, actor, safe_line)
    offsets = session.command("$#", actor=actor, subsystem="probe")
    machine = session.machine
    session.record(
        "z_probe_end",
        subsystem="probe",
        actor=actor,
        payload={
            "contact": [x, y, z],
            "g92": _g92_line(offsets),
            "position": None if machine.position is None else list(machine.position),
        },
    )
    return z


def probe_z(session: Session, config: ProbeConfig, *, actor: str = "probe") -> float:
    """Probe one Z contact, set a temporary ``G92 Z0`` and retract (plan 006 D-8)."""
    _require_idle(session, "probe-z", actor)
    machine = session.machine
    session.record(
        "z_probe_start",
        subsystem="probe",
        actor=actor,
        payload={
            "safe_z_mm": config.safe_z_mm,
            "probe_depth_mm": config.probe_depth_mm,
            "probe_feed_mm_min": config.probe_feed_mm_min,
            "position": None if machine.position is None else list(machine.position),
        },
    )
    try:
        return _run_z_probe(session, actor, config)
    except ProbeError as exc:
        _abort_z(session, actor, str(exc))
        raise


__all__ = [
    "Border",
    "ProbeError",
    "ProbePlan",
    "ProbePoint",
    "ProbeResult",
    "ProbeStep",
    "build_probe_plan",
    "probe_z",
    "run_probe",
]
