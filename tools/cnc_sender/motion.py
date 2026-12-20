"""Manual motion primitives: discrete jog, jog cancel and the limit guard.

A limit switch is a normal event (plan 006 D-2..D-4): the firmware may latch
``Alarm``, the session clears it once, the guard blocks only the direction that
hit the switch while ``Pn`` reports the axis, and no action homes, retries or
changes an offset.
"""

from __future__ import annotations

import contextlib
import math
import time
from collections.abc import Callable
from weakref import WeakKeyDictionary

from tools.cnc_sender.limits_config import LimitsConfig
from tools.cnc_sender.protocol import GrblSettings
from tools.cnc_sender.session import Session, SessionError
from tools.cnc_sender.state import BASELINE_COMMANDS, MachineState, parse_work_coordinates

JOG_STEPS: tuple[float, ...] = (0.01, 0.1, 1.0, 10.0)
_AXES = ("X", "Y", "Z")
_DIRECTIONS = frozenset({-1, 1})


class MotionError(ValueError):
    """A manual motion request is invalid or the machine is not idle."""


class MotionCancelledError(MotionError):
    """The operator cancelled the motion before it reached Idle."""


_blocks: WeakKeyDictionary[Session, dict[str, int]] = WeakKeyDictionary()


def _axis(value: str) -> str:
    axis = value.strip().upper()
    if axis not in _AXES:
        raise MotionError(f"axis must be one of {', '.join(_AXES)}")
    return axis


def _direction(value: int) -> int:
    if isinstance(value, bool) or value not in _DIRECTIONS:
        raise MotionError("direction must be +1 or -1")
    return value


def _step(value: float) -> float:
    if isinstance(value, bool):
        raise MotionError("step must be one of 0.01, 0.1, 1 or 10 mm")
    for candidate in JOG_STEPS:
        if float(value) == candidate:
            return candidate
    raise MotionError("step must be one of 0.01, 0.1, 1 or 10 mm")


def _feed(axis: str, value: float | None, limits: LimitsConfig) -> float:
    cap = limits.max_feed_z if axis == "Z" else limits.max_feed_xy
    if value is None:
        return cap
    if isinstance(value, bool):
        raise MotionError("feed must be a number")
    try:
        feed = float(value)
    except (TypeError, ValueError) as exc:
        raise MotionError("feed must be a number") from exc
    if not math.isfinite(feed):
        raise MotionError("feed must be a finite number")
    if feed <= 0:
        raise MotionError("feed must be positive")
    if feed > cap:
        raise MotionError(f"feed {feed:g} exceeds the {axis} cap {cap:g} mm/min")
    return feed


def _blocked(session: Session) -> dict[str, int]:
    return _blocks.setdefault(session, {})


def _require_idle(session: Session, action: str, actor: str) -> MachineState:
    state = session.poll_status(actor=actor)
    if state.state != "Idle":
        raise MotionError(f"{action} requires Idle, machine is {state.state}")
    return state


def _mm(value: float) -> str:
    return f"{value:.3f}"


def _safe_z(value: float | None) -> float:
    if value is None or isinstance(value, bool):
        raise MotionError("safe_z is required")
    safe_z = float(value)
    if not math.isfinite(safe_z) or safe_z <= 0:
        raise MotionError("safe_z must be a positive finite number")
    return safe_z


def _finite_coords(value: tuple[float, ...] | None, count: int = 3) -> tuple[float, ...] | None:
    if value is None or len(value) < count:
        return None
    numbers = tuple(float(item) for item in value[:count])
    if not all(math.isfinite(item) for item in numbers):
        return None
    return numbers


def _g92_tuple(responses: tuple[str, ...]) -> tuple[float, float, float] | None:
    line = next((item for item in responses if item.startswith("[G92:")), None)
    if line is None or not line.endswith("]"):
        return None
    parts = line[5:-1].split(",")
    if len(parts) != 3:
        return None
    try:
        values = (float(parts[0]), float(parts[1]), float(parts[2]))
    except ValueError:
        return None
    if not all(math.isfinite(value) for value in values):
        return None
    return values


def _g54_xy(responses: tuple[str, ...]) -> tuple[float, float]:
    coordinates = parse_work_coordinates(responses)
    if coordinates is None:
        raise MotionError("$# did not report the G54 offset")
    values = _finite_coords(coordinates)
    if values is None:
        raise MotionError("$# did not report a finite G54 offset")
    return (values[0], values[1])


def _fault_code(responses: tuple[str, ...]) -> str | None:
    for prefix in ("ALARM:", "error:"):
        item = next((line for line in responses if line.startswith(prefix)), None)
        if item is not None:
            return item
    return None


def check_work_frame(
    machine: MachineState, action: str
) -> tuple[
    tuple[float, ...],
    tuple[float, float, float],
    tuple[float, float, float],
]:
    """Validate the cached work frame; raise MotionError before any wire write."""
    if machine.gap_pending or not set(BASELINE_COMMANDS).issubset(machine.baseline):
        raise MotionError(f"{action} requires a fresh complete baseline")
    position = _finite_coords(machine.position)
    if position is None:
        raise MotionError(f"{action} requires a finite position")
    if machine.wco is not None and _finite_coords(machine.wco) is None:
        raise MotionError(f"{action} requires a finite WCO")
    responses = machine.baseline.get("$#", ())
    g54 = parse_work_coordinates(responses)
    if g54 is None:
        raise MotionError(f"{action} requires a reported G54 offset")
    g54_values = _finite_coords(g54)
    if g54_values is None:
        raise MotionError(f"{action} requires a finite G54 offset")
    g92 = _g92_tuple(responses)
    if g92 is None:
        raise MotionError(f"{action} requires a reported finite G92 Z0 reference")
    if machine.gaps > 0 or machine.reconnects > 0 or machine.sessions > 1:
        reference = (
            _g92_tuple(()) if machine.motion.g92 is None else _g92_tuple((machine.motion.g92,))
        )
        if reference is None or reference != g92:
            raise MotionError(
                f"{action} requires a connection-scoped G92 Z0 reference; re-probe first"
            )
    return position, (g54_values[0], g54_values[1], g54_values[2]), g92


def _work_frame(
    session: Session, action: str
) -> tuple[
    MachineState,
    tuple[float, ...],
    tuple[float, float, float],
    tuple[float, float, float],
]:
    machine = session.machine
    position, g54, g92 = check_work_frame(machine, action)
    return machine, position, g54, g92


def _prepare(session: Session, axis: str, direction: int, action: str, actor: str) -> None:
    state = _require_idle(session, action, actor)
    block = _blocked(session)
    if axis not in state.pins:
        block.pop(axis, None)
        return
    if block.get(axis) == direction:
        raise MotionError(
            f"{action} refused: the {axis} limit switch blocks direction {direction:+d}"
        )


def handle_limit(
    session: Session,
    axis: str,
    direction: int,
    *,
    code: str | None = None,
    actor: str = "motion",
    record: bool = True,
) -> None:
    """Record the switch, keep MPos and block only the hitting direction.

    ``record=False`` keeps the direction block but avoids a second ``limit_hit``
    when the session already recorded the firmware event (plan 008 D-F12).
    """
    resolved_axis = _axis(axis)
    resolved_direction = _direction(direction)
    _blocked(session)[resolved_axis] = resolved_direction
    if not record:
        return
    machine = session.machine
    session.record(
        "limit_hit",
        subsystem="motion",
        actor=actor,
        payload={
            "axis": resolved_axis,
            "direction": resolved_direction,
            "code": code,
            "position": None if machine.position is None else list(machine.position),
            "pins": sorted(machine.pins),
            "state": machine.state,
        },
    )


def wait_idle(
    session: Session,
    *,
    actor: str = "motion",
    interval: float = 0.01,
    cancel: Callable[[], bool] | None = None,
) -> MachineState:
    """Poll ``?`` until the machine is Idle or a latched alarm was cleared."""
    while True:
        if cancel is not None and cancel():
            raise MotionCancelledError("motion cancelled by the operator")
        state = session.poll_status(actor=actor)
        if state.state in {"Idle", "Alarm"}:
            return state
        time.sleep(interval)


def _alarm_code(responses: tuple[str, ...]) -> str | None:
    return next((item for item in responses if item.startswith("ALARM:")), None)


def _error_code(responses: tuple[str, ...]) -> str | None:
    return next((item for item in responses if item.startswith("error:")), None)


def _record_end(
    session: Session,
    actor: str,
    payload: dict[str, object],
    outcome: str,
    *,
    reason: str | None = None,
    state: MachineState | None = None,
) -> None:
    machine = state if state is not None else session.machine
    end = dict(payload)
    end["outcome"] = outcome
    if reason is not None:
        end["reason"] = reason
    end["position"] = None if machine.position is None else list(machine.position)
    end["state"] = machine.state
    session.record("jog_end", subsystem="motion", actor=actor, payload=end)


def profile_travel(limits: LimitsConfig, axis: str) -> float | None:
    """Return the measured profile travel for ``axis``, or None when unset."""
    resolved = _axis(axis)
    return {
        "X": limits.travel_x_mm,
        "Y": limits.travel_y_mm,
        "Z": limits.travel_z_mm,
    }[resolved]


def travel_for_axis(limits: LimitsConfig, axis: str) -> float:
    """Return the measured profile travel, requiring a positive value."""
    resolved = _axis(axis)
    travel = profile_travel(limits, resolved)
    if travel is None or travel <= 0:
        raise MotionError(f"jog-to-limit needs travel_{resolved.lower()}_mm in the limits profile")
    return travel


def _send_jog(
    session: Session,
    axis: str,
    direction: int,
    line: str,
    payload: dict[str, object],
    *,
    actor: str,
    cancel: Callable[[], bool] | None,
) -> str:
    session.pop_limit_event()
    session.record("jog_start", subsystem="motion", actor=actor, payload=payload)
    try:
        responses = session.command(line, actor=actor, subsystem="motion", metadata=payload)
    except SessionError as exc:
        _record_end(session, actor, payload, "error", reason=str(exc))
        raise MotionError(f"jog command failed: {exc}") from exc
    alarm = _alarm_code(responses)
    if alarm is not None:
        if session.machine.state == "Alarm":
            with contextlib.suppress(SessionError):
                session.poll_status(actor=actor)
        handle_limit(session, axis, direction, code=alarm, actor=actor)
        _record_end(session, actor, payload, "limit")
        return "limit"
    error = _error_code(responses)
    if error is not None:
        _record_end(session, actor, payload, "error", reason=error)
        raise MotionError(f"jog line '{line}' returned {error}")
    event = session.pop_limit_event()
    if event is not None:
        if event.direction != 0:
            handle_limit(session, event.axis, event.direction, actor=actor, record=False)
        _record_end(session, actor, payload, "limit")
        return "limit"
    try:
        state = wait_idle(session, actor=actor, cancel=cancel)
    except MotionCancelledError:
        cancel_jog(session, actor=actor)
        _record_end(session, actor, payload, "cancelled")
        return "cancelled"
    event = session.pop_limit_event()
    if event is not None:
        if event.direction != 0:
            handle_limit(session, event.axis, event.direction, actor=actor, record=False)
        _record_end(session, actor, payload, "limit", state=state)
        return "limit"
    _record_end(session, actor, payload, "completed", state=state)
    return "completed"


def jog(
    session: Session,
    axis: str,
    direction: int,
    step: float,
    feed: float | None,
    limits: LimitsConfig,
    *,
    actor: str = "motion",
    cancel: Callable[[], bool] | None = None,
) -> str:
    """Send one discrete relative jog and wait for Idle (plan 006 D-9)."""
    resolved_axis = _axis(axis)
    resolved_direction = _direction(direction)
    resolved_step = _step(step)
    resolved_feed = _feed(resolved_axis, feed, limits)
    _prepare(session, resolved_axis, resolved_direction, "jog", actor)
    line = f"$J=G91 {resolved_axis}{resolved_direction * resolved_step:+.3f} F{resolved_feed:g}"
    payload: dict[str, object] = {
        "axis": resolved_axis,
        "direction": resolved_direction,
        "step": resolved_step,
        "feed": resolved_feed,
        "line": line,
    }
    return _send_jog(
        session,
        resolved_axis,
        resolved_direction,
        line,
        payload,
        actor=actor,
        cancel=cancel,
    )


def jog_to_limit(
    session: Session,
    axis: str,
    direction: int,
    feed: float | None,
    limits: LimitsConfig,
    *,
    actor: str = "motion",
    cancel: Callable[[], bool] | None = None,
) -> str:
    """Send one continuous jog across the axis travel until a limit switch."""
    resolved_axis = _axis(axis)
    resolved_direction = _direction(direction)
    resolved_feed = _feed(resolved_axis, feed, limits)
    travel = travel_for_axis(limits, resolved_axis)
    _prepare(session, resolved_axis, resolved_direction, "jog-to-limit", actor)
    line = f"$J=G91 {resolved_axis}{resolved_direction * travel:+.3f} F{resolved_feed:g}"
    payload: dict[str, object] = {
        "axis": resolved_axis,
        "direction": resolved_direction,
        "travel": travel,
        "feed": resolved_feed,
        "line": line,
    }
    outcome = _send_jog(
        session,
        resolved_axis,
        resolved_direction,
        line,
        payload,
        actor=actor,
        cancel=cancel,
    )
    if outcome == "completed":
        raise MotionError(
            f"jog-to-limit reached the {resolved_axis} travel bound without a limit switch"
        )
    return outcome


def raise_z(
    session: Session,
    limits: LimitsConfig,
    *,
    step: float = 1.0,
    actor: str = "motion",
) -> None:
    """Jog Z upward until the upper switch, keeping the position (plan 006 D-6)."""
    resolved_step = _step(step)
    _require_idle(session, "raise-z", actor)
    travel = session.machine.settings.get_int(132)
    if travel is None or travel <= 0:
        raise MotionError("raise-z needs the live Z travel setting")
    max_steps = math.ceil(travel / resolved_step) + 1
    for _ in range(max_steps):
        state = session.poll_status(actor=actor)
        if "Z" in state.pins:
            handle_limit(session, "Z", 1, actor=actor)
            return
        if state.state != "Idle":
            raise MotionError(f"raise-z requires Idle, machine is {state.state}")
        if (
            jog(session, "Z", 1, resolved_step, limits.max_feed_z, limits, actor=actor)
            != "completed"
        ):
            return
    raise MotionError("raise-z reached the Z travel bound without a limit switch")


def cancel_jog(
    session: Session,
    *,
    actor: str = "motion",
) -> None:
    """Cancel an active jog with the Grbl realtime byte ``0x85``."""
    session.realtime(b"\x85", actor=actor)
    try:
        state = wait_idle(session, actor=actor)
    except MotionError:
        machine = session.machine
        session.record(
            "jog_cancel",
            subsystem="motion",
            actor=actor,
            payload={
                "state": machine.state,
                "position": None if machine.position is None else list(machine.position),
            },
        )
        raise
    session.record(
        "jog_cancel",
        subsystem="motion",
        actor=actor,
        payload={
            "state": state.state,
            "position": None if state.position is None else list(state.position),
        },
    )


def _home_failed(
    session: Session,
    actor: str,
    started: float,
    code: str | None,
    reason: str,
) -> None:
    machine = session.machine
    session.record(
        "home_fail",
        subsystem="motion",
        actor=actor,
        payload={
            "code": code,
            "reason": reason,
            "duration_s": time.monotonic() - started,
            "position": None if machine.position is None else list(machine.position),
            "wco": None if machine.wco is None else list(machine.wco),
        },
    )


def home(
    session: Session,
    *,
    actor: str = "motion",
) -> None:
    """Run one explicit full homing cycle; never automatic and never retried (D-5)."""
    _require_idle(session, "home", actor)
    settings = GrblSettings.from_lines(session.command("$$", actor=actor, subsystem="motion"))
    if settings.get_int(22) != 1:
        raise MotionError("homing requires $22=1")
    machine = session.machine
    started = time.monotonic()
    session.record(
        "home_start",
        subsystem="motion",
        actor=actor,
        payload={
            "position": None if machine.position is None else list(machine.position),
            "wco": None if machine.wco is None else list(machine.wco),
        },
    )
    try:
        responses = session.command("$H", actor=actor, subsystem="motion")
    except SessionError as exc:
        _home_failed(session, actor, started, None, str(exc))
        raise MotionError(f"homing failed: {exc}") from exc
    alarm = _alarm_code(responses)
    if alarm is not None:
        if session.machine.state == "Alarm":
            with contextlib.suppress(SessionError):
                session.poll_status(actor=actor)
        _home_failed(session, actor, started, alarm, "homing alarm")
        raise MotionError(f"homing returned {alarm}")
    error = _error_code(responses)
    if error is not None:
        _home_failed(session, actor, started, None, error)
        raise MotionError(f"homing returned {error}")
    state = wait_idle(session, actor=actor)
    session.record(
        "home_end",
        subsystem="motion",
        actor=actor,
        payload={
            "duration_s": time.monotonic() - started,
            "position": None if state.position is None else list(state.position),
            "wco": None if state.wco is None else list(state.wco),
        },
    )


def set_work_xy_zero(session: Session, *, actor: str = "motion") -> None:
    """Set G54 X0 Y0 at the current point and leave Z untouched (plan 006 D-7)."""
    _require_idle(session, "work-zero", actor)
    _machine, position, _g54, _g92 = _work_frame(session, "work-zero")
    before = _g54_xy(session.command("$#", actor=actor, subsystem="motion"))
    responses = session.command(
        "G10 L20 P1 X0 Y0",
        actor=actor,
        subsystem="motion",
        metadata={"axes": ["X", "Y"]},
    )
    fault = _fault_code(responses)
    if fault is not None:
        raise MotionError(f"work-zero returned {fault}")
    after = _g54_xy(session.command("$#", actor=actor, subsystem="motion"))
    session.record(
        "work_zero",
        subsystem="motion",
        actor=actor,
        payload={
            "old_g54_x": before[0],
            "old_g54_y": before[1],
            "new_g54_x": after[0],
            "new_g54_y": after[1],
            "position": list(position),
        },
    )


def goto_work_xy(
    session: Session,
    safe_z: float | None,
    *,
    actor: str = "motion",
) -> None:
    """Raise Z to ``safe_z`` and then move to the G54 X0 Y0 origin (plan 006 D-7)."""
    resolved_safe_z = _safe_z(safe_z)
    _require_idle(session, "goto-work", actor)
    _machine, position, _g54, g92 = _work_frame(session, "goto-work")
    work_z = position[2] - _g54[2] - g92[2]
    if work_z > resolved_safe_z:
        raise MotionError(
            f"goto-work refuses absolute descent from Z{work_z:g} above safe_z {resolved_safe_z:g}"
        )
    start: dict[str, object] = {
        "safe_z": resolved_safe_z,
        "position": list(position),
    }
    session.record("goto_work_start", subsystem="motion", actor=actor, payload=start)
    for line in ("G21 G90 G94", f"G0 Z{_mm(resolved_safe_z)}", "G0 X0 Y0"):
        responses = session.command(line, actor=actor, subsystem="motion")
        fault = _fault_code(responses)
        if fault is not None:
            current = session.machine
            session.record(
                "goto_work_end",
                subsystem="motion",
                actor=actor,
                payload={
                    "safe_z": resolved_safe_z,
                    "outcome": "error",
                    "reason": fault,
                    "state": current.state,
                    "position": None if current.position is None else list(current.position),
                },
            )
            raise MotionError(f"goto-work line '{line}' returned {fault}")
    state = wait_idle(session, actor=actor)
    session.record(
        "goto_work_end",
        subsystem="motion",
        actor=actor,
        payload={
            "safe_z": resolved_safe_z,
            "outcome": "completed",
            "state": state.state,
            "position": None if state.position is None else list(state.position),
        },
    )


__all__ = [
    "JOG_STEPS",
    "MotionCancelledError",
    "MotionError",
    "cancel_jog",
    "check_work_frame",
    "goto_work_xy",
    "handle_limit",
    "home",
    "jog",
    "profile_travel",
    "raise_z",
    "set_work_xy_zero",
    "travel_for_axis",
    "wait_idle",
]
