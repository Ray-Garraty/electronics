"""Manual motion primitives: discrete jog, jog cancel and the limit guard.

A limit switch is a normal event (plan 006 D-2..D-4): the firmware may latch
``Alarm``, the session clears it once, the guard blocks only the direction that
hit the switch while ``Pn`` reports the axis, and no action homes, retries or
changes an offset.
"""

from __future__ import annotations

import contextlib
import time
from weakref import WeakKeyDictionary

from tools.cnc_sender.limits_config import LimitsConfig
from tools.cnc_sender.session import Session, SessionError
from tools.cnc_sender.state import MachineState

JOG_STEPS: tuple[float, ...] = (0.01, 0.1, 1.0, 10.0)
_AXES = ("X", "Y", "Z")
_DIRECTIONS = frozenset({-1, 1})
_WAIT_TIMEOUT_SECONDS = 10.0


class MotionError(ValueError):
    """A manual motion request is invalid or the machine is not idle."""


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
    feed = float(value)
    if feed <= 0:
        raise MotionError("feed must be positive")
    if feed > cap:
        raise MotionError(f"feed {feed:g} exceeds the {axis} cap {cap:g} mm/min")
    return feed


def _blocked(session: Session) -> dict[str, int]:
    return _blocks.setdefault(session, {})


def _prepare(session: Session, axis: str, direction: int, action: str, actor: str) -> None:
    state = session.poll_status(actor=actor)
    if state.state != "Idle":
        raise MotionError(f"{action} requires Idle, machine is {state.state}")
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
) -> None:
    """Record the switch, keep MPos and block only the hitting direction."""
    resolved_axis = _axis(axis)
    resolved_direction = _direction(direction)
    _blocked(session)[resolved_axis] = resolved_direction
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
    timeout: float = _WAIT_TIMEOUT_SECONDS,
    actor: str = "motion",
    interval: float = 0.01,
) -> MachineState:
    """Poll ``?`` until the machine is Idle or a latched alarm was cleared."""
    deadline = time.monotonic() + timeout
    while True:
        state = session.poll_status(actor=actor)
        if state.state in {"Idle", "Alarm"}:
            return state
        if time.monotonic() >= deadline:
            raise MotionError(f"machine stayed {state.state} for {timeout:g} s")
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


def jog(
    session: Session,
    axis: str,
    direction: int,
    step: float,
    feed: float | None,
    limits: LimitsConfig,
    *,
    actor: str = "motion",
    timeout: float = _WAIT_TIMEOUT_SECONDS,
) -> None:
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
        handle_limit(session, resolved_axis, resolved_direction, code=alarm, actor=actor)
        _record_end(session, actor, payload, "limit")
        return
    error = _error_code(responses)
    if error is not None:
        _record_end(session, actor, payload, "error", reason=error)
        raise MotionError(f"jog line '{line}' returned {error}")
    state = wait_idle(session, timeout=timeout, actor=actor)
    _record_end(session, actor, payload, "completed", state=state)


def cancel_jog(
    session: Session,
    *,
    actor: str = "motion",
    timeout: float = _WAIT_TIMEOUT_SECONDS,
) -> None:
    """Cancel an active jog with the Grbl realtime byte ``0x85``."""
    session.realtime(b"\x85", actor=actor)
    try:
        state = wait_idle(session, timeout=timeout, actor=actor)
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


__all__ = [
    "JOG_STEPS",
    "MotionError",
    "cancel_jog",
    "handle_limit",
    "jog",
    "wait_idle",
]
