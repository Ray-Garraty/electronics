from __future__ import annotations

import contextlib
import fcntl
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from harness.common.gcode_contract import GrblResponses, load_grbl_responses
from tools.cnc_sender.events import Event, EventLog, read_events
from tools.cnc_sender.limits_config import LimitsConfig
from tools.cnc_sender.protocol import (
    Ack,
    ErrorResponse,
    GrblProtocol,
    LimitEvent,
    Message,
    ParsedLine,
    StatusReport,
    is_reset_banner,
    load_firmware_events,
)
from tools.cnc_sender.serial_io import (
    DEFAULT_BAUD,
    ENV_PORT,
    SerialLineFramer,
    open_serial,
    resolve_port,
)
from tools.cnc_sender.state import MachineState, project_events
from tools.cnc_sender.transport import SerialTransport, Transport, TransportError

TransportFactory = Callable[[str, int], Transport]
_BASELINE_COMMANDS = ("$I", "$$", "$#", "$G", "?")
_REALTIME_BYTES = frozenset({b"!", b"~", b"\x18", b"\x85"})
_SERIAL_SETTLE_SECONDS = 1.5
_RESET_DRAIN_SECONDS = 0.2


class SessionError(Exception):
    """The session is closed, locked or the transport failed."""


class ConnectionLostError(SessionError):
    """The serial link to the machine is gone (unplugged or I/O failure)."""


class MachineResetError(SessionError):
    """The machine reset (banner observed); the in-flight command is void."""


class SessionCancelledError(SessionError):
    """A caller cancelled the session while an operation was waiting."""


@dataclass(frozen=True)
class SessionProjection:
    event_count: int
    last_seq: int
    state: str
    baseline: Mapping[str, tuple[str, ...]]
    last_error: str | None


def _default_transport(port: str, baud: int) -> Transport:
    return SerialTransport(open_serial(port, baud, settle=_SERIAL_SETTLE_SECONDS))


def _is_terminal(line: str, status: bool) -> bool:
    if status:
        return line.startswith("<") and line.endswith(">")
    return line == "ok" or line.startswith(("error:", "ALARM:"))


def _is_stale_reply(response: ParsedLine | None) -> bool:
    if isinstance(response, Ack):
        return response.corr_id is None
    if isinstance(response, ErrorResponse):
        return response.kind == "error" and response.corr_id is None
    return False


class Session:
    """Single owner of the transport and the append-only journal."""

    def __init__(
        self,
        journal_path: Path,
        *,
        repo_root: Path,
        lock_path: Path | None = None,
        actor: str = "sender",
        clock: Callable[[], str] | None = None,
        transport_factory: TransportFactory | None = None,
        timeout: float | None = None,
        max_queue: int = 256,
    ) -> None:
        self._journal_path = journal_path
        self._lock_path = lock_path or journal_path.with_name(journal_path.name + ".lock")
        self._actor = actor
        self._clock = clock
        self._factory = transport_factory or _default_transport
        self._timeout = timeout
        self._max_queue = max_queue
        self._responses: GrblResponses = load_grbl_responses(repo_root)
        self._firmware_events = load_firmware_events(repo_root)
        self._protocol = GrblProtocol(self._responses, self._firmware_events)
        self._log: EventLog | None = None
        self._transport: Transport | None = None
        self._lock_fd: int | None = None
        self._persisted_events: list[Event] = []
        self._live_events: list[Event] = []
        self._status_event: Event | None = None
        self._probe_active = False
        self._corr = 0
        self._limit_pending: LimitEvent | None = None
        self._last_limit_event: LimitEvent | None = None
        self._clearing_limit = False
        self._gap_open = False
        self._resetting = False
        self._cancel_event = threading.Event()
        self.on_tx: Callable[[str], None] | None = None
        self.on_rx: Callable[[str], None] | None = None
        self.limits: LimitsConfig | None = None

    def bind_cancel_event(self, event: threading.Event | None) -> None:
        """Bind a caller-owned cancellation flag observed by active waits."""
        self._cancel_event = event if event is not None else threading.Event()

    def _ensure_not_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise SessionCancelledError("session is cancelled")

    def _cancelled_error(
        self,
        *,
        corr_id: str | None = None,
        text: str | None = None,
        actor: str | None = None,
    ) -> SessionCancelledError:
        if corr_id is not None:
            self._protocol.abandon(corr_id)
        if text is not None and self._log is not None and self._transport is not None:
            with contextlib.suppress(SessionError):
                self._record_event(
                    "transport_error",
                    subsystem="transport",
                    actor=actor or self._actor,
                    corr_id=corr_id,
                    payload={"kind": "cancelled", "line": text},
                )
                self._flush()
        suffix = "" if text is None else f" while waiting for a response to '{text}'"
        return SessionCancelledError(f"session cancelled{suffix}")

    def open(self, port: str | None = None, baud: int = DEFAULT_BAUD) -> SessionProjection:
        self._ensure_not_cancelled()
        if self._log is not None:
            raise SessionError("session is already open")
        resolved = port or resolve_port(None, os.environ.get(ENV_PORT))
        self._acquire_lock()
        try:
            self._transport = self._factory(resolved, baud)
            self._log = EventLog(
                self._journal_path,
                actor=self._actor,
                max_queue=self._max_queue,
                clock=self._clock,
            )
            existing = list(read_events(self._journal_path)) if self._journal_path.is_file() else []
            self._persisted_events = existing
            self._live_events = list(existing)
            self._status_event = None
            self._probe_active = False
            self._gap_open = False
            self._resetting = False
            self._protocol.reset()
            self._emit(
                "session_start",
                subsystem="session",
                payload={"port": resolved},
            )
            self._baseline()
        except Exception:
            self.release()
            raise
        return self.projection

    def _baseline(self) -> None:
        for command in _BASELINE_COMMANDS:
            self.command(command, actor=self._actor, subsystem="baseline")
        self._flush()
        self._gap_open = False

    def command(
        self,
        text: str,
        *,
        actor: str | None = None,
        subsystem: str = "stream",
        metadata: Mapping[str, object] | None = None,
        on_poll: Callable[[], None] | None = None,
        timeout: float | None = None,
    ) -> tuple[str, ...]:
        self._ensure_not_cancelled()
        _log, transport = self._require_open()
        resolved_actor = actor or self._actor
        status = text.strip() == "?"
        poll = self._is_poll_status(text, subsystem)
        self._corr += 1
        corr_id = f"c{self._corr}"
        wire = "?" if status else text + "\n"
        wire_bytes = wire.encode("utf-8")
        sent_payload: dict[str, object] = {"line": text, "bytes": len(wire_bytes)}
        if metadata is not None:
            sent_payload.update(metadata)
        if not poll:
            self._record_event(
                "line_sent",
                subsystem=subsystem,
                actor=resolved_actor,
                corr_id=corr_id,
                payload=sent_payload,
            )
            self._notify(self.on_tx, text)
        if not status:
            self._protocol.push_sent(corr_id, text)
        self._transport_write(transport, wire_bytes)
        try:
            responses = self._read(
                text,
                corr_id,
                resolved_actor,
                subsystem,
                status=status,
                on_poll=on_poll,
                timeout=timeout,
            )
        except SessionError:
            if self._limit_pending is not None:
                self._clear_limit_lock(resolved_actor)
            raise
        if self._limit_pending is not None:
            event = self._limit_pending
            self._clear_limit_lock(resolved_actor)
            if subsystem == "job":
                raise SessionError(f"limit event stopped the job: {event.raw}")
        return responses

    def _read(
        self,
        text: str,
        corr_id: str,
        actor: str,
        subsystem: str,
        *,
        status: bool,
        on_poll: Callable[[], None] | None,
        timeout: float | None = None,
    ) -> tuple[str, ...]:
        _log, transport = self._require_open()
        poll = self._is_poll_status(text, subsystem)
        framer = SerialLineFramer()
        responses: list[str] = []
        parsed: list[ParsedLine | None] = []
        resolved = self._timeout if timeout is None else timeout
        deadline = None if resolved is None else time.monotonic() + resolved
        while True:
            if self._cancel_event.is_set():
                raise self._cancelled_error(corr_id=corr_id, text=text, actor=actor)
            if on_poll is not None:
                on_poll()
            chunk = self._transport_read(transport, 0.05)
            if self._cancel_event.is_set():
                raise self._cancelled_error(corr_id=corr_id, text=text, actor=actor)
            for line in framer.feed(chunk):
                terminal = self._consume_read_line(
                    line,
                    responses,
                    parsed,
                    text,
                    corr_id,
                    actor,
                    subsystem,
                    poll=poll,
                    status=status,
                )
                if terminal:
                    self._drain_trailing(transport, actor, corr_id)
                    return tuple(responses)
            if deadline is not None and time.monotonic() >= deadline:
                self._protocol.abandon(corr_id)
                self._record_event(
                    "transport_error",
                    subsystem="transport",
                    actor=actor,
                    corr_id=corr_id,
                    payload={"kind": "timeout", "line": text},
                )
                self._flush()
                raise SessionError(f"timeout waiting for a response to '{text}'")
            if not chunk:
                time.sleep(0.01)

    def _consume_read_line(
        self,
        line: str,
        responses: list[str],
        parsed: list[ParsedLine | None],
        text: str,
        corr_id: str,
        actor: str,
        subsystem: str,
        *,
        poll: bool,
        status: bool,
    ) -> bool:
        if not poll:
            self._notify(self.on_rx, line)
        if is_reset_banner(line):
            if status:
                self._record_gap("reset_banner", actor)
                return False
            self._handle_reset_banner(actor, text)
        response = self._protocol.consume(line)
        if _is_stale_reply(response):
            self._record_stale_reply(line, actor)
            return False
        responses.append(line)
        parsed.append(response)
        self._handle_response(response, actor, poll, corr_id)
        if _is_terminal(line, status):
            self._emit_terminal(tuple(responses), parsed, text, corr_id, actor, subsystem)
            if not poll:
                self._emit_buffer(parsed, corr_id, actor)
            return True
        return False

    def _record_gap(self, reason: str, actor: str) -> None:
        if self._log is None or self._gap_open:
            return
        self._gap_open = True
        self._protocol.reset()
        self._probe_active = False
        self._limit_pending = None
        self._last_limit_event = None
        self._status_event = None
        self._record_event(
            "gap",
            subsystem="session",
            actor=actor,
            payload={"reason": reason},
        )
        self._flush()

    def _record_stale_reply(self, line: str, actor: str) -> None:
        self._record_event(
            "transport_error",
            subsystem="transport",
            actor=actor,
            payload={"kind": "stale_reply", "reply": line},
        )

    def _handle_reset_banner(self, actor: str, waiting_for: str) -> None:
        if self._resetting:
            self._record_gap("reset_banner", actor)
            raise MachineResetError(f"machine reset again while waiting for '{waiting_for}'")
        self._resetting = True
        try:
            self._record_gap("reset_banner", actor)
            self._drain_reset(actor)
            self._baseline()
        finally:
            self._resetting = False
        raise MachineResetError(f"machine reset while waiting for '{waiting_for}'")

    def _drain_trailing(self, transport: Transport, actor: str, corr_id: str) -> None:
        if len(self._protocol.tracker) != 0:
            return
        framer = SerialLineFramer()
        while True:
            self._ensure_not_cancelled()
            chunk = self._transport_read(transport, 0.0)
            if not chunk:
                return
            for line in framer.feed(chunk):
                self._handle_trailing_line(line, actor, corr_id)

    def _handle_trailing_line(self, line: str, actor: str, corr_id: str) -> None:
        if is_reset_banner(line):
            self._handle_reset_banner(actor, "trailing reply")
        response = self._protocol.consume(line)
        if isinstance(response, Ack):
            if response.corr_id is None:
                self._record_stale_reply(line, actor)
            return
        if isinstance(response, ErrorResponse):
            self._handle_trailing_error(line, response, actor, corr_id)
            return
        if isinstance(response, LimitEvent):
            self._record_limit_event(response, actor)
        elif isinstance(response, StatusReport):
            self._observe_probe(response, actor)
        elif isinstance(response, Message):
            self._emit(
                "alert",
                subsystem="session",
                actor=actor,
                payload={"text": response.text, "source": "firmware"},
            )

    def _handle_trailing_error(
        self,
        line: str,
        response: ErrorResponse,
        actor: str,
        corr_id: str,
    ) -> None:
        if response.kind == "error" and response.corr_id is None:
            self._record_stale_reply(line, actor)
            return
        diagnostic = response.diagnostic
        self._record_event(
            "line_error",
            subsystem="stream",
            actor=actor,
            corr_id=corr_id,
            payload={
                "line": response.line or "",
                "code": response.code,
                "response": [line],
                "cause": "unknown" if diagnostic is None else diagnostic.cause,
                "checks": [] if diagnostic is None else list(diagnostic.checks),
            },
        )

    def _handle_response(
        self,
        response: ParsedLine | None,
        actor: str,
        poll: bool,
        corr_id: str,
    ) -> None:
        if isinstance(response, LimitEvent):
            self._record_limit_event(response, actor)
        elif isinstance(response, StatusReport):
            self._observe_probe(response, actor)
            if not poll and response.buffer is not None:
                self._emit_buffer((response,), corr_id, actor)

    def _emit_terminal(
        self,
        responses: tuple[str, ...],
        parsed: list[ParsedLine | None],
        text: str,
        corr_id: str,
        actor: str,
        subsystem: str,
    ) -> None:
        poll = self._is_poll_status(text, subsystem)
        error = next(
            (item for item in parsed if isinstance(item, ErrorResponse)),
            None,
        )
        if error is None:
            self._record_event(
                "ack",
                subsystem=subsystem,
                actor=actor,
                corr_id=corr_id,
                payload={"line": text, "response": list(responses)},
                persist=not poll,
            )
            return
        diagnostic = error.diagnostic
        payload: dict[str, object] = {
            "line": text,
            "code": error.code,
            "response": list(responses),
            "cause": "unknown" if diagnostic is None else diagnostic.cause,
            "checks": [] if diagnostic is None else list(diagnostic.checks),
        }
        self._record_event(
            "line_error",
            subsystem=subsystem,
            actor=actor,
            corr_id=corr_id,
            payload=payload,
            persist=not poll,
        )

    def _emit_buffer(
        self,
        parsed: tuple[ParsedLine | None, ...] | list[ParsedLine | None],
        corr_id: str,
        actor: str,
    ) -> None:
        for item in parsed:
            if isinstance(item, StatusReport) and item.buffer is not None:
                self._emit(
                    "buffer_accounting",
                    subsystem="stream",
                    actor=actor,
                    corr_id=corr_id,
                    payload={
                        "blocks_available": item.buffer.blocks_available,
                        "rx_bytes_available": item.buffer.rx_bytes_available,
                        "state": item.state,
                    },
                )

    def _record_limit_event(self, event: LimitEvent, actor: str) -> None:
        """Record a recoverable limit event as a limit_hit plus a firmware alert."""
        machine = self.machine
        self._emit(
            "limit_hit",
            subsystem="session",
            actor=actor,
            payload={
                "axis": event.axis,
                "direction": event.direction,
                "state": event.state,
                "code": None,
                "position": None if machine.position is None else list(machine.position),
                "pins": sorted(machine.pins),
                "source": "firmware",
            },
        )
        self._emit(
            "alert",
            subsystem="session",
            actor=actor,
            payload={"text": event.raw, "source": "firmware"},
        )
        self._limit_pending = event
        self._last_limit_event = event

    def pop_limit_event(self) -> LimitEvent | None:
        """Return and clear the last firmware limit event observed (plan 008 D-F12)."""
        event = self._last_limit_event
        self._last_limit_event = None
        return event

    def _clear_limit_lock(self, actor: str) -> None:
        """Send exactly one ``$X`` for the pending limit event (plan 008 D-F7/D-F12)."""
        if self._clearing_limit or self._limit_pending is None:
            return
        event = self._limit_pending
        self._limit_pending = None
        self._clearing_limit = True
        try:
            self.command(
                "$X",
                actor=actor,
                subsystem="session",
                metadata={
                    "reason": "limit_event",
                    "axis": event.axis,
                    "direction": event.direction,
                    "state": event.state,
                },
            )
        except ConnectionLostError:
            raise
        except SessionError as exc:
            self._emit(
                "transport_error",
                subsystem="transport",
                actor=actor,
                payload={"kind": "limit_unlock", "line": "$X", "error": str(exc)},
            )
        finally:
            self._clearing_limit = False

    def poll_status(self, *, actor: str | None = None) -> MachineState:
        """Query ``?`` and return the projection, clearing one latched alarm.

        A critical alarm may make Grbl ignore ``?``; that surfaces as a
        ``SessionError`` so the caller applies the recovery primitive chosen by
        the limit policy.
        """
        try:
            self.command("?", actor=actor, subsystem="session")
        except SessionError as exc:
            if self.machine.state == "Alarm":
                raise SessionError(
                    "status query was ignored while the machine is in Alarm"
                ) from exc
            raise
        return self.machine

    def realtime(self, byte: bytes, *, actor: str | None = None) -> None:
        self._ensure_not_cancelled()
        _log, transport = self._require_open()
        if byte not in _REALTIME_BYTES:
            raise SessionError(f"unsupported realtime byte {byte!r}")
        self._record_event(
            "realtime_cmd",
            subsystem="realtime",
            actor=actor or self._actor,
            payload={"byte": byte.hex()},
        )
        self._notify(self.on_tx, f"0x{byte.hex()}")
        self._transport_write(transport, byte)

    def send_unacked(
        self,
        text: str,
        *,
        actor: str | None = None,
        subsystem: str = "job",
        metadata: Mapping[str, object] | None = None,
    ) -> str:
        """Write one line and track it without waiting for its ``ok``.

        Used for ``M0``: the firmware holds the line and defers its ``ok`` until
        a later status query (plan 004 D-7).
        """
        self._ensure_not_cancelled()
        _log, transport = self._require_open()
        resolved_actor = actor or self._actor
        self._corr += 1
        corr_id = f"c{self._corr}"
        wire_bytes = (text + "\n").encode("utf-8")
        sent_payload: dict[str, object] = {"line": text, "bytes": len(wire_bytes)}
        if metadata is not None:
            sent_payload.update(metadata)
        self._record_event(
            "line_sent",
            subsystem=subsystem,
            actor=resolved_actor,
            corr_id=corr_id,
            payload=sent_payload,
        )
        self._notify(self.on_tx, text)
        self._protocol.push_sent(corr_id, text)
        self._transport_write(transport, wire_bytes)
        return corr_id

    def flush(self) -> None:
        """Persist queued journal events so a crash does not lose evidence."""
        self._flush()

    def soft_reset(self, reason: str, *, actor: str | None = None) -> SessionProjection:
        """Send ``^X``, drain the reset banner, then re-baseline (plan 004 D-3)."""
        self._ensure_not_cancelled()
        _log, _transport = self._require_open()
        resolved_actor = actor or self._actor
        self.realtime(b"\x18", actor=resolved_actor)
        self._record_gap(reason, resolved_actor)
        self._drain_reset(resolved_actor)
        self._baseline()
        return self.projection

    def _drain_reset(self, actor: str) -> None:
        _, transport = self._require_open()
        framer = SerialLineFramer()
        deadline = None if self._timeout is None else time.monotonic() + self._timeout
        idle_deadline = time.monotonic() + _RESET_DRAIN_SECONDS
        while True:
            self._ensure_not_cancelled()
            chunk = self._transport_read(transport, 0.05)
            if chunk:
                idle_deadline = time.monotonic() + _RESET_DRAIN_SECONDS
                for line in framer.feed(chunk):
                    self._record_reset_line(line, actor)
            now = time.monotonic()
            if (deadline is not None and now >= deadline) or (now >= idle_deadline and not chunk):
                return
            if not chunk:
                time.sleep(0.01)

    def _record_reset_line(self, line: str, actor: str) -> None:
        self._notify(self.on_rx, line)
        if is_reset_banner(line):
            return
        parsed = self._protocol.consume(line)
        if isinstance(parsed, (Ack, ErrorResponse)) and (
            isinstance(parsed, Ack) or parsed.kind == "error"
        ):
            self._record_stale_reply(line, actor)
            return
        if isinstance(parsed, LimitEvent):
            self._record_limit_event(parsed, actor)
            return
        if isinstance(parsed, StatusReport):
            self._observe_probe(parsed, actor)
            return
        if isinstance(parsed, Message):
            self._emit(
                "alert",
                subsystem="session",
                actor=actor,
                payload={"text": parsed.text, "source": "firmware"},
            )
            return
        if isinstance(parsed, ErrorResponse):
            diagnostic = parsed.diagnostic
            self._emit(
                "line_error",
                subsystem="session",
                actor=actor,
                payload={
                    "line": "",
                    "code": parsed.code,
                    "response": [line],
                    "cause": "unknown" if diagnostic is None else diagnostic.cause,
                    "checks": [] if diagnostic is None else list(diagnostic.checks),
                },
            )

    def reconnect(self, port: str | None = None, baud: int = DEFAULT_BAUD) -> SessionProjection:
        _log, transport = self._require_open()
        resolved = port or resolve_port(None, os.environ.get(ENV_PORT))
        self._record_gap("reconnect", self._actor)
        with contextlib.suppress(TransportError, OSError):
            transport.close()
        try:
            self._transport = self._factory(resolved, baud)
        except Exception as exc:
            self._transport = None
            raise SessionError(f"cannot reconnect to {resolved}: {exc}") from exc
        self._baseline()
        self._emit("reconnect", subsystem="session", payload={"port": resolved})
        return self.projection

    @property
    def machine(self) -> MachineState:
        if self._log is not None:
            self._log.flush()
            return project_events(self._live_events, responses=self._responses, limits=self.limits)
        if not self._journal_path.is_file():
            return MachineState()
        return project_events(
            read_events(self._journal_path), responses=self._responses, limits=self.limits
        )

    @property
    def projection(self) -> SessionProjection:
        if self._log is not None:
            self._log.flush()
            machine = project_events(
                self._live_events, responses=self._responses, limits=self.limits
            )
            events = self._persisted_events
        else:
            if not self._journal_path.is_file():
                return SessionProjection(0, 0, "Unknown", {}, None)
            events = list(read_events(self._journal_path))
            machine = project_events(events, responses=self._responses, limits=self.limits)
        return SessionProjection(
            event_count=len(events),
            last_seq=events[-1].seq if events else 0,
            state=machine.state,
            baseline=machine.baseline,
            last_error=None if machine.last_error is None else machine.last_error.code,
        )

    def release(self) -> None:
        if self._transport is not None:
            if self._log is not None:
                self._record_event(
                    "transport_error",
                    subsystem="transport",
                    actor=self._actor,
                    payload={"kind": "close"},
                )
                self._flush()
            with contextlib.suppress(TransportError, OSError):
                self._transport.close()
            self._transport = None
        if self._log is not None:
            self._log.close()
            self._log = None
        self._release_lock()

    def close(self) -> None:
        self.release()

    def record(
        self,
        event_type: str,
        *,
        subsystem: str,
        payload: Mapping[str, object],
        actor: str | None = None,
        corr_id: str | None = None,
    ) -> None:
        """Append a caller-defined event to the session journal."""
        self._emit(
            event_type,
            subsystem=subsystem,
            payload=payload,
            actor=actor,
            corr_id=corr_id,
        )

    @staticmethod
    def _is_poll_status(text: str, subsystem: str) -> bool:
        return text.strip() == "?" and subsystem in {"session", "preflight"}

    def _record_event(
        self,
        event_type: str,
        *,
        subsystem: str,
        payload: Mapping[str, object] | None = None,
        actor: str | None = None,
        corr_id: str | None = None,
        persist: bool = True,
    ) -> Event:
        log, _ = self._require_open()
        if persist:
            event = log.append(
                event_type,
                subsystem=subsystem,
                actor=actor or self._actor,
                corr_id=corr_id,
                payload=payload,
            )
            self._persisted_events.append(event)
            self._live_events.append(event)
            return event
        seq = self._persisted_events[-1].seq if self._persisted_events else 1
        event = log.ephemeral(
            event_type,
            subsystem=subsystem,
            actor=actor or self._actor,
            corr_id=corr_id,
            payload=payload,
            seq=seq,
        )
        if self._status_event is not None:
            for index in range(len(self._live_events) - 1, -1, -1):
                if self._live_events[index] is self._status_event:
                    del self._live_events[index]
                    break
        self._live_events.append(event)
        self._status_event = event
        return event

    def _observe_probe(self, report: StatusReport, actor: str) -> None:
        active = report.probe_triggered
        was_active = self._probe_active
        self._probe_active = active
        if active and not was_active:
            position = None if report.position is None else list(report.position)
            self._emit(
                "probe_trigger",
                subsystem="probe",
                actor=actor,
                payload={
                    "state": report.state,
                    "position": position,
                    "pins": sorted(report.pins),
                },
            )

    def _emit(
        self,
        event_type: str,
        *,
        subsystem: str,
        payload: Mapping[str, object],
        actor: str | None = None,
        corr_id: str | None = None,
    ) -> None:
        self._record_event(
            event_type,
            subsystem=subsystem,
            actor=actor or self._actor,
            corr_id=corr_id,
            payload=payload,
        )

    @staticmethod
    def _notify(callback: Callable[[str], None] | None, text: str) -> None:
        if callback is not None:
            callback(text)

    def _flush(self) -> None:
        if self._log is not None:
            self._log.flush()

    def _require_open(self) -> tuple[EventLog, Transport]:
        if self._log is None or self._transport is None:
            raise SessionError("session is not open")
        return self._log, self._transport

    def _transport_write(self, transport: Transport, data: bytes) -> None:
        try:
            transport.write(data)
        except (TransportError, OSError) as exc:
            self._record_gap("connection_lost", self._actor)
            raise ConnectionLostError(str(exc)) from exc

    def _transport_read(self, transport: Transport, timeout: float | None = None) -> bytes:
        try:
            return transport.read(timeout)
        except (TransportError, OSError) as exc:
            self._record_gap("connection_lost", self._actor)
            raise ConnectionLostError(str(exc)) from exc

    def _acquire_lock(self) -> None:
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            raise SessionError(
                f"session lock '{self._lock_path}' is held by another owner"
            ) from exc
        self._lock_fd = fd

    def _release_lock(self) -> None:
        if self._lock_fd is None:
            return
        fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
        os.close(self._lock_fd)
        self._lock_fd = None

    def __enter__(self) -> Session:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.release()


__all__ = [
    "ConnectionLostError",
    "MachineResetError",
    "Session",
    "SessionCancelledError",
    "SessionError",
    "SessionProjection",
]
