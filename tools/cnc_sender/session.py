from __future__ import annotations

import fcntl
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import cast

from harness.common.gcode_contract import GrblResponses, load_grbl_responses
from tools.cnc_sender.events import Event, EventLog, read_events
from tools.cnc_sender.serial_io import (
    DEFAULT_BAUD,
    ENV_PORT,
    SerialLineFramer,
    open_serial,
    resolve_port,
)
from tools.cnc_sender.transport import SerialTransport, Transport

TransportFactory = Callable[[str, int], Transport]
_BASELINE_COMMANDS = ("$I", "$$", "$#", "$G", "?")
_REALTIME_BYTES = frozenset({b"!", b"~", b"\x18"})
_SERIAL_SETTLE_SECONDS = 1.5


class SessionError(Exception):
    """The session is closed, locked or the transport failed."""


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


def _error_code(responses: tuple[str, ...] | list[str]) -> str | None:
    for line in responses:
        if line.startswith(("error:", "ALARM:")):
            return line
    return None


def _parse_state(responses: tuple[str, ...]) -> str | None:
    for line in responses:
        if line.startswith("<") and line.endswith(">"):
            return line[1:-1].split("|", 1)[0]
    return None


def _event_baseline(event: Event) -> tuple[str, tuple[str, ...]] | None:
    if event.type != "ack":
        return None
    line = event.payload.get("line")
    response = event.payload.get("response")
    if not isinstance(line, str) or not isinstance(response, list):
        return None
    return line, tuple(str(item) for item in cast(list[object], response))


def _event_error(event: Event) -> str | None:
    if event.type != "line_error":
        return None
    code = event.payload.get("code")
    return code if isinstance(code, str) else None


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
        timeout: float = 2.0,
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
        self._log: EventLog | None = None
        self._transport: Transport | None = None
        self._lock_fd: int | None = None
        self._corr = 0

    def open(self, port: str | None = None, baud: int = DEFAULT_BAUD) -> SessionProjection:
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

    def command(
        self,
        text: str,
        *,
        actor: str | None = None,
        subsystem: str = "stream",
    ) -> tuple[str, ...]:
        log, transport = self._require_open()
        resolved_actor = actor or self._actor
        self._corr += 1
        corr_id = f"c{self._corr}"
        wire = "?" if text.strip() == "?" else text + "\n"
        payload = wire.encode("utf-8")
        log.append(
            "line_sent",
            subsystem=subsystem,
            actor=resolved_actor,
            corr_id=corr_id,
            payload={"line": text, "bytes": len(payload)},
        )
        transport.write(payload)
        return self._read(text, corr_id, resolved_actor, subsystem)

    def _read(self, text: str, corr_id: str, actor: str, subsystem: str) -> tuple[str, ...]:
        log, transport = self._require_open()
        status = text.strip() == "?"
        framer = SerialLineFramer()
        responses: list[str] = []
        deadline = time.monotonic() + self._timeout
        while True:
            chunk = transport.read(0.05)
            for line in framer.feed(chunk):
                responses.append(line)
                if _is_terminal(line, status):
                    self._emit_terminal(tuple(responses), text, corr_id, actor, subsystem)
                    return tuple(responses)
            if time.monotonic() >= deadline:
                log.append(
                    "transport_error",
                    subsystem="transport",
                    actor=actor,
                    corr_id=corr_id,
                    payload={"kind": "timeout", "line": text},
                )
                log.flush()
                raise SessionError(f"timeout waiting for a response to '{text}'")
            if not chunk:
                time.sleep(0.01)

    def _emit_terminal(
        self,
        responses: tuple[str, ...],
        text: str,
        corr_id: str,
        actor: str,
        subsystem: str,
    ) -> None:
        log, _ = self._require_open()
        code = _error_code(responses)
        if code is None:
            log.append(
                "ack",
                subsystem=subsystem,
                actor=actor,
                corr_id=corr_id,
                payload={"line": text, "response": list(responses)},
            )
            return
        payload: dict[str, object] = {
            "line": text,
            "code": code,
            "response": list(responses),
        }
        diagnostic = self._responses.responses.get(code)
        if diagnostic is None:
            payload["cause"] = "unknown"
            payload["checks"] = []
        else:
            payload["cause"] = diagnostic.cause
            payload["checks"] = list(diagnostic.checks)
        log.append(
            "line_error",
            subsystem=subsystem,
            actor=actor,
            corr_id=corr_id,
            payload=payload,
        )

    def realtime(self, byte: bytes, *, actor: str | None = None) -> None:
        log, transport = self._require_open()
        if byte not in _REALTIME_BYTES:
            raise SessionError(f"unsupported realtime byte {byte!r}")
        log.append(
            "realtime_cmd",
            subsystem="realtime",
            actor=actor or self._actor,
            payload={"byte": byte.hex()},
        )
        transport.write(byte)

    def reconnect(self, port: str | None = None, baud: int = DEFAULT_BAUD) -> SessionProjection:
        log, transport = self._require_open()
        resolved = port or resolve_port(None, os.environ.get(ENV_PORT))
        log.append(
            "gap",
            subsystem="session",
            actor=self._actor,
            payload={"reason": "reconnect"},
        )
        log.flush()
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
    def projection(self) -> SessionProjection:
        if not self._journal_path.is_file():
            return SessionProjection(0, 0, "Unknown", {}, None)
        if self._log is not None:
            self._log.flush()
        events = list(read_events(self._journal_path))
        baseline: dict[str, tuple[str, ...]] = {}
        state = "Unknown"
        last_error: str | None = None
        for event in events:
            error = _event_error(event)
            if error is not None:
                last_error = error
            entry = _event_baseline(event)
            if entry is not None:
                line, lines = entry
                if line in _BASELINE_COMMANDS:
                    baseline[line] = lines
                if line == "?":
                    parsed = _parse_state(lines)
                    if parsed is not None:
                        state = parsed
            if event.type == "gap":
                state = "Unknown"
        return SessionProjection(
            event_count=len(events),
            last_seq=events[-1].seq if events else 0,
            state=state,
            baseline=baseline,
            last_error=last_error,
        )

    def release(self) -> None:
        if self._transport is not None:
            if self._log is not None:
                self._log.append(
                    "transport_error",
                    subsystem="transport",
                    actor=self._actor,
                    payload={"kind": "close"},
                )
                self._log.flush()
            self._transport.close()
            self._transport = None
        if self._log is not None:
            self._log.close()
            self._log = None
        self._release_lock()

    def close(self) -> None:
        self.release()

    def _emit(
        self,
        event_type: str,
        *,
        subsystem: str,
        payload: Mapping[str, object],
        actor: str | None = None,
        corr_id: str | None = None,
    ) -> None:
        log, _ = self._require_open()
        log.append(
            event_type,
            subsystem=subsystem,
            actor=actor or self._actor,
            corr_id=corr_id,
            payload=payload,
        )

    def _flush(self) -> None:
        if self._log is not None:
            self._log.flush()

    def _require_open(self) -> tuple[EventLog, Transport]:
        if self._log is None or self._transport is None:
            raise SessionError("session is not open")
        return self._log, self._transport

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


__all__ = ["Session", "SessionError", "SessionProjection"]
