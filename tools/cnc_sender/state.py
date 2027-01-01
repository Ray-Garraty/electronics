"""Project a machine state from the append-only event journal.

The journal is the single source of truth. This module never talks to a
transport; it turns recorded events into the machine view that preflight and
the diagnostics digest consume.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import cast

from harness.common.gcode_contract import GrblResponses
from tools.cnc_sender.events import Event
from tools.cnc_sender.limits_config import LimitsConfig
from tools.cnc_sender.protocol import (
    BufferState,
    ErrorResponse,
    GrblProtocol,
    GrblSettings,
    Message,
    Overrides,
    StatusReport,
)

BASELINE_COMMANDS = frozenset({"$I", "$$", "$#", "$G", "?"})
_HOLDING_STATES = frozenset({"Run", "Jog", "Home"})
_KNOWN_STATES = frozenset({"Idle", "Run", "Hold", "Jog", "Alarm", "Door", "Check", "Home", "Sleep"})
_POSITION_AXES = ("X", "Y", "Z")
_ALERT_LIMIT = 64
_JOB_RUNNING = frozenset({"running", "paused"})
_NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
_G54_LINE = re.compile(rf"^\[G54:({_NUMBER}),({_NUMBER}),({_NUMBER})\]$")
_G92_LINE = re.compile(rf"^\[G92:({_NUMBER}),({_NUMBER}),({_NUMBER})\]$")
_TLO_LINE = re.compile(rf"^\[TLO:({_NUMBER})\]$")


def parse_work_coordinates(lines: Iterable[str]) -> tuple[float, float, float] | None:
    for line in lines:
        match = _G54_LINE.fullmatch(line)
        if match is not None:
            return (float(match.group(1)), float(match.group(2)), float(match.group(3)))
    return None


def parse_work_offset(lines: Iterable[str]) -> tuple[float, float, float] | None:
    """Return the effective work offset ``G54 + G92 + TLO`` from ``$#`` lines."""
    raw = tuple(lines)
    g54 = parse_work_coordinates(raw)
    if g54 is None:
        return None
    g92 = (0.0, 0.0, 0.0)
    tlo = 0.0
    for line in raw:
        stripped = line.strip()
        g92_match = _G92_LINE.fullmatch(stripped)
        if g92_match is not None:
            g92 = (
                float(g92_match.group(1)),
                float(g92_match.group(2)),
                float(g92_match.group(3)),
            )
            continue
        tlo_match = _TLO_LINE.fullmatch(stripped)
        if tlo_match is not None:
            tlo = float(tlo_match.group(1))
    return (g54[0] + g92[0], g54[1] + g92[1], g54[2] + g92[2] + tlo)


@dataclass(frozen=True)
class LineError:
    code: str
    line: str
    corr_id: str | None
    cause: str
    checks: tuple[str, ...]
    known: bool


@dataclass(frozen=True)
class Alert:
    text: str
    source: str
    line_no: int | None
    seq: int


@dataclass(frozen=True)
class CheckSummary:
    name: str
    ok: bool
    detail: str
    warning: bool = False


@dataclass(frozen=True)
class JobState:
    status: str = "idle"
    file_sha256: str | None = None
    line_count: int = 0
    line_no: int = 0
    lines_sent: int = 0
    lines_skipped: int = 0
    check_mode: bool = False
    outcome: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class ProbeState:
    status: str = "idle"
    points_done: int = 0
    points_total: int = 0
    grid_x: int | None = None
    grid_y: int | None = None
    border: tuple[float, float, float, float] | None = None
    reference: tuple[float, float] | None = None
    reason: str | None = None
    runs: int = 0
    failures: int = 0


@dataclass(frozen=True)
class MapState:
    path: str | None = None
    sha256: str | None = None
    grid_x: int | None = None
    grid_y: int | None = None
    points_done: int = 0
    points_total: int = 0


@dataclass(frozen=True)
class TransformState:
    original_sha256: str | None = None
    map_sha256: str | None = None
    original_line_count: int = 0
    transformed_line_count: int = 0
    segments: int = 0
    uncorrected_z_moves: int = 0


@dataclass(frozen=True)
class MotionLimit:
    axis: str | None = None
    direction: int | None = None
    code: str | None = None
    position: tuple[float, ...] | None = None
    state: str | None = None


@dataclass(frozen=True)
class MotionState:
    status: str = "idle"
    action: str | None = None
    axis: str | None = None
    direction: int | None = None
    step: float | None = None
    feed: float | None = None
    outcome: str | None = None
    reason: str | None = None
    code: str | None = None
    duration_s: float | None = None
    position: tuple[float, ...] | None = None
    wco: tuple[float, ...] | None = None
    limit: MotionLimit | None = None
    contact: tuple[float, float, float] | None = None
    g92: str | None = None
    jogs: int = 0
    homes: int = 0
    probes: int = 0
    limit_hits: int = 0
    failures: int = 0


@dataclass(frozen=True)
class MachineState:
    state: str = "Unknown"
    substate: int | None = None
    settings: GrblSettings = field(default_factory=GrblSettings.empty)
    position: tuple[float, ...] | None = None
    position_kind: str | None = None
    spindle_rpm: float | None = None
    wco: tuple[float, ...] | None = None
    pins: frozenset[str] = frozenset()
    buffer: BufferState | None = None
    overrides: Overrides | None = None
    baseline: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    last_error: LineError | None = None
    messages: tuple[str, ...] = ()
    alarms: tuple[str, ...] = ()
    job: JobState = field(default_factory=JobState)
    probe: ProbeState = field(default_factory=ProbeState)
    map: MapState = field(default_factory=MapState)
    transform: TransformState = field(default_factory=TransformState)
    motion: MotionState = field(default_factory=MotionState)
    alerts: tuple[Alert, ...] = ()
    preflight: tuple[CheckSummary, ...] | None = None
    preflight_ok: bool | None = None
    gaps: int = 0
    gap_pending: bool = False
    reconnects: int = 0
    lines_sent: int = 0
    acks: int = 0
    errors: int = 0
    sessions: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "baseline", MappingProxyType(dict(self.baseline)))

    @property
    def known(self) -> bool:
        return self.state != "Unknown"

    @property
    def probe_triggered(self) -> bool:
        return "P" in self.pins


@dataclass
class _Accumulator:
    state: str = "Unknown"
    substate: int | None = None
    settings: GrblSettings = field(default_factory=GrblSettings.empty)
    position: tuple[float, ...] | None = None
    raw_position: tuple[float, ...] | None = None
    spindle_rpm: float | None = None
    axis_offsets: dict[int, float] = field(default_factory=dict[int, float])
    pending_snaps: dict[int, float] = field(default_factory=dict[int, float])
    limits: LimitsConfig | None = None
    position_kind: str | None = None
    wco: tuple[float, ...] | None = None
    pins: frozenset[str] = frozenset()
    buffer: BufferState | None = None
    overrides: Overrides | None = None
    baseline: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    last_error: LineError | None = None
    messages: list[str] = field(default_factory=list[str])
    alarms: list[str] = field(default_factory=list[str])
    job: JobState = field(default_factory=JobState)
    probe: ProbeState = field(default_factory=ProbeState)
    map: MapState = field(default_factory=MapState)
    transform: TransformState = field(default_factory=TransformState)
    motion: MotionState = field(default_factory=MotionState)
    alerts: list[Alert] = field(default_factory=list[Alert])
    preflight: tuple[CheckSummary, ...] | None = None
    preflight_ok: bool | None = None
    gaps: int = 0
    gap_pending: bool = False
    reconnects: int = 0
    lines_sent: int = 0
    acks: int = 0
    errors: int = 0
    sessions: int = 0


def _as_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _as_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _as_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _as_numbers(value: object, count: int) -> tuple[float, ...] | None:
    if not isinstance(value, list):
        return None
    items = cast(list[object], value)
    if len(items) != count:
        return None
    numbers: list[float] = []
    for item in items:
        if not isinstance(item, int | float) or isinstance(item, bool):
            return None
        numbers.append(float(item))
    return tuple(numbers)


def _as_float(value: object) -> float | None:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return None
    return float(value)


def _as_coords(value: object) -> tuple[float, ...] | None:
    if not isinstance(value, list):
        return None
    numbers: list[float] = []
    for item in cast(list[object], value):
        if not isinstance(item, int | float) or isinstance(item, bool):
            return None
        numbers.append(float(item))
    return tuple(numbers)


def _check_summaries(value: object) -> tuple[CheckSummary, ...] | None:
    if not isinstance(value, list):
        return None
    summaries: list[CheckSummary] = []
    for item in cast(list[object], value):
        if not isinstance(item, Mapping):
            continue
        record = cast(Mapping[str, object], item)
        name = _as_str(record.get("name"))
        ok = _as_bool(record.get("ok"))
        detail = _as_str(record.get("detail"))
        warning = _as_bool(record.get("warning")) is True
        if name is not None and ok is not None and detail is not None:
            summaries.append(CheckSummary(name=name, ok=ok, detail=detail, warning=warning))
    return tuple(summaries) if summaries else None


def _travel_mm(limits: LimitsConfig, axis: str) -> float | None:
    travel = {
        "X": limits.travel_x_mm,
        "Y": limits.travel_y_mm,
        "Z": limits.travel_z_mm,
    }[axis]
    if travel is None or travel <= 0:
        return None
    return travel


def _limit_snap(event: Event, limits: LimitsConfig | None) -> tuple[int, float] | None:
    if limits is None:
        return None
    axis = _as_str(event.payload.get("axis"))
    direction = _as_int(event.payload.get("direction"))
    if axis not in _POSITION_AXES or direction not in (-1, 1):
        return None
    if _as_str(event.payload.get("state")) == "soft_cancelled":
        return None
    if _as_str(event.payload.get("code")) == "ALARM:2":
        return None
    travel = _travel_mm(limits, axis)
    pulloff = limits.limit_pulloff_mm
    if travel is None or pulloff is None or pulloff <= 0:
        return None
    target = (0.0 if direction > 0 else -travel) - direction * pulloff
    return (_POSITION_AXES.index(axis), target)


def _apply_offsets(position: tuple[float, ...], offsets: Mapping[int, float]) -> tuple[float, ...]:
    return tuple(value + offsets.get(index, 0.0) for index, value in enumerate(position))


def _apply_status(acc: _Accumulator, status: StatusReport) -> None:
    if status.state in _KNOWN_STATES:
        acc.state = status.state
        acc.substate = status.substate
    else:
        acc.state = "Unknown"
        acc.substate = None
    acc.raw_position = status.position
    if status.position is None:
        acc.position = None
    else:
        for index, target in list(acc.pending_snaps.items()):
            if index < len(status.position):
                acc.axis_offsets[index] = target - status.position[index]
            del acc.pending_snaps[index]
        acc.position = _apply_offsets(status.position, acc.axis_offsets)
    acc.position_kind = status.position_kind
    if status.spindle is not None:
        acc.spindle_rpm = status.spindle
    if status.wco is not None:
        acc.wco = status.wco
    acc.pins = status.pins
    acc.buffer = status.buffer or acc.buffer
    acc.overrides = status.overrides or acc.overrides


def _apply_error(acc: _Accumulator, error: ErrorResponse) -> None:
    diagnostic = error.diagnostic
    acc.last_error = LineError(
        code=error.code,
        line=error.line or "",
        corr_id=error.corr_id,
        cause="unknown" if diagnostic is None else diagnostic.cause,
        checks=() if diagnostic is None else diagnostic.checks,
        known=diagnostic is not None,
    )
    acc.errors += 1
    if error.kind == "ALARM":
        acc.state = "Alarm"
        acc.substate = error.number
        acc.alarms.append(error.code)


def _apply_ack(acc: _Accumulator, protocol: GrblProtocol, event: Event) -> None:
    line = _as_str(event.payload.get("line"))
    response = event.payload.get("response")
    if line is None or not isinstance(response, list):
        return
    lines = tuple(str(item) for item in cast(list[object], response))
    if line in BASELINE_COMMANDS:
        acc.baseline[line] = lines
        if acc.baseline.keys() >= BASELINE_COMMANDS:
            acc.gap_pending = False
    for raw in lines:
        parsed = protocol.consume(raw)
        if isinstance(parsed, StatusReport):
            _apply_status(acc, parsed)
        elif isinstance(parsed, Message):
            acc.messages.append(parsed.text)
        elif isinstance(parsed, ErrorResponse):
            _apply_error(acc, parsed)
    acc.settings = protocol.settings


def _apply_line_error(acc: _Accumulator, event: Event, responses: GrblResponses | None) -> None:
    code = _as_str(event.payload.get("code"))
    if code is None:
        return
    line = _as_str(event.payload.get("line")) or ""
    cause = _as_str(event.payload.get("cause")) or "unknown"
    raw_checks = event.payload.get("checks")
    checks = (
        tuple(str(item) for item in cast(list[object], raw_checks))
        if isinstance(raw_checks, list)
        else ()
    )
    known = cause != "unknown"
    if responses is not None and not known:
        diagnostic = responses.responses.get(code)
        if diagnostic is not None:
            cause = diagnostic.cause
            checks = diagnostic.checks
            known = True
    acc.last_error = LineError(
        code=code,
        line=line,
        corr_id=event.corr_id,
        cause=cause,
        checks=checks,
        known=known,
    )
    acc.errors += 1
    if code.startswith("ALARM:"):
        acc.state = "Alarm"
        number = _as_int(event.payload.get("number"))
        acc.substate = number if number is not None else acc.substate
        acc.alarms.append(code)


def _apply_buffer(acc: _Accumulator, event: Event) -> None:
    blocks = _as_int(event.payload.get("blocks_available"))
    rx_bytes = _as_int(event.payload.get("rx_bytes_available"))
    if blocks is None or rx_bytes is None:
        return
    acc.buffer = BufferState(blocks_available=blocks, rx_bytes_available=rx_bytes)


def _apply_realtime(acc: _Accumulator, event: Event) -> None:
    byte = _as_str(event.payload.get("byte"))
    if byte == "21" and acc.state in _HOLDING_STATES:
        acc.state = "Hold"
        acc.substate = None
    elif byte == "7e" and acc.state == "Hold":
        acc.state = "Run"
        acc.substate = None
    elif byte == "18":
        acc.state = "Unknown"
        acc.substate = None


Handler = Callable[[_Accumulator, GrblProtocol, Event, GrblResponses | None], GrblProtocol]


def _on_line_sent(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.lines_sent += 1
    if event.subsystem == "job" and acc.job.status in _JOB_RUNNING:
        line_no = _as_int(event.payload.get("line_no"))
        if line_no is not None:
            acc.job = replace(
                acc.job,
                line_no=line_no,
                lines_sent=acc.job.lines_sent + 1,
            )
    return protocol


def _on_ack(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.acks += 1
    _apply_ack(acc, protocol, event)
    return protocol


def _on_line_error(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    _apply_line_error(acc, event, responses)
    return protocol


def _on_buffer(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    _apply_buffer(acc, event)
    return protocol


def _on_realtime(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    _apply_realtime(acc, event)
    return protocol


def _on_job_start(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    line_count = _as_int(event.payload.get("line_count"))
    acc.job = JobState(
        status="running",
        file_sha256=_as_str(event.payload.get("file_sha256")),
        line_count=line_count if line_count is not None else 0,
        check_mode=bool(_as_bool(event.payload.get("check_mode"))),
    )
    return protocol


def _on_job_end(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    outcome = _as_str(event.payload.get("outcome")) or "failed"
    status = "completed" if outcome == "completed" else outcome
    if status not in {"completed", "aborted", "failed"}:
        status = "failed"
    line_no = _as_int(event.payload.get("last_line_no"))
    lines_sent = _as_int(event.payload.get("lines_sent"))
    lines_skipped = _as_int(event.payload.get("lines_skipped"))
    acc.job = replace(
        acc.job,
        status=status,
        outcome=outcome,
        reason=_as_str(event.payload.get("reason")),
        line_no=acc.job.line_no if line_no is None else line_no,
        lines_sent=acc.job.lines_sent if lines_sent is None else lines_sent,
        lines_skipped=acc.job.lines_skipped if lines_skipped is None else lines_skipped,
    )
    return protocol


def _on_job_pause(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.job = replace(acc.job, status="paused")
    return protocol


def _on_job_resume(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    if acc.job.status == "paused":
        acc.job = replace(acc.job, status="running")
    return protocol


def _on_job_abort(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.job = replace(
        acc.job,
        status="aborted",
        reason=_as_str(event.payload.get("reason")),
    )
    return protocol


def _on_alert(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    text = _as_str(event.payload.get("text"))
    if text is None:
        return protocol
    acc.alerts.append(
        Alert(
            text=text,
            source=_as_str(event.payload.get("source")) or "file",
            line_no=_as_int(event.payload.get("line_no")),
            seq=event.seq,
        )
    )
    if len(acc.alerts) > _ALERT_LIMIT:
        del acc.alerts[:-_ALERT_LIMIT]
    return protocol


def _on_preflight(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    ok = _as_bool(event.payload.get("ok"))
    if ok is not None:
        acc.preflight_ok = ok
    summaries = _check_summaries(event.payload.get("checks"))
    if summaries is not None:
        acc.preflight = summaries
    return protocol


def _on_probe_start(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    grid = _as_numbers(event.payload.get("grid"), 2)
    border = _as_numbers(event.payload.get("border"), 4)
    reference = _as_numbers(event.payload.get("reference"), 2)
    acc.probe = ProbeState(
        status="running",
        points_total=_as_int(event.payload.get("points_total")) or 0,
        grid_x=None if grid is None else int(grid[0]),
        grid_y=None if grid is None else int(grid[1]),
        border=None if border is None else (border[0], border[1], border[2], border[3]),
        reference=None if reference is None else (reference[0], reference[1]),
        runs=acc.probe.runs + 1,
    )
    return protocol


def _on_probe_point(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    done = _as_int(event.payload.get("points_done"))
    total = _as_int(event.payload.get("points_total"))
    acc.probe = replace(
        acc.probe,
        status="running",
        points_done=acc.probe.points_done if done is None else done,
        points_total=acc.probe.points_total if total is None else total,
    )
    return protocol


def _on_probe_end(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    done = _as_int(event.payload.get("points_done"))
    total = _as_int(event.payload.get("points_total"))
    probe = replace(
        acc.probe,
        status="completed",
        points_done=acc.probe.points_done if done is None else done,
        points_total=acc.probe.points_total if total is None else total,
        reason=None,
    )
    acc.probe = probe
    acc.map = MapState(
        path=_as_str(event.payload.get("map_path")),
        sha256=_as_str(event.payload.get("map_sha256")),
        grid_x=probe.grid_x,
        grid_y=probe.grid_y,
        points_done=probe.points_done,
        points_total=probe.points_total,
    )
    return protocol


def _on_probe_fail(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    done = _as_int(event.payload.get("points_done"))
    acc.probe = replace(
        acc.probe,
        status="failed",
        points_done=acc.probe.points_done if done is None else done,
        reason=_as_str(event.payload.get("reason")),
        failures=acc.probe.failures + 1,
    )
    return protocol


def _on_transform(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.transform = TransformState(
        original_sha256=_as_str(event.payload.get("original_sha256")),
        map_sha256=_as_str(event.payload.get("map_sha256")),
        original_line_count=_as_int(event.payload.get("original_line_count")) or 0,
        transformed_line_count=_as_int(event.payload.get("transformed_line_count")) or 0,
        segments=_as_int(event.payload.get("segments")) or 0,
        uncorrected_z_moves=_as_int(event.payload.get("uncorrected_z_moves")) or 0,
    )
    return protocol


def _motion_position(event: Event) -> tuple[float, ...] | None:
    return _as_coords(event.payload.get("position"))


def _on_jog_start(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.motion = replace(
        acc.motion,
        status="running",
        action="jog",
        axis=_as_str(event.payload.get("axis")),
        direction=_as_int(event.payload.get("direction")),
        step=_as_float(event.payload.get("step")),
        feed=_as_float(event.payload.get("feed")),
        outcome=None,
        reason=None,
        position=_motion_position(event),
        jogs=acc.motion.jogs + 1,
    )
    return protocol


def _on_jog_end(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    outcome = _as_str(event.payload.get("outcome"))
    status = "limit" if outcome == "limit" else (outcome or "completed")
    acc.motion = replace(
        acc.motion,
        status=status,
        action="jog",
        outcome=outcome,
        reason=_as_str(event.payload.get("reason")),
        position=_motion_position(event),
    )
    return protocol


def _on_jog_cancel(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.motion = replace(
        acc.motion,
        status="cancelled",
        action="jog",
        outcome="cancelled",
        position=_motion_position(event),
    )
    return protocol


def _on_limit_hit(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    position = acc.position if acc.position is not None else _motion_position(event)
    snap = _limit_snap(event, acc.limits)
    if snap is not None:
        index, target = snap
        if position is not None and index < len(position):
            corrected = list(position)
            corrected[index] = target
            position = tuple(corrected)
        if acc.position is not None and index < len(acc.position):
            corrected_position = list(acc.position)
            corrected_position[index] = target
            acc.position = tuple(corrected_position)
        acc.pending_snaps[index] = target
    acc.motion = replace(
        acc.motion,
        status="limit",
        code=_as_str(event.payload.get("code")),
        position=position,
        limit=MotionLimit(
            axis=_as_str(event.payload.get("axis")),
            direction=_as_int(event.payload.get("direction")),
            code=_as_str(event.payload.get("code")),
            position=position,
            state=_as_str(event.payload.get("state")),
        ),
        limit_hits=acc.motion.limit_hits + 1,
    )
    return protocol


def _on_work_zero(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.motion = replace(
        acc.motion,
        status="completed",
        action="work-zero",
        outcome="completed",
        position=_motion_position(event),
    )
    return protocol


def _on_goto_work_start(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.motion = replace(
        acc.motion,
        status="running",
        action="goto-work",
        outcome=None,
        position=_motion_position(event),
    )
    return protocol


def _on_goto_work_end(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    outcome = _as_str(event.payload.get("outcome")) or "completed"
    acc.motion = replace(
        acc.motion,
        status=outcome,
        action="goto-work",
        outcome=outcome,
        reason=_as_str(event.payload.get("reason")),
        position=_motion_position(event),
    )
    return protocol


def _on_z_probe_start(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.motion = replace(
        acc.motion,
        status="running",
        action="probe-z",
        outcome=None,
        position=_motion_position(event),
    )
    return protocol


def _on_z_probe_end(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.motion = replace(
        acc.motion,
        status="completed",
        action="probe-z",
        outcome="completed",
        contact=cast(
            tuple[float, float, float] | None, _as_numbers(event.payload.get("contact"), 3)
        ),
        g92=_as_str(event.payload.get("g92")),
        position=_motion_position(event),
        probes=acc.motion.probes + 1,
    )
    return protocol


def _on_z_probe_fail(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.motion = replace(
        acc.motion,
        status="failed",
        action="probe-z",
        outcome="failed",
        reason=_as_str(event.payload.get("reason")),
        failures=acc.motion.failures + 1,
    )
    return protocol


def _on_home_start(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.motion = replace(
        acc.motion,
        status="running",
        action="home",
        outcome=None,
        position=_motion_position(event),
        wco=_as_coords(event.payload.get("wco")),
    )
    return protocol


def _clear_position_correction(acc: _Accumulator) -> None:
    acc.axis_offsets.clear()
    acc.pending_snaps.clear()


def _on_home_end(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    _clear_position_correction(acc)
    acc.motion = replace(
        acc.motion,
        status="completed",
        action="home",
        outcome="completed",
        duration_s=_as_float(event.payload.get("duration_s")),
        position=_motion_position(event),
        wco=_as_coords(event.payload.get("wco")),
        homes=acc.motion.homes + 1,
    )
    return protocol


def _on_home_fail(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    _clear_position_correction(acc)
    acc.motion = replace(
        acc.motion,
        status="failed",
        action="home",
        outcome="failed",
        reason=_as_str(event.payload.get("reason")),
        code=_as_str(event.payload.get("code")),
        duration_s=_as_float(event.payload.get("duration_s")),
        position=_motion_position(event),
        wco=_as_coords(event.payload.get("wco")),
        failures=acc.motion.failures + 1,
    )
    return protocol


def _reset_machine(acc: _Accumulator) -> None:
    acc.state = "Unknown"
    acc.substate = None
    acc.settings = GrblSettings.empty()
    acc.position = None
    acc.position_kind = None
    acc.spindle_rpm = None
    acc.wco = None
    acc.pins = frozenset()
    acc.buffer = None
    acc.overrides = None
    acc.baseline.clear()
    acc.gap_pending = False
    acc.last_error = None
    acc.messages.clear()
    acc.alarms.clear()
    acc.preflight = None
    acc.preflight_ok = None
    acc.motion = MotionState()
    acc.raw_position = None
    _clear_position_correction(acc)


def _on_session_start(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.sessions += 1
    _reset_machine(acc)
    acc.job = JobState()
    acc.probe = ProbeState()
    acc.map = MapState()
    return GrblProtocol(responses)


def _on_gap(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.gaps += 1
    _reset_machine(acc)
    acc.gap_pending = True
    return GrblProtocol(responses)


def _on_reconnect(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.reconnects += 1
    return protocol


_EVENT_HANDLERS: dict[str, Handler] = {
    "line_sent": _on_line_sent,
    "ack": _on_ack,
    "line_error": _on_line_error,
    "buffer_accounting": _on_buffer,
    "realtime_cmd": _on_realtime,
    "session_start": _on_session_start,
    "gap": _on_gap,
    "reconnect": _on_reconnect,
    "job_start": _on_job_start,
    "job_end": _on_job_end,
    "job_pause": _on_job_pause,
    "job_resume": _on_job_resume,
    "job_abort": _on_job_abort,
    "alert": _on_alert,
    "preflight": _on_preflight,
    "probe_start": _on_probe_start,
    "probe_point": _on_probe_point,
    "probe_end": _on_probe_end,
    "probe_fail": _on_probe_fail,
    "transform_applied": _on_transform,
    "jog_start": _on_jog_start,
    "jog_end": _on_jog_end,
    "jog_cancel": _on_jog_cancel,
    "limit_hit": _on_limit_hit,
    "work_zero": _on_work_zero,
    "goto_work_start": _on_goto_work_start,
    "goto_work_end": _on_goto_work_end,
    "z_probe_start": _on_z_probe_start,
    "z_probe_end": _on_z_probe_end,
    "z_probe_fail": _on_z_probe_fail,
    "home_start": _on_home_start,
    "home_end": _on_home_end,
    "home_fail": _on_home_fail,
}


def project_events(
    events: Iterable[Event],
    *,
    responses: GrblResponses | None = None,
    limits: LimitsConfig | None = None,
) -> MachineState:
    acc = _Accumulator(limits=limits)
    protocol = GrblProtocol(responses)
    for event in events:
        handler = _EVENT_HANDLERS.get(event.type)
        if handler is not None:
            protocol = handler(acc, protocol, event, responses)
    return MachineState(
        state=acc.state,
        substate=acc.substate,
        settings=acc.settings,
        position=acc.position,
        position_kind=acc.position_kind,
        spindle_rpm=acc.spindle_rpm,
        wco=acc.wco,
        pins=acc.pins,
        buffer=acc.buffer,
        overrides=acc.overrides,
        baseline=acc.baseline,
        last_error=acc.last_error,
        messages=tuple(acc.messages),
        alarms=tuple(acc.alarms),
        job=acc.job,
        probe=acc.probe,
        map=acc.map,
        transform=acc.transform,
        motion=acc.motion,
        alerts=tuple(acc.alerts),
        preflight=acc.preflight,
        preflight_ok=acc.preflight_ok,
        gaps=acc.gaps,
        gap_pending=acc.gap_pending,
        reconnects=acc.reconnects,
        lines_sent=acc.lines_sent,
        acks=acc.acks,
        errors=acc.errors,
        sessions=acc.sessions,
    )


__all__ = [
    "BASELINE_COMMANDS",
    "Alert",
    "CheckSummary",
    "JobState",
    "LineError",
    "MachineState",
    "MapState",
    "MotionLimit",
    "MotionState",
    "ProbeState",
    "TransformState",
    "parse_work_coordinates",
    "parse_work_offset",
    "project_events",
]
