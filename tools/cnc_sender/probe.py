"""Build and run a Candle-compatible probing grid on one session.

The lower-left grid corner is probed first as the reference; every stored value
is a Z delta from it.
The shared probe-motion executor holds the firmware no-XY lock around every Z
probe segment, releases it only after confirmed Idle at safe Z with an inactive
probe pin, serializes every motion by polling status at 20 Hz and aborts with
no map or ``G92`` on a guard, alarm, error or gap (plan 016 D-1..D-4).
"""

from __future__ import annotations

import contextlib
import math
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from harness.common.hashing import sha256_bytes
from tools.cnc_sender.job import JobPlan
from tools.cnc_sender.limits_config import LimitsConfig
from tools.cnc_sender.mapfile import CandleMap, write_map
from tools.cnc_sender.probe_config import ProbeConfig, validate_probe_limits
from tools.cnc_sender.protocol import StatusReport
from tools.cnc_sender.session import (
    PROBE_TELEMETRY_HZ,
    MachineResetError,
    Session,
    SessionCancelledError,
    SessionError,
)
from tools.cnc_sender.state import parse_work_offset

_PRB = re.compile(
    r"\[PRB:([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)),"
    r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)),"
    r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))"
    r"(?:,[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))?:([01])\]"
)
_MOVING = frozenset({"Run", "Jog", "Home"})
_SAFE_Z_TOLERANCE = 0.001
_WCO_REFRESH_POLLS = 12
_TELEMETRY_INTERVAL = 1.0 / PROBE_TELEMETRY_HZ
_AXIS_VALUE = re.compile(r"([XYZ])\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))", re.IGNORECASE)
_FEED_VALUE = re.compile(r"(?<![A-Za-z])F\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))", re.IGNORECASE)
_XY_WORD = re.compile(r"([XY])([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))", re.IGNORECASE)
_XY_MOTION = re.compile(r"(?<![A-Za-z])[XY]\s*[+-]?(?:[0-9]|\.)", re.IGNORECASE)

_OPERATION_Z = "probe-z"
_OPERATION_MAP = "heightmap"
MIN_RETRACT_MM = 1
MAX_RETRACT_MM = 100
DEFAULT_RETRACT_MM = 2


class ProbeError(ValueError):
    """The probing cycle cannot produce a safe, complete map."""


@dataclass(frozen=True)
class Border:
    x: float
    y: float
    width: float
    height: float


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
    retract_mm: int | None = None


@dataclass(frozen=True)
class ProbePlan:
    config: ProbeConfig
    border: Border
    reference: ProbePoint
    points: tuple[ProbePoint, ...]
    steps: tuple[ProbeStep, ...]
    retract_mm: int | None = None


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


def validate_retract_mm(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProbeError(
            f"retract lift must be an integer between {MIN_RETRACT_MM} and {MAX_RETRACT_MM} mm"
        )
    if not MIN_RETRACT_MM <= value <= MAX_RETRACT_MM:
        raise ProbeError(
            f"retract lift {value} mm is outside {MIN_RETRACT_MM}..{MAX_RETRACT_MM} mm"
        )
    return value


def _points(config: ProbeConfig, border: Border) -> tuple[ProbePoint, ...]:
    step_x = border.width / (config.grid_points_x - 1)
    step_y = border.height / (config.grid_points_y - 1)
    points: list[ProbePoint] = []
    index = 0
    for row in range(config.grid_points_y):
        columns = range(config.grid_points_x)
        if row % 2 == 1:
            columns = range(config.grid_points_x - 1, -1, -1)
        for column in columns:
            points.append(
                ProbePoint(
                    index=index,
                    kind="reference" if index == 0 else "grid",
                    row=row,
                    column=column,
                    x=border.x + step_x * column,
                    y=border.y + step_y * row,
                )
            )
            index += 1
    return tuple(points)


def build_probe_plan(
    config: ProbeConfig,
    border: Border,
    *,
    retract_mm: int | None = None,
) -> ProbePlan:
    """Create the reference plus serpentine grid program with safe Z first."""
    _validate_border(border)
    lift = None if retract_mm is None else validate_retract_mm(retract_mm)
    points = _points(config, border)
    feed = _mm(config.probe_feed_mm_min)
    depth = _mm(config.probe_depth_mm)
    safe_line = _safe_z_line(config)
    reference = points[0]

    def retract_step(point: ProbePoint | None) -> ProbeStep:
        if lift is None:
            return ProbeStep("move", safe_line, point)
        return ProbeStep("retract", "", point, lift)

    steps: list[ProbeStep] = [
        ProbeStep("setup", f"G21 G90 G94 F{feed}"),
        ProbeStep("move", safe_line),
        ProbeStep("move", f"G0 X{_mm(reference.x)} Y{_mm(reference.y)}"),
        ProbeStep("probe", f"G38.2 Z{depth} F{feed}", reference),
        retract_step(None),
    ]
    for point in points[1:]:
        steps.append(ProbeStep("move", f"G0 X{_mm(point.x)} Y{_mm(point.y)}", point))
        steps.append(ProbeStep("probe", f"G38.2 Z{depth} F{feed}", point))
        steps.append(retract_step(point))
    return ProbePlan(
        config=config,
        border=border,
        reference=reference,
        points=points,
        steps=tuple(steps),
        retract_mm=lift,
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


def _has_xy_word(line: str) -> bool:
    return _XY_MOTION.search(line) is not None


def _axis_map(line: str) -> dict[str, float]:
    return {match.group(1).upper(): float(match.group(2)) for match in _AXIS_VALUE.finditer(line)}


def _classify_line(line: str) -> str:
    stripped = line.strip()
    if not stripped:
        raise ProbeError("empty probe line")
    tokens = stripped.upper().split()
    head = tokens[0]
    axes = _axis_map(stripped)
    if head in {"$#", "$P=1", "$P=0"}:
        if len(tokens) != 1:
            raise ProbeError(f"unsupported probe system line '{line}'")
        return "query" if head == "$#" else "lock"
    if head in {"G0", "G1", "G38.2", "G92"}:
        return _classify_gcode_line(head, axes, line)
    if head == "G21":
        if axes or not {"G21", "G90", "G94"}.issubset(set(tokens)):
            raise ProbeError(f"unsupported probe setup line '{line}'")
        return "setup"
    raise ProbeError(f"unsupported probe line '{line}'")


def _classify_gcode_line(head: str, axes: dict[str, float], line: str) -> str:
    if head == "G0":
        if set(axes) == {"Z"}:
            return "z_rapid"
        if set(axes) - {"X", "Y"} or not axes:
            raise ProbeError(f"probe G0 must move only X/Y or Z: '{line}'")
        return "xy_move"
    if head in {"G1", "G38.2"}:
        if set(axes) != {"Z"}:
            raise ProbeError(f"probe {head} must target only Z: '{line}'")
        return "z_move" if head == "G1" else "probe"
    if set(axes) != {"Z"} or axes["Z"] != 0.0:
        raise ProbeError(f"probe G92 must zero only Z: '{line}'")
    return "g92"


def _validate_feed(
    line: str,
    kind: str,
    config: ProbeConfig,
    limits: LimitsConfig,
) -> None:
    feed_match = _FEED_VALUE.search(line)
    if kind == "z_rapid":
        if feed_match is not None:
            raise ProbeError(f"unexpected feed word on probe line '{line}'")
        return
    if kind not in {"setup", "z_move", "probe"}:
        if feed_match is not None:
            raise ProbeError(f"unexpected feed word on probe line '{line}'")
        return
    if feed_match is None:
        raise ProbeError(f"probe line requires an F feed: '{line}'")
    feed = float(feed_match.group(1))
    if not math.isfinite(feed) or feed <= 0:
        raise ProbeError(f"probe feed must be positive and finite: '{line}'")
    if feed > limits.max_probe_feed_z_mm_min:
        raise ProbeError(
            f"probe feed {feed:g} exceeds max_probe_feed_z_mm_min "
            f"{limits.max_probe_feed_z_mm_min:g}"
        )
    if abs(feed - config.probe_feed_mm_min) > 1e-6:
        raise ProbeError(
            f"probe feed {feed:g} does not match profile feed {config.probe_feed_mm_min:g}"
        )


def _validate_target(
    line: str,
    kind: str,
    config: ProbeConfig,
    expected_z: float | None = None,
) -> None:
    if kind not in {"z_move", "z_rapid", "probe"}:
        return
    axes = _axis_map(line)
    if kind == "probe":
        expected = config.probe_depth_mm
    elif expected_z is None:
        expected = config.safe_z_mm
    else:
        expected = expected_z
    if abs(axes["Z"] - expected) > 1e-6:
        label = "Z move target" if kind != "probe" else "probe target"
        if kind == "probe":
            raise ProbeError(
                f"{label} {axes['Z']:g} is not the profile probe_depth_mm {expected:g}"
            )
        if expected_z is None:
            raise ProbeError(f"{label} {axes['Z']:g} is not the profile safe_z_mm {expected:g}")
        raise ProbeError(f"{label} {axes['Z']:g} is not the expected Z {expected:g}")


@dataclass
class _TelemetryStats:
    count: int = 0
    first_activated_seq: int | None = None
    last_inactive_seq: int | None = None
    stop_seq: int | None = None
    _last_inactive_before: int | None = None

    def observe(self, status: StatusReport) -> None:
        self.count += 1
        seq = self.count
        active = "P" in status.pins
        if active:
            if self.first_activated_seq is None:
                self.first_activated_seq = seq
                self.last_inactive_seq = self._last_inactive_before
        elif self.first_activated_seq is None:
            self._last_inactive_before = seq
        if status.state == "Idle":
            self.stop_seq = seq

    def snapshot(self) -> dict[str, object]:
        last_inactive = (
            self.last_inactive_seq
            if self.first_activated_seq is not None
            else self._last_inactive_before
        )
        return {
            "telemetry_count": self.count,
            "first_activated_seq": self.first_activated_seq,
            "last_inactive_seq": last_inactive,
            "stop_seq": self.stop_seq,
        }


class _ProbeExecutor:
    """One shared probe-motion executor with lock, completion and telemetry."""

    def __init__(
        self,
        session: Session,
        config: ProbeConfig,
        limits: LimitsConfig,
        *,
        operation: str,
        actor: str,
        allow_xy: bool,
    ) -> None:
        validate_probe_limits(config, limits)
        self._session = session
        self._config = config
        self._limits = limits
        self._operation = operation
        self._actor = actor
        self._allow_xy = allow_xy
        self._locked = False
        self._last_status: StatusReport | None = None
        self._last_wco: tuple[float, ...] | None = None
        self._expected_z = config.safe_z_mm
        self._expected_label = "safe_z_mm"
        self.telemetry = _TelemetryStats()

    @property
    def locked(self) -> bool:
        return self._locked

    def check_ready(self, action: str) -> None:
        try:
            state = self._session.poll_status(actor=self._actor)
        except (SessionCancelledError, MachineResetError):
            raise
        except SessionError as exc:
            raise ProbeError(f"{action} precondition failed: {exc}") from exc
        if state.state != "Idle":
            raise ProbeError(f"{action} requires Idle, machine is {state.state}")
        if not self._session.position_homed:
            raise ProbeError(
                f"{action} requires a referenced position frame after a reset; run homing first"
            )
        if state.probe_triggered:
            raise ProbeError(f"{action} requires an inactive probe pin")

    def _metadata(self, step: int, point_index: int | None, kind: str) -> dict[str, object]:
        metadata: dict[str, object] = {
            "probe_kind": kind,
            "probe_operation": self._operation,
            "probe_step": step,
        }
        if point_index is not None:
            metadata["probe_index"] = point_index
        return metadata

    def _validate_line(
        self,
        line: str,
        *,
        z_upward: bool | None = None,
        expected_z: float | None = None,
    ) -> str:
        kind = _classify_line(line)
        xy_word = _has_xy_word(line)
        if kind == "xy_move" and not self._allow_xy:
            raise ProbeError(f"single Z probe prohibits X/Y line '{line}'")
        if self._locked:
            if xy_word:
                raise ProbeError(f"probe lock is active; refusing X/Y line '{line}' before write")
            if kind not in {"z_move", "z_rapid", "probe", "g92", "query", "lock"}:
                raise ProbeError(
                    f"probe line '{line}' is not allowed while the probe lock is active"
                )
        if kind in {"z_move", "z_rapid", "probe"} and not self._locked:
            raise ProbeError(f"Z probe motion requires the active probe lock: '{line}'")
        if kind == "z_rapid" and z_upward is not True:
            raise ProbeError(f"rapid Z move is allowed only upward: '{line}'")
        if kind == "setup" and self._locked:
            raise ProbeError(f"probe setup is not allowed while locked: '{line}'")
        _validate_feed(line, kind, self._config, self._limits)
        _validate_target(line, kind, self._config, expected_z)
        return kind

    def _command(
        self,
        line: str,
        *,
        step: int,
        point_index: int | None,
        kind: str,
    ) -> tuple[str, ...]:
        metadata = self._metadata(step, point_index, kind)
        try:
            return self._session.command(
                line,
                actor=self._actor,
                subsystem="probe",
                metadata=metadata,
            )
        except (SessionCancelledError, MachineResetError):
            raise
        except SessionError as exc:
            raise ProbeError(f"probe command failed: {exc}") from exc

    def _poll_telemetry(self, step: int, point_index: int | None) -> StatusReport:
        try:
            status = self._session.poll_probe_telemetry(
                operation=self._operation,
                step=step,
                point_index=point_index,
                actor=self._actor,
            )
        except (SessionCancelledError, MachineResetError):
            raise
        except SessionError as exc:
            raise ProbeError(f"probe status failed: {exc}") from exc
        if status.wco is not None:
            self._last_wco = status.wco
        self.telemetry.observe(status)
        self._last_status = status
        return status

    def _wait_completion(self, step: int, point_index: int | None) -> StatusReport:
        next_sample = time.monotonic()
        while True:
            delay = next_sample - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            status = self._poll_telemetry(step, point_index)
            next_sample = time.monotonic() + _TELEMETRY_INTERVAL
            if status.state == "Idle":
                if self._last_wco is None:
                    for _ in range(_WCO_REFRESH_POLLS):
                        status = self._poll_telemetry(step, point_index)
                        if status.state != "Idle":
                            raise ProbeError(f"probe motion restarted in state {status.state}")
                        if self._last_wco is not None:
                            break
                return status
            if status.state not in _MOVING:
                raise ProbeError(f"probe motion stopped in state {status.state}")

    def _fresh_status(self, context: str) -> StatusReport:
        try:
            status = self._session.poll_status_report(actor=self._actor)
        except (SessionCancelledError, MachineResetError):
            raise
        except SessionError as exc:
            raise ProbeError(f"{context} status failed: {exc}") from exc
        if status.wco is not None:
            self._last_wco = status.wco
        return status

    def _work_z(self, status: StatusReport) -> float | None:
        position = status.position
        if position is None or len(position) < 3:
            return None
        z_machine = float(position[2])
        if not math.isfinite(z_machine):
            return None
        wco = status.wco
        if wco is None:
            wco = self._last_wco
        if wco is None:
            wco = parse_work_offset(self._session.machine.baseline.get("$#", ()))
        if wco is not None and len(wco) >= 3 and math.isfinite(float(wco[2])):
            return z_machine - float(wco[2])
        return z_machine

    def _z_move_is_upward(self, line: str) -> bool:
        target = _axis_map(line)["Z"]
        status = self._fresh_status("Z move direction")
        current = self._work_z(status)
        if current is None:
            raise ProbeError("Z move direction requires a finite current Z position")
        return target > current + _SAFE_Z_TOLERANCE

    def send_command(
        self,
        line: str,
        *,
        step: int,
        point_index: int | None,
        kind: str,
    ) -> tuple[str, ...]:
        line_kind = self._validate_line(line)
        if line_kind in {"xy_move", "z_move", "z_rapid", "probe"}:
            raise ProbeError(f"motion line '{line}' requires send_motion")
        responses = self._command(line, step=step, point_index=point_index, kind=kind)
        error = _error_line(responses)
        if error is not None:
            raise ProbeError(f"probe line '{line}' returned {error}")
        if line_kind == "g92":
            self._last_wco = None
        return responses

    def send_motion(
        self,
        line: str,
        *,
        step: int,
        point_index: int | None,
        kind: str,
        expected_z: float | None = None,
    ) -> tuple[str, ...]:
        line_kind = _classify_line(line)
        z_upward: bool | None = None
        if line_kind in {"z_move", "z_rapid"}:
            z_upward = self._z_move_is_upward(line)
        if line_kind == "z_move" and z_upward:
            target = _axis_map(line)["Z"]
            line = f"G0 Z{_mm(target)}"
            line_kind = "z_rapid"
        line_kind = self._validate_line(line, z_upward=z_upward, expected_z=expected_z)
        if line_kind not in {"xy_move", "z_move", "z_rapid", "probe"}:
            raise ProbeError(f"line '{line}' is not a probe motion line")
        responses = self._command(line, step=step, point_index=point_index, kind=kind)
        error = _error_line(responses)
        if error is not None:
            raise ProbeError(f"probe line '{line}' returned {error}")
        self._wait_completion(step, point_index)
        return responses

    def acquire_lock(self) -> None:
        if self._locked:
            return
        try:
            self._session.set_probe_lock(True, actor=self._actor)
        except (SessionCancelledError, MachineResetError):
            raise
        except SessionError as exc:
            raise ProbeError(f"probe lock acquire failed: {exc}") from exc
        self._locked = True

    def _require_safe_status(self, context: str) -> None:
        status = self._last_status
        if status is None:
            raise ProbeError(f"{context} requires an observed status")
        if status.state != "Idle":
            raise ProbeError(f"{context} requires Idle, observed {status.state}")
        z_value = self._work_z(status)
        if z_value is None:
            raise ProbeError(f"{context} requires a finite position")
        if abs(z_value - self._expected_z) > _SAFE_Z_TOLERANCE + 1e-9:
            raise ProbeError(
                f"{context} requires Z at {self._expected_label} {self._expected_z:g}, "
                f"observed {z_value:g}"
            )
        if "P" in status.pins:
            raise ProbeError(f"{context} requires an inactive probe pin")

    def retract_after_contact(
        self,
        retract_mm: int,
        *,
        step: int,
        point_index: int | None,
        kind: str,
    ) -> None:
        if not self._locked:
            raise ProbeError("probe retract requires the active probe lock")
        status = self._last_status
        contact_z = None if status is None else self._work_z(status)
        if contact_z is None:
            raise ProbeError("probe retract requires the contacted work Z")
        target = float(_mm(contact_z + retract_mm))
        if not math.isfinite(target):
            raise ProbeError("probe retract target is not finite")
        line = f"G1 Z{_mm(target)} F{_mm(self._config.probe_feed_mm_min)}"
        self.send_motion(
            line,
            step=step,
            point_index=point_index,
            kind=kind,
            expected_z=target,
        )
        self._expected_z = target
        self._expected_label = "retract target"

    def require_safe_status(self, context: str) -> None:
        self._require_safe_status(context)

    def _validate_z_probe_start(self, status: StatusReport) -> None:
        if status.state != "Idle":
            raise ProbeError(f"Z probe start requires Idle, machine is {status.state}")
        if "P" in status.pins:
            raise ProbeError("Z probe start requires an inactive probe pin")
        z_value = self._work_z(status)
        if z_value is None:
            raise ProbeError("Z probe start requires a finite position")
        if z_value <= self._config.probe_depth_mm:
            raise ProbeError(
                f"Z probe start requires Z above probe_depth_mm "
                f"{self._config.probe_depth_mm:g}, observed {z_value:g}"
            )

    def require_z_probe_start(self) -> None:
        status = self._fresh_status("Z probe start")
        self._validate_z_probe_start(status)
        self._last_status = status

    def sample_z_probe_start(self) -> None:
        self._validate_z_probe_start(self._poll_telemetry(0, None))

    def require_before_probe(self) -> None:
        if not self._locked:
            raise ProbeError("probe contact requires the active probe lock")
        self._require_safe_status("probe contact")

    def require_before_xy(self) -> None:
        if not self._allow_xy:
            raise ProbeError("single Z probe prohibits X/Y positioning")
        self._require_safe_status("XY positioning")

    def release_lock(self, *, require_safe: bool = True) -> None:
        if not self._locked:
            return
        if require_safe:
            self._require_safe_status("probe lock release")
        try:
            self._session.set_probe_lock(False, actor=self._actor)
        except (SessionCancelledError, MachineResetError):
            raise
        except SessionError as exc:
            raise ProbeError(f"probe lock release failed: {exc}") from exc
        self._locked = False


def _recover(session: Session, actor: str) -> None:
    with contextlib.suppress(SessionError):
        session.clear_probe_failure()
        machine = session.machine
        alarm = machine.state == "Alarm"
        if machine.state in _MOVING:
            session.realtime(b"!", actor=actor)
        if alarm:
            session.command("$X", actor=actor, subsystem="probe")
        session.soft_reset("probe_fail", actor=actor)


def _abort(
    session: Session,
    actor: str,
    map_path: Path,
    reason: str,
    done: int,
    telemetry: Mapping[str, object],
) -> None:
    with contextlib.suppress(SessionError):
        session.record(
            "probe_fail",
            subsystem="probe",
            actor=actor,
            payload={
                "reason": reason,
                "map_path": str(map_path),
                "points_done": done,
                **telemetry,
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
    telemetry: Mapping[str, object],
) -> ProbeResult:
    if any(not math.isfinite(value) for row in values for value in row):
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
            **telemetry,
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
        raise ProbeError(f"probe line '{step.line}' returned no [PRB:]")
    x, y, z, success = result
    if not all(math.isfinite(value) for value in (x, y, z)):
        raise ProbeError("the probe report coordinates are not finite")
    if success != 1:
        raise ProbeError(f"probe point {point.index} did not contact the work")
    if point.kind == "reference":
        reference_z = z
        delta = 0.0
        if point.row is not None and point.column is not None:
            values[point.row][point.column] = delta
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


def _consume_plan_step(
    executor: _ProbeExecutor,
    session: Session,
    actor: str,
    index: int,
    step: ProbeStep,
    values: list[list[float]],
    reference_z: float | None,
    done: int,
    plan: ProbePlan,
) -> tuple[float | None, int]:
    point_index = None if step.point is None else step.point.index
    if step.kind == "retract":
        if step.retract_mm is None:
            raise ProbeError("a retract step has no retract amount")
        executor.retract_after_contact(
            step.retract_mm,
            step=index,
            point_index=point_index,
            kind=step.kind,
        )
        executor.require_safe_status("after Z retract")
        return reference_z, done
    line_kind = _classify_line(step.line)
    if line_kind == "setup":
        executor.send_command(step.line, step=index, point_index=point_index, kind=step.kind)
        return reference_z, done
    if line_kind == "xy_move":
        executor.require_before_xy()
        executor.release_lock(require_safe=True)
        executor.require_before_xy()
        executor.send_motion(step.line, step=index, point_index=point_index, kind=step.kind)
        executor.require_safe_status("after XY positioning")
        return reference_z, done
    if line_kind == "z_move":
        executor.acquire_lock()
        executor.send_motion(step.line, step=index, point_index=point_index, kind=step.kind)
        executor.require_safe_status("after Z safe move")
        return reference_z, done
    if line_kind == "probe":
        executor.acquire_lock()
        executor.require_before_probe()
        responses = executor.send_motion(
            step.line, step=index, point_index=point_index, kind=step.kind
        )
        return _consume_probe(session, actor, responses, step, values, reference_z, done, plan)
    raise ProbeError(f"unsupported probe plan step '{step.line}'")


def run_probe(
    session: Session,
    plan: ProbePlan,
    *,
    limits: LimitsConfig,
    map_path: Path,
    actor: str = "probe",
    progress: Callable[[int, int], None] | None = None,
    on_point: Callable[[int, int, float], None] | None = None,
) -> ProbeResult:
    """Probe the whole grid and write one map, or abort with no map."""
    executor = _ProbeExecutor(
        session,
        plan.config,
        limits,
        operation=_OPERATION_MAP,
        actor=actor,
        allow_xy=True,
    )
    executor.check_ready("probe")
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
            "retract_mm": plan.retract_mm,
        },
    )
    try:
        for index, step in enumerate(plan.steps):
            reference_z, done = _consume_plan_step(
                executor, session, actor, index, step, values, reference_z, done, plan
            )
            if progress is not None and step.kind == "probe":
                progress(done, len(plan.points))
            if on_point is not None and step.kind == "probe" and step.point is not None:
                point = step.point
                if point.row is not None and point.column is not None:
                    on_point(point.row, point.column, values[point.row][point.column])
        if reference_z is None:
            raise ProbeError("the reference probe did not complete")
        if executor.locked:
            executor.release_lock(require_safe=True)
        else:
            executor.require_safe_status("height map completion")
        return _write_map(
            session,
            actor,
            plan,
            values,
            map_path,
            done,
            executor.telemetry.snapshot(),
        )
    except SessionCancelledError:
        with contextlib.suppress(Exception):
            executor.release_lock(require_safe=True)
        raise
    except ProbeError as exc:
        _abort(
            session,
            actor,
            map_path,
            str(exc),
            done,
            executor.telemetry.snapshot(),
        )
        raise


def _g92_line(responses: tuple[str, ...]) -> str | None:
    return next((response for response in responses if response.startswith("[G92:")), None)


def _abort_z(
    session: Session,
    actor: str,
    reason: str,
    telemetry: Mapping[str, object],
) -> None:
    with contextlib.suppress(SessionError):
        session.record(
            "z_probe_fail",
            subsystem="probe",
            actor=actor,
            payload={"reason": reason, **telemetry},
        )
    _recover(session, actor)


def _run_z_probe(
    session: Session,
    executor: _ProbeExecutor,
    config: ProbeConfig,
    actor: str,
) -> float:
    feed = _mm(config.probe_feed_mm_min)
    safe_line = _safe_z_line(config)
    executor.acquire_lock()
    executor.sample_z_probe_start()
    responses = executor.send_motion(
        f"G38.2 Z{_mm(config.probe_depth_mm)} F{feed}",
        step=1,
        point_index=None,
        kind="probe",
    )
    result = _prb(responses)
    if result is None:
        raise ProbeError("the Z probe returned no [PRB:]")
    x, y, z, success = result
    if not all(math.isfinite(value) for value in (x, y, z)):
        raise ProbeError("the Z probe coordinates are not finite")
    if success != 1:
        raise ProbeError("the Z probe did not contact the work")
    executor.send_command("G92 Z0", step=2, point_index=None, kind="offset")
    executor.send_motion(safe_line, step=3, point_index=None, kind="retract")
    executor.release_lock(require_safe=True)
    offsets = executor.send_command("$#", step=4, point_index=None, kind="query")
    machine = session.machine
    session.record(
        "z_probe_end",
        subsystem="probe",
        actor=actor,
        payload={
            "contact": [x, y, z],
            "g92": _g92_line(offsets),
            "position": None if machine.position is None else list(machine.position),
            **executor.telemetry.snapshot(),
        },
    )
    return z


def probe_z(
    session: Session,
    config: ProbeConfig,
    *,
    limits: LimitsConfig,
    actor: str = "probe",
) -> float:
    """Probe one Z contact, set a temporary ``G92 Z0`` and retract (plan 006 D-8)."""
    executor = _ProbeExecutor(
        session,
        config,
        limits,
        operation=_OPERATION_Z,
        actor=actor,
        allow_xy=False,
    )
    executor.check_ready("probe-z")
    executor.require_z_probe_start()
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
        return _run_z_probe(session, executor, config, actor)
    except SessionCancelledError:
        with contextlib.suppress(Exception):
            executor.release_lock(require_safe=True)
        raise
    except ProbeError as exc:
        _abort_z(session, actor, str(exc), executor.telemetry.snapshot())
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
