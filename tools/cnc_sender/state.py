"""Project a machine state from the append-only event journal.

The journal is the single source of truth. This module never talks to a
transport; it turns recorded events into the machine view that preflight and
the diagnostics digest consume.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import cast

from harness.common.gcode_contract import GrblResponses
from tools.cnc_sender.events import Event, read_events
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


@dataclass(frozen=True)
class LineError:
    code: str
    line: str
    corr_id: str | None
    cause: str
    checks: tuple[str, ...]
    known: bool


@dataclass(frozen=True)
class MachineState:
    state: str = "Unknown"
    substate: int | None = None
    settings: GrblSettings = field(default_factory=GrblSettings.empty)
    position: tuple[float, ...] | None = None
    position_kind: str | None = None
    wco: tuple[float, ...] | None = None
    pins: frozenset[str] = frozenset()
    buffer: BufferState | None = None
    overrides: Overrides | None = None
    baseline: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    last_error: LineError | None = None
    messages: tuple[str, ...] = ()
    alarms: tuple[str, ...] = ()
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
    position_kind: str | None = None
    wco: tuple[float, ...] | None = None
    pins: frozenset[str] = frozenset()
    buffer: BufferState | None = None
    overrides: Overrides | None = None
    baseline: dict[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    last_error: LineError | None = None
    messages: list[str] = field(default_factory=list[str])
    alarms: list[str] = field(default_factory=list[str])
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


def _apply_status(acc: _Accumulator, status: StatusReport) -> None:
    acc.state = status.state
    acc.substate = status.substate
    acc.position = status.position
    acc.position_kind = status.position_kind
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


def _reset_machine(acc: _Accumulator) -> None:
    acc.state = "Unknown"
    acc.substate = None
    acc.settings = GrblSettings.empty()
    acc.position = None
    acc.position_kind = None
    acc.wco = None
    acc.pins = frozenset()
    acc.buffer = None
    acc.overrides = None
    acc.baseline.clear()
    acc.gap_pending = False
    acc.last_error = None
    acc.messages.clear()
    acc.alarms.clear()


def _on_session_start(
    acc: _Accumulator, protocol: GrblProtocol, event: Event, responses: GrblResponses | None
) -> GrblProtocol:
    acc.sessions += 1
    _reset_machine(acc)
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
}


def project_events(
    events: Iterable[Event], *, responses: GrblResponses | None = None
) -> MachineState:
    acc = _Accumulator()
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
        wco=acc.wco,
        pins=acc.pins,
        buffer=acc.buffer,
        overrides=acc.overrides,
        baseline=acc.baseline,
        last_error=acc.last_error,
        messages=tuple(acc.messages),
        alarms=tuple(acc.alarms),
        gaps=acc.gaps,
        gap_pending=acc.gap_pending,
        reconnects=acc.reconnects,
        lines_sent=acc.lines_sent,
        acks=acc.acks,
        errors=acc.errors,
        sessions=acc.sessions,
    )


def project_file(path: Path, *, responses: GrblResponses | None = None) -> MachineState:
    if not path.is_file():
        return MachineState()
    return project_events(read_events(path), responses=responses)


__all__ = [
    "BASELINE_COMMANDS",
    "LineError",
    "MachineState",
    "project_events",
    "project_file",
]
