from __future__ import annotations

import contextlib
import fcntl
import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType
from typing import cast

import yaml

from harness.common.gcode_contract import GrblResponses, load_grbl_responses
from tools.cnc_sender.events import Event, EventLog, SessionEvent, read_events
from tools.cnc_sender.limits_config import LimitsConfig
from tools.cnc_sender.profiles import (
    active_profile_hashes,
    profile_event_payload,
)
from tools.cnc_sender.protocol import (
    Ack,
    ErrorResponse,
    FirmwareEvents,
    GrblProtocol,
    LimitEvent,
    Message,
    ParsedLine,
    ProbeGuardEvent,
    ProtocolError,
    StatusReport,
    is_reset_banner,
    load_firmware_events,
    load_probe_events,
    parse_status,
)
from tools.cnc_sender.serial_io import (
    DEFAULT_BAUD,
    ENV_PORT,
    SerialFramingError,
    SerialLineFramer,
    open_serial,
    resolve_port,
)
from tools.cnc_sender.state import MachineState, project_events
from tools.cnc_sender.transport import SerialTransport, Transport, TransportError

TransportFactory = Callable[[str, int], Transport]
_BASELINE_COMMANDS = ("$I", "$$", "$#", "$G", "?")
_REALTIME_BYTES = frozenset({b"!", b"~", b"\x18", b"\x85"})
EMERGENCY_STOP_BYTES = b"\x87"
_SERIAL_SETTLE_SECONDS = 1.5
_RESET_DRAIN_SECONDS = 0.2
PROBE_LOCK_PATH = Path("lib") / "sender" / "probe_lock.yaml"
_PROBE_LOCK_CONTRACT = "probe_lock"
PROBE_TELEMETRY_HZ = 20
_MOTION_STATUS_POLL_SECONDS = 0.25
_PUMP_WAIT_SECONDS = 0.05
_XY_MOTION_WORD = re.compile(r"(?<![A-Za-z])[XY]\s*[+-]?(?:[0-9]|\.)", re.IGNORECASE)
_PARKING_COMMAND = re.compile(r"(?<![0-9])G(?:28|30)(?![0-9.])", re.IGNORECASE)


def _status_report(responses: tuple[str, ...], context: str) -> StatusReport:
    status_line = next(
        (response for response in reversed(responses) if response.startswith("<")),
        None,
    )
    if status_line is None:
        raise SessionError(f"{context} requires a status report")
    try:
        return parse_status(status_line)
    except ProtocolError as exc:
        raise SessionError(f"{context} status parse failed: {exc}") from exc


class SessionError(Exception):
    """The session is closed, locked or the transport failed."""


class ConnectionLostError(SessionError):
    """The serial link to the machine is gone (unplugged or I/O failure)."""


class MachineResetError(SessionError):
    """The machine reset (banner observed); the in-flight command is void."""


class SessionCancelledError(SessionError):
    """A caller cancelled the session while an operation was waiting."""


class ProbeFailureError(SessionError):
    """A probe guard or probe lock failure makes the next wait terminal."""


class ProbeGuardError(ProbeFailureError):
    """A firmware probe-guard event aborted the probe operation."""


class ProbeLockError(ProbeFailureError):
    """The probe no-XY lock contract was refused, invalid or violated."""


@dataclass(frozen=True)
class ProbeLockContract:
    acquire: str
    release: str
    accepted_state: str
    error: str
    malformed_error: str
    locked_refuses: tuple[str, ...]
    allowed_axes: tuple[str, ...]
    reset_clears_lock: bool


@dataclass(frozen=True)
class ProbeLockFailure:
    reason: str
    line: str | None
    code: str | None


@dataclass(frozen=True)
class SessionProjection:
    event_count: int
    last_seq: int
    state: str
    baseline: Mapping[str, tuple[str, ...]]
    last_error: str | None


def _empty_strings() -> list[str]:
    return []


def _empty_parsed() -> list[ParsedLine | None]:
    return []


@dataclass
class _PendingWait:
    corr_id: str
    text: str
    actor: str
    subsystem: str
    poll: bool
    status: bool
    responses: list[str] = field(default_factory=_empty_strings)
    parsed: list[ParsedLine | None] = field(default_factory=_empty_parsed)
    terminal: bool = False
    error: BaseException | None = None


def _default_transport(port: str, baud: int) -> Transport:
    return SerialTransport(open_serial(port, baud, settle=_SERIAL_SETTLE_SECONDS))


def _contract_string(document: Mapping[str, object], key: str) -> str:
    value = document.get(key)
    if not isinstance(value, str) or not value:
        raise ProtocolError(f"{_PROBE_LOCK_CONTRACT}: {key} must be a non-empty string")
    return value


def _contract_list(document: Mapping[str, object], key: str) -> tuple[str, ...]:
    value = document.get(key)
    if not isinstance(value, list):
        raise ProtocolError(f"{_PROBE_LOCK_CONTRACT}: {key} must be a list")
    items = cast(list[object], value)
    if not items:
        raise ProtocolError(f"{_PROBE_LOCK_CONTRACT}: {key} must not be empty")
    result: list[str] = []
    for item in items:
        if not isinstance(item, str) or not item:
            raise ProtocolError(f"{_PROBE_LOCK_CONTRACT}: {key} entries must be strings")
        result.append(item)
    return tuple(result)


def load_probe_lock_contract(repo_root: Path) -> ProbeLockContract:
    """Load the committed probe-lock wire contract; fail closed when missing."""
    path = repo_root / PROBE_LOCK_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProtocolError(
            f"probe-lock contract is missing from {PROBE_LOCK_PATH}; restore the committed contract"
        ) from exc
    try:
        raw = cast(object, yaml.safe_load(text))
    except yaml.YAMLError as exc:
        raise ProtocolError(f"probe-lock contract '{path}' is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ProtocolError("probe-lock contract must be a mapping")
    document = cast(dict[str, object], raw)
    contract = _contract_string(document, "contract")
    if contract != _PROBE_LOCK_CONTRACT:
        raise ProtocolError(
            f"'{path}' declares contract '{contract}', expected '{_PROBE_LOCK_CONTRACT}'"
        )
    version = document.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise ProtocolError(f"{_PROBE_LOCK_CONTRACT}: version must be an integer")
    commands = document.get("commands")
    if not isinstance(commands, dict):
        raise ProtocolError(f"{_PROBE_LOCK_CONTRACT}: commands must be a mapping")
    command_map = cast(dict[str, object], commands)
    reset_clears = document.get("reset_clears_lock")
    if not isinstance(reset_clears, bool):
        raise ProtocolError(f"{_PROBE_LOCK_CONTRACT}: reset_clears_lock must be a boolean")
    return ProbeLockContract(
        acquire=_contract_string(command_map, "acquire"),
        release=_contract_string(command_map, "release"),
        accepted_state=_contract_string(document, "accepted_state"),
        error=_contract_string(document, "error"),
        malformed_error=_contract_string(document, "malformed_error"),
        locked_refuses=_contract_list(document, "locked_refuses"),
        allowed_axes=_contract_list(document, "allowed_axes"),
        reset_clears_lock=reset_clears,
    )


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
        monotonic: Callable[[], float] | None = None,
    ) -> None:
        self._journal_path = journal_path
        self._repo_root = repo_root
        self._profile_hashes: dict[str, str] | None = None
        self._lock_path = lock_path or journal_path.with_name(journal_path.name + ".lock")
        self._actor = actor
        self._clock = clock
        self._factory = transport_factory or _default_transport
        self._timeout = timeout
        self._max_queue = max_queue
        self._monotonic = monotonic or time.monotonic
        self._responses: GrblResponses = load_grbl_responses(repo_root)
        self._firmware_events: FirmwareEvents = load_firmware_events(repo_root)
        self._probe_events: FirmwareEvents = load_probe_events(repo_root)
        self._probe_lock_contract = load_probe_lock_contract(repo_root)
        self._protocol = GrblProtocol(self._responses, self._firmware_events, self._probe_events)
        self._log: EventLog | None = None
        self._transport: Transport | None = None
        self._generation = 0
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
        self._probe_guard_pending: ProbeGuardEvent | None = None
        self._probe_lock_failure: ProbeLockFailure | None = None
        self._probe_locked = False
        self._position_frame_valid = True
        self._homed_in_session = False
        self._reset_pending = False
        self._last_telemetry_monotonic: float | None = None
        self._cancel_event = threading.Event()
        self._write_lock = threading.RLock()
        self._framer = SerialLineFramer()
        self._line_queue: deque[str] = deque()
        self._pump_lock = threading.Lock()
        self._wait_cond = threading.Condition()
        self._line_waiters: dict[str, _PendingWait] = {}
        self._status_waiters: deque[_PendingWait] = deque()
        self._auto_status_requests: deque[tuple[str, str]] = deque()
        self.on_tx: Callable[[str], None] | None = None
        self.on_rx: Callable[[str], None] | None = None
        self.on_status: Callable[[MachineState], None] | None = None
        self.on_event: Callable[[SessionEvent], None] | None = None
        self.limits: LimitsConfig | None = None

    @property
    def repo_root(self) -> Path:
        """Repository root bound to this session's profiles and contracts."""
        return self._repo_root

    @property
    def generation(self) -> int:
        """Live-event generation, incremented by each successful open()."""
        return self._generation

    @property
    def profile_hashes(self) -> dict[str, str]:
        """Return the active profile sha256 hashes captured for this session."""
        if self._profile_hashes is None:
            self._profile_hashes = active_profile_hashes(self._repo_root)
        return dict(self._profile_hashes)

    @property
    def homed_in_session(self) -> bool:
        """True after a successful homing cycle in this connection; reset does not clear it."""
        return self._homed_in_session

    @property
    def position_homed(self) -> bool:
        """True when the machine position frame is referenced or homed in this connection."""
        return self._position_frame_valid or self._homed_in_session

    def mark_position_homed(self) -> None:
        """Record a completed homing cycle that re-established the machine frame."""
        self._position_frame_valid = True
        self._homed_in_session = True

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
        profile_hashes = active_profile_hashes(self._repo_root)
        previous_generation = self._generation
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
            self._probe_guard_pending = None
            self._probe_lock_failure = None
            self._probe_locked = False
            self._position_frame_valid = True
            self._homed_in_session = False
            self._reset_pending = False
            self._last_telemetry_monotonic = None
            self._protocol.reset()
            self._reset_framing()
            self._profile_hashes = profile_hashes
            self._generation = previous_generation + 1
            self._emit(
                "session_start",
                subsystem="session",
                payload={"port": resolved, **profile_event_payload(profile_hashes)},
            )
            self._baseline()
        except Exception:
            self._generation = previous_generation
            self.release()
            raise
        return self.projection

    def _baseline(self) -> None:
        self._reset_pending = False
        try:
            for command in _BASELINE_COMMANDS:
                self.command(command, actor=self._actor, subsystem="baseline")
            self._flush()
            self._gap_open = False
            if self.machine.state == "Alarm":
                self._position_frame_valid = False
        except Exception:
            self._reset_pending = True
            raise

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
        self._raise_if_probe_failure()
        if self._reset_pending:
            raise MachineResetError(
                "machine reset observed; reconnect or re-baseline before commands"
            )
        resolved_actor = actor or self._actor
        if (
            self._probe_locked
            and self._is_probe_lock_command(text) is None
            and self._has_xy_motion(text)
        ):
            failure = ProbeLockFailure(
                reason="X/Y motion refused while probe lock is active",
                line=text,
                code=None,
            )
            self._record_probe_lock_failure(
                text,
                action="motion",
                outcome="refused",
                actor=resolved_actor,
                response=(),
                failure=failure,
            )
            raise ProbeLockError(f"probe lock is active; refusing X/Y line '{text}' before write")
        status = text.strip() == "?"
        poll = self._is_poll_status(text, subsystem)
        self._corr += 1
        corr_id = f"c{self._corr}"
        wire = "?" if status else text + "\n"
        wire_bytes = wire.encode("utf-8")
        sent_payload: dict[str, object] = {"line": text, "bytes": len(wire_bytes)}
        if metadata is not None:
            sent_payload.update(metadata)
        if not status:
            self._push_pending(corr_id, text, actor=resolved_actor)
        if not poll:
            self._record_event(
                "line_sent",
                subsystem=subsystem,
                actor=resolved_actor,
                corr_id=corr_id,
                payload=sent_payload,
            )
            self._notify(self.on_tx, text)
        waiter = _PendingWait(
            corr_id=corr_id,
            text=text,
            actor=resolved_actor,
            subsystem=subsystem,
            poll=poll,
            status=status,
        )
        self._register_waiter(waiter)
        try:
            self._transport_write(transport, wire_bytes)
        except BaseException:
            self._unregister_waiter(waiter)
            raise
        responses = self._read_guarded(
            text,
            corr_id,
            resolved_actor,
            subsystem,
            status=status,
            on_poll=on_poll,
            timeout=timeout,
            waiter=waiter,
        )
        if self._limit_pending is not None:
            event = self._limit_pending
            self._clear_limit_lock(resolved_actor)
            if subsystem == "job":
                raise SessionError(f"limit event stopped the job: {event.raw}")
        if (
            self._probe_locked
            and self._is_probe_lock_command(text) is None
            and self._probe_lock_contract.error in responses
        ):
            failure = ProbeLockFailure(
                reason="firmware refused a line while probe lock is active",
                line=text,
                code=self._probe_lock_contract.error,
            )
            self._record_probe_lock_failure(
                text,
                action="motion",
                outcome="refused",
                actor=resolved_actor,
                response=responses,
                failure=failure,
                alert_text=self._probe_lock_contract.error,
            )
            raise ProbeLockError(
                f"probe lock refusal for '{text}': {self._probe_lock_contract.error}"
            )
        self._raise_if_probe_failure()
        return responses

    def _read_guarded(
        self,
        text: str,
        corr_id: str,
        actor: str,
        subsystem: str,
        *,
        status: bool,
        on_poll: Callable[[], None] | None,
        timeout: float | None,
        waiter: _PendingWait,
    ) -> tuple[str, ...]:
        try:
            return self._read(
                text,
                corr_id,
                actor,
                subsystem,
                status=status,
                on_poll=on_poll,
                timeout=timeout,
                waiter=waiter,
            )
        except (ProtocolError, SerialFramingError) as exc:
            self._protocol.abandon(corr_id)
            self._reset_framing()
            kind = "framing_error" if isinstance(exc, SerialFramingError) else "protocol_error"
            self._record_event(
                "transport_error",
                subsystem="transport",
                actor=actor,
                corr_id=corr_id,
                payload={"kind": kind, "line": text, "error": str(exc)},
            )
            self._flush()
            if self._limit_pending is not None:
                self._clear_limit_lock(actor)
            raise SessionError(f"malformed protocol response: {exc}") from exc
        except SessionError:
            if self._limit_pending is not None:
                self._clear_limit_lock(actor)
            raise
        except Exception:
            self._protocol.abandon(corr_id)
            raise

    def _push_pending(self, corr_id: str, text: str, *, actor: str) -> None:
        try:
            self._protocol.push_sent(corr_id, text)
        except ProtocolError as exc:
            self._record_event(
                "transport_error",
                subsystem="transport",
                actor=actor,
                corr_id=corr_id,
                payload={"kind": "tracker_full", "line": text, "error": str(exc)},
            )
            self._flush()
            raise SessionError(f"command tracker refused '{text}': {exc}") from exc

    def _register_waiter(self, waiter: _PendingWait) -> None:
        with self._wait_cond:
            if waiter.status:
                self._status_waiters.append(waiter)
            else:
                self._line_waiters[waiter.corr_id] = waiter

    def _unregister_waiter(self, waiter: _PendingWait) -> None:
        with self._wait_cond:
            if waiter.status:
                with contextlib.suppress(ValueError):
                    self._status_waiters.remove(waiter)
            elif self._line_waiters.get(waiter.corr_id) is waiter:
                del self._line_waiters[waiter.corr_id]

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
        waiter: _PendingWait,
    ) -> tuple[str, ...]:
        _log, transport = self._require_open()
        resolved = self._timeout if timeout is None else timeout
        deadline = None if resolved is None else time.monotonic() + resolved
        last_status_poll = time.monotonic()
        try:
            while True:
                if self._cancel_event.is_set():
                    raise self._cancelled_error(corr_id=corr_id, text=text, actor=actor)
                if waiter.terminal:
                    return self._waiter_result(waiter, transport, actor, corr_id)
                if on_poll is not None:
                    on_poll()
                    last_status_poll, _sent = self._maybe_poll_status(
                        transport,
                        last_status_poll,
                        status=status,
                        actor=actor,
                        corr_id=corr_id,
                    )
                self._pump(transport)
                if waiter.terminal:
                    return self._waiter_result(waiter, transport, actor, corr_id)
                if deadline is not None and time.monotonic() >= deadline:
                    self._raise_timeout(waiter)
                if on_poll is None:
                    self._wait_for_pump(waiter)
        finally:
            self._unregister_waiter(waiter)

    def _waiter_result(
        self,
        waiter: _PendingWait,
        transport: Transport,
        actor: str,
        corr_id: str,
    ) -> tuple[str, ...]:
        if waiter.error is not None:
            raise waiter.error
        result = tuple(waiter.responses)
        self._maybe_drain_trailing(transport, actor, corr_id)
        return result

    def _raise_timeout(self, waiter: _PendingWait) -> None:
        self._protocol.abandon(waiter.corr_id)
        self._record_event(
            "transport_error",
            subsystem="transport",
            actor=waiter.actor,
            corr_id=waiter.corr_id,
            payload={"kind": "timeout", "line": waiter.text},
        )
        self._flush()
        raise SessionError(f"timeout waiting for a response to '{waiter.text}'")

    def _wait_for_pump(self, waiter: _PendingWait) -> None:
        with self._wait_cond:
            if not waiter.terminal and waiter.error is None:
                self._wait_cond.wait(0.005)

    def _pump(self, transport: Transport) -> None:
        if not self._pump_lock.acquire(timeout=_PUMP_WAIT_SECONDS):
            return
        try:
            chunk = self._transport_read(transport, 0.05)
            if chunk:
                self._line_queue.extend(self._framer.feed(chunk))
            while self._line_queue:
                line = self._line_queue.popleft()
                if self._process_incoming_line(line, transport):
                    break
        finally:
            self._pump_lock.release()
            with self._wait_cond:
                self._wait_cond.notify_all()

    def _maybe_drain_trailing(self, transport: Transport, actor: str, corr_id: str) -> None:
        if not self._pump_lock.acquire(timeout=_PUMP_WAIT_SECONDS):
            return
        try:
            with self._wait_cond:
                if self._line_waiters or self._status_waiters:
                    return
            self._drain_trailing(transport, actor, corr_id)
        finally:
            self._pump_lock.release()
            with self._wait_cond:
                self._wait_cond.notify_all()

    def _process_incoming_line(self, line: str, transport: Transport) -> bool:
        if is_reset_banner(line):
            self._notify(self.on_rx, line)
            actor, waiting_for = self._reset_context()
            self._handle_reset_banner(actor, waiting_for)
        response = self._protocol.consume(line)
        if isinstance(response, StatusReport):
            return self._deliver_status_frame(line, response)
        return self._deliver_line(line, response)

    def _reset_context(self) -> tuple[str, str]:
        with self._wait_cond:
            if self._line_waiters:
                waiter = next(iter(self._line_waiters.values()))
                return waiter.actor, waiter.text
            if self._status_waiters:
                waiter = self._status_waiters[0]
                return waiter.actor, waiter.text
        return self._actor, "command"

    def _deliver_status_frame(self, line: str, response: StatusReport) -> bool:
        with self._wait_cond:
            waiter = self._status_waiters.popleft() if self._status_waiters else None
            auto = None
            if waiter is None and self._auto_status_requests:
                auto = self._auto_status_requests.popleft()
        if waiter is not None:
            if not waiter.poll:
                self._notify(self.on_rx, line)
            waiter.responses.append(line)
            waiter.parsed.append(response)
            self._handle_response(response, waiter.actor, waiter.poll, waiter.corr_id)
            self._emit_terminal(
                tuple(waiter.responses),
                waiter.parsed,
                waiter.text,
                waiter.corr_id,
                waiter.actor,
                waiter.subsystem,
            )
            with self._wait_cond:
                waiter.terminal = True
                self._wait_cond.notify_all()
            return True
        if auto is not None:
            actor, corr_id = auto
            event_corr: str | None = corr_id
        else:
            actor = self._actor
            corr_id = ""
            event_corr = None
        self._record_event(
            "ack",
            subsystem="session",
            actor=actor,
            corr_id=event_corr,
            payload={"line": "?", "response": [line]},
            persist=False,
        )
        self._handle_response(response, actor, True, corr_id)
        self._notify_status()
        return False

    def _deliver_line(self, line: str, response: ParsedLine | None) -> bool:
        waiter = self._select_line_waiter(response)
        if waiter is not None and not waiter.poll:
            self._notify(self.on_rx, line)
        if _is_stale_reply(response):
            self._record_stale_reply(line, waiter.actor if waiter is not None else self._actor)
            return False
        if waiter is None:
            self._handle_unmatched_line(line, response)
            return False
        waiter.responses.append(line)
        waiter.parsed.append(response)
        self._handle_response(response, waiter.actor, waiter.poll, waiter.corr_id)
        if not _is_terminal(line, waiter.status):
            return False
        self._finish_line_waiter(waiter)
        return True

    def _select_line_waiter(self, response: ParsedLine | None) -> _PendingWait | None:
        corr = None
        if isinstance(response, (Ack, ErrorResponse)):
            corr = response.corr_id
        with self._wait_cond:
            if corr is not None:
                waiter = self._line_waiters.get(corr)
                if waiter is not None:
                    return waiter
                if self._status_waiters:
                    return self._status_waiters[0]
            if self._line_waiters:
                return next(iter(self._line_waiters.values()))
            if self._status_waiters:
                return self._status_waiters[0]
        return None

    def _finish_line_waiter(self, waiter: _PendingWait) -> None:
        self._emit_terminal(
            tuple(waiter.responses),
            waiter.parsed,
            waiter.text,
            waiter.corr_id,
            waiter.actor,
            waiter.subsystem,
        )
        with self._wait_cond:
            if waiter.status:
                with contextlib.suppress(ValueError):
                    self._status_waiters.remove(waiter)
            elif self._line_waiters.get(waiter.corr_id) is waiter:
                del self._line_waiters[waiter.corr_id]
            waiter.terminal = True
            self._wait_cond.notify_all()

    def _handle_unmatched_line(self, line: str, response: ParsedLine | None) -> None:
        if isinstance(response, LimitEvent):
            self._record_limit_event(response, self._actor)
        elif isinstance(response, ProbeGuardEvent):
            self._record_probe_guard(response, self._actor)
        elif isinstance(response, Message):
            self._emit(
                "alert",
                subsystem="session",
                actor=self._actor,
                payload={"text": response.text, "source": "firmware"},
            )
        elif isinstance(response, ErrorResponse):
            self._handle_trailing_error(line, response, self._actor, response.corr_id or "")

    def _maybe_poll_status(
        self,
        transport: Transport,
        last_status_poll: float,
        *,
        status: bool,
        actor: str,
        corr_id: str,
    ) -> tuple[float, bool]:
        if status:
            return last_status_poll, False
        now = time.monotonic()
        if now - last_status_poll < _MOTION_STATUS_POLL_SECONDS:
            return last_status_poll, False
        self._transport_write(transport, b"?")
        with self._wait_cond:
            self._auto_status_requests.append((actor, corr_id))
        return now, True

    def _reset_framing(self) -> None:
        self._framer = SerialLineFramer()
        self._line_queue.clear()

    def _record_gap(self, reason: str, actor: str) -> None:
        if self._log is None or self._gap_open:
            return
        self._gap_open = True
        self._protocol.reset()
        self._probe_active = False
        self._limit_pending = None
        self._last_limit_event = None
        self._status_event = None
        self._probe_guard_pending = None
        self._probe_lock_failure = None
        if self._probe_lock_contract.reset_clears_lock:
            self._probe_locked = False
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
        self._reset_pending = True
        self._position_frame_valid = False
        if self._resetting:
            self._record_gap("reset_banner", actor)
            raise MachineResetError(f"machine reset again while waiting for '{waiting_for}'")
        self._resetting = True
        try:
            self._record_gap("reset_banner", actor)
            self._drain_reset(actor)
        finally:
            self._resetting = False
        raise MachineResetError(f"machine reset while waiting for '{waiting_for}'")

    def _drain_trailing(self, transport: Transport, actor: str, corr_id: str) -> None:
        if len(self._protocol.tracker) != 0:
            return
        while True:
            self._ensure_not_cancelled()
            while self._line_queue:
                self._handle_trailing_line(self._line_queue.popleft(), actor, corr_id)
            chunk = self._transport_read(transport, 0.0)
            if not chunk:
                return
            self._line_queue.extend(self._framer.feed(chunk))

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
        elif isinstance(response, ProbeGuardEvent):
            self._record_probe_guard(response, actor)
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
        elif isinstance(response, ProbeGuardEvent):
            self._record_probe_guard(response, actor)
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
            if poll or any(isinstance(item, StatusReport) for item in parsed):
                self._notify_status()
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
        if poll or any(isinstance(item, StatusReport) for item in parsed):
            self._notify_status()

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

    def _record_probe_guard(self, event: ProbeGuardEvent, actor: str) -> None:
        machine = self.machine
        self._emit(
            "probe_guard",
            subsystem="probe",
            actor=actor,
            payload={
                "axis": event.axis,
                "direction": event.direction,
                "state": event.state,
                "raw": event.raw,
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
        self._probe_guard_pending = event

    def _record_probe_lock_failure(
        self,
        line: str | None,
        *,
        action: str,
        outcome: str,
        actor: str,
        response: tuple[str, ...] | list[str],
        failure: ProbeLockFailure,
        alert_text: str | None = None,
        command: str | None = None,
    ) -> None:
        payload: dict[str, object] = {
            "action": action,
            "command": command or line,
            "outcome": outcome,
            "state": self.machine.state,
            "response": list(response),
            "reason": failure.reason,
            "locked": self._probe_locked,
        }
        if failure.code is not None:
            payload["code"] = failure.code
        if line is not None:
            payload["line"] = line
        self._record_event(
            "probe_lock",
            subsystem="probe",
            actor=actor,
            payload=payload,
        )
        if alert_text is not None:
            self._emit(
                "alert",
                subsystem="session",
                actor=actor,
                payload={"text": alert_text, "source": "firmware"},
            )
        self._probe_lock_failure = failure

    def _raise_if_probe_failure(self) -> None:
        if self._probe_lock_failure is not None:
            failure = self._probe_lock_failure
            suffix = f" (code {failure.code})" if failure.code else ""
            raise ProbeLockError(f"probe lock failure: {failure.reason}{suffix}")
        if self._probe_guard_pending is not None:
            event = self._probe_guard_pending
            raise ProbeGuardError(f"probe guard {event.state}: {event.raw}")

    @property
    def pending_probe_guard(self) -> ProbeGuardEvent | None:
        """Return the pending probe-guard event that aborts the next wait."""
        return self._probe_guard_pending

    @property
    def pending_probe_lock_failure(self) -> ProbeLockFailure | None:
        """Return the pending probe-lock failure that aborts the next wait."""
        return self._probe_lock_failure

    @property
    def probe_lock_active(self) -> bool:
        """True while the sender believes the firmware probe lock is acquired."""
        return self._probe_locked

    def clear_probe_failure(self) -> None:
        """Clear the pending guard/lock failure after an explicit recovery decision."""
        self._probe_guard_pending = None
        self._probe_lock_failure = None

    def _is_probe_lock_command(self, text: str) -> str | None:
        stripped = text.strip()
        if stripped == self._probe_lock_contract.acquire:
            return "acquire"
        if stripped == self._probe_lock_contract.release:
            return "release"
        return None

    @staticmethod
    def _has_xy_motion(text: str) -> bool:
        stripped = text.strip()
        if stripped.upper().startswith("$H"):
            return True
        if _PARKING_COMMAND.search(stripped) is not None:
            return True
        return _XY_MOTION_WORD.search(stripped) is not None

    def set_probe_lock(self, locked: bool, *, actor: str | None = None) -> Event:
        """Acquire or release the firmware probe lock with fail-closed validation."""
        self._ensure_not_cancelled()
        self._require_open()
        self._raise_if_probe_failure()
        resolved_actor = actor or self._actor
        action = "acquire" if locked else "release"
        command = self._probe_lock_contract.acquire if locked else self._probe_lock_contract.release
        state = self.machine.state
        if state != self._probe_lock_contract.accepted_state:
            reason = (
                f"probe lock {action} requires {self._probe_lock_contract.accepted_state}, "
                f"machine is {state}"
            )
            failure = ProbeLockFailure(reason=reason, line=command, code=None)
            self._record_probe_lock_failure(
                command,
                action=action,
                outcome="refused",
                actor=resolved_actor,
                response=(),
                failure=failure,
                command=command,
            )
            raise ProbeLockError(reason)
        responses = self.command(
            command,
            actor=resolved_actor,
            subsystem="probe_lock",
            metadata={"probe_lock_action": action},
        )
        error_line = next(
            (response for response in responses if response.startswith(("error:", "ALARM:"))),
            None,
        )
        unexpected = [
            response
            for response in responses
            if response != "ok" and not response.startswith(("[", "error:", "ALARM:"))
        ]
        if error_line is not None or "ok" not in responses or unexpected:
            if error_line is not None:
                code = error_line
                reason = f"probe lock {action} returned {error_line}"
                outcome = (
                    "malformed"
                    if error_line == self._probe_lock_contract.malformed_error
                    else "error"
                )
                alert_text: str | None = error_line
            else:
                code = None
                detail = ", ".join(unexpected) if unexpected else "missing ok"
                reason = f"probe lock {action} returned malformed reply: {detail}"
                outcome = "malformed"
                alert_text = unexpected[0] if unexpected else None
            failure = ProbeLockFailure(reason=reason, line=command, code=code)
            self._record_probe_lock_failure(
                command,
                action=action,
                outcome=outcome,
                actor=resolved_actor,
                response=responses,
                failure=failure,
                alert_text=alert_text,
                command=command,
            )
            raise ProbeLockError(reason)
        self._probe_locked = locked
        return self._record_event(
            "probe_lock",
            subsystem="probe",
            actor=resolved_actor,
            payload={
                "action": action,
                "command": command,
                "outcome": "ok",
                "state": self._probe_lock_contract.accepted_state,
                "locked": locked,
                "response": list(responses),
            },
        )

    def record_probe_telemetry(
        self,
        status: StatusReport,
        *,
        operation: str,
        step: int,
        point_index: int | None = None,
        actor: str | None = None,
    ) -> Event:
        """Persist one probe-telemetry sample with a non-decreasing monotonic stamp."""
        if not operation:
            raise SessionError("probe telemetry requires an operation name")
        if step < 0:
            raise SessionError("probe telemetry step must be a non-negative integer")
        timestamp = self._monotonic()
        if (
            self._last_telemetry_monotonic is not None
            and timestamp < self._last_telemetry_monotonic
        ):
            raise SessionError("probe telemetry monotonic timestamp moved backwards")
        self._last_telemetry_monotonic = timestamp
        payload: dict[str, object] = {
            "monotonic_s": timestamp,
            "operation": operation,
            "step": step,
            "point_index": point_index,
            "state": status.state,
            "position": None if status.position is None else list(status.position),
            "position_kind": status.position_kind,
            "wco": None if status.wco is None else list(status.wco),
            "pins": sorted(status.pins),
            "feed": status.feed,
        }
        return self._record_event(
            "probe_telemetry",
            subsystem="probe",
            actor=actor or self._actor,
            payload=payload,
        )

    def poll_probe_telemetry(
        self,
        *,
        operation: str,
        step: int,
        point_index: int | None = None,
        actor: str | None = None,
    ) -> StatusReport:
        """Send ``?``, persist its status as telemetry and return the parsed report."""
        resolved_actor = actor or self._actor
        metadata: dict[str, object] = {
            "probe_operation": operation,
            "probe_step": step,
        }
        if point_index is not None:
            metadata["probe_index"] = point_index
        responses = self.command(
            "?",
            actor=resolved_actor,
            subsystem="probe",
            metadata=metadata,
        )
        status = _status_report(responses, "probe telemetry")
        self.record_probe_telemetry(
            status,
            operation=operation,
            step=step,
            point_index=point_index,
            actor=resolved_actor,
        )
        return status

    def poll_status_report(self, *, actor: str | None = None) -> StatusReport:
        """Query ``?`` and return the parsed status report without persisting telemetry."""
        responses = self.command("?", actor=actor or self._actor, subsystem="session")
        return _status_report(responses, "status query")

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

    def emergency_stop(self, *, actor: str = "emergency") -> None:
        """Stop any machine operation immediately on any axis, unconditionally.

        Writes the firmware soft-stop realtime byte (0x87) directly to the
        transport; no state, busy, homing or probe precheck applies. Firmware
        stops with deceleration, flushes the planner and returns to Idle with
        no Alarm, reset or coordinate loss (docs/specs/cnc_sender_emergency_stop.md).
        """
        self.soft_stop(actor=actor)

    def soft_stop(self, *, actor: str = "emergency") -> None:
        """Write the firmware soft-stop realtime byte (0x87), unconditionally."""
        _log, transport = self._require_open()
        with self._write_lock:
            transport.write(EMERGENCY_STOP_BYTES)
        with contextlib.suppress(Exception):
            self._record_event(
                "realtime_cmd",
                subsystem="realtime",
                actor=actor,
                payload={"byte": EMERGENCY_STOP_BYTES.hex(), "kind": "soft_stop"},
            )
            self._flush()
        self._notify(self.on_tx, f"0x{EMERGENCY_STOP_BYTES.hex()}")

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
        self._raise_if_probe_failure()
        resolved_actor = actor or self._actor
        if (
            self._probe_locked
            and self._is_probe_lock_command(text) is None
            and self._has_xy_motion(text)
        ):
            failure = ProbeLockFailure(
                reason="X/Y motion refused while probe lock is active",
                line=text,
                code=None,
            )
            self._record_probe_lock_failure(
                text,
                action="motion",
                outcome="refused",
                actor=resolved_actor,
                response=(),
                failure=failure,
            )
            raise ProbeLockError(f"probe lock is active; refusing X/Y line '{text}' before write")
        self._corr += 1
        corr_id = f"c{self._corr}"
        wire_bytes = (text + "\n").encode("utf-8")
        sent_payload: dict[str, object] = {"line": text, "bytes": len(wire_bytes)}
        if metadata is not None:
            sent_payload.update(metadata)
        self._push_pending(corr_id, text, actor=resolved_actor)
        self._record_event(
            "line_sent",
            subsystem=subsystem,
            actor=resolved_actor,
            corr_id=corr_id,
            payload=sent_payload,
        )
        self._notify(self.on_tx, text)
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
        deadline = None if self._timeout is None else time.monotonic() + self._timeout
        idle_deadline = time.monotonic() + _RESET_DRAIN_SECONDS
        while True:
            self._ensure_not_cancelled()
            chunk = self._transport_read(transport, 0.05)
            if chunk:
                idle_deadline = time.monotonic() + _RESET_DRAIN_SECONDS
                self._line_queue.extend(self._framer.feed(chunk))
                while self._line_queue:
                    self._record_reset_line(self._line_queue.popleft(), actor)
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
        if isinstance(parsed, ProbeGuardEvent):
            self._record_probe_guard(parsed, actor)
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
        self._reset_framing()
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
            try:
                self._transport.close()
            except (TransportError, OSError) as exc:
                if self._log is not None:
                    self._record_event(
                        "transport_error",
                        subsystem="transport",
                        actor=self._actor,
                        payload={"kind": "close_error", "error": str(exc)},
                    )
                    self._flush()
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
        return text.strip() == "?" and subsystem in {"session", "preflight", "probe", "job"}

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
            if self.on_event is not None:
                self.on_event(SessionEvent(generation=self._generation, event=event))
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

    def _notify_status(self) -> None:
        if self.on_status is not None:
            self.on_status(self.machine)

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
            with self._write_lock:
                transport.write(data)
        except (TransportError, OSError) as exc:
            self._reset_framing()
            self._record_gap("connection_lost", self._actor)
            raise ConnectionLostError(str(exc)) from exc

    def _transport_read(self, transport: Transport, timeout: float | None = None) -> bytes:
        try:
            return transport.read(timeout)
        except (TransportError, OSError) as exc:
            self._reset_framing()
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
    "PROBE_LOCK_PATH",
    "PROBE_TELEMETRY_HZ",
    "ConnectionLostError",
    "MachineResetError",
    "ProbeFailureError",
    "ProbeGuardError",
    "ProbeLockContract",
    "ProbeLockError",
    "ProbeLockFailure",
    "Session",
    "SessionCancelledError",
    "SessionError",
    "SessionProjection",
    "load_probe_lock_contract",
]
