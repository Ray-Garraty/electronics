from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType, TracebackType
from typing import TextIO, cast

SCHEMA_VERSION = 1

RESERVED_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "line_sent",
        "ack",
        "line_error",
        "buffer_accounting",
        "realtime_cmd",
        "transport_error",
        "session_start",
        "gap",
        "reconnect",
        "transform_applied",
    }
)
JOB_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "job_start",
        "job_end",
        "job_pause",
        "job_resume",
        "job_abort",
        "alert",
        "preflight",
    }
)
PROBE_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "probe_start",
        "probe_point",
        "probe_end",
        "probe_fail",
        "probe_trigger",
        "probe_guard",
        "probe_lock",
        "probe_telemetry",
    }
)
MOTION_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "jog_start",
        "jog_end",
        "jog_cancel",
        "limit_hit",
        "work_zero",
        "goto_work_start",
        "goto_work_end",
        "z_probe_start",
        "z_probe_end",
        "z_probe_fail",
        "home_start",
        "home_end",
        "home_fail",
    }
)
EVENT_TYPES: frozenset[str] = (
    RESERVED_EVENT_TYPES | JOB_EVENT_TYPES | PROBE_EVENT_TYPES | MOTION_EVENT_TYPES | {"overflow"}
)


class EventError(Exception):
    """An event is malformed or a write would lose an event."""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _field(record: Mapping[str, object], key: str) -> object:
    if key not in record:
        raise EventError(f"missing field '{key}'")
    return record[key]


def _as_int(value: object, key: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise EventError(f"field '{key}' must be an integer")
    return value


def _as_str(value: object, key: str) -> str:
    if not isinstance(value, str) or not value:
        raise EventError(f"field '{key}' must be a non-empty string")
    return value


def _as_optional_str(value: object, key: str) -> str | None:
    if value is None:
        return None
    return _as_str(value, key)


def _as_payload(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise EventError("field 'payload' must be an object")
    return cast(Mapping[str, object], value)


@dataclass(frozen=True)
class Event:
    seq: int
    ts: str
    actor: str
    type: str
    subsystem: str
    payload: Mapping[str, object]
    corr_id: str | None = None
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.seq <= 0:
            raise EventError("seq must be a positive integer")
        if not self.ts:
            raise EventError("ts must be a non-empty string")
        if not self.actor:
            raise EventError("actor must be a non-empty string")
        if self.type not in EVENT_TYPES:
            raise EventError(f"unknown event type '{self.type}'")
        if not self.subsystem:
            raise EventError("subsystem must be a non-empty string")
        if self.schema_version != SCHEMA_VERSION:
            raise EventError(f"unsupported schema_version {self.schema_version}")
        if self.corr_id is not None and not self.corr_id:
            raise EventError("corr_id must be non-empty when set")
        if not isinstance(cast(object, self.payload), Mapping):
            raise EventError("payload must be a mapping")
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))

    def to_json(self) -> str:
        return json.dumps(
            {
                "schema_version": self.schema_version,
                "seq": self.seq,
                "ts": self.ts,
                "actor": self.actor,
                "type": self.type,
                "subsystem": self.subsystem,
                "corr_id": self.corr_id,
                "payload": dict(self.payload),
            },
            sort_keys=True,
            separators=(",", ":"),
        )

    @classmethod
    def from_json(cls, line: str, *, lineno: int | None = None) -> Event:
        where = f"line {lineno}: " if lineno is not None else ""
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise EventError(f"{where}invalid JSON: {exc.msg}") from exc
        if not isinstance(raw, dict):
            raise EventError(f"{where}event must be a JSON object")
        record = cast(Mapping[str, object], raw)
        try:
            return cls(
                seq=_as_int(_field(record, "seq"), "seq"),
                ts=_as_str(_field(record, "ts"), "ts"),
                actor=_as_str(_field(record, "actor"), "actor"),
                type=_as_str(_field(record, "type"), "type"),
                subsystem=_as_str(_field(record, "subsystem"), "subsystem"),
                payload=_as_payload(_field(record, "payload")),
                corr_id=_as_optional_str(record.get("corr_id"), "corr_id"),
                schema_version=_as_int(_field(record, "schema_version"), "schema_version"),
            )
        except EventError as exc:
            raise EventError(f"{where}{exc}") from exc


@dataclass(frozen=True)
class SessionEvent:
    generation: int
    event: Event


def read_events(path: Path) -> Iterator[Event]:
    previous = 0
    with path.open("r", encoding="utf-8") as stream:
        for lineno, line in enumerate(stream, start=1):
            text = line.strip()
            if not text:
                continue
            event = Event.from_json(text, lineno=lineno)
            if event.seq <= previous:
                raise EventError(
                    f"line {lineno}: seq {event.seq} is not strictly increasing after {previous}"
                )
            previous = event.seq
            yield event


_PROBE_TERMINAL_TYPES = frozenset({"probe_end", "probe_fail", "z_probe_end", "z_probe_fail"})
_PROBE_TELEMETRY_KEYS = (
    "telemetry_count",
    "first_activated_seq",
    "last_inactive_seq",
    "stop_seq",
)


def probe_telemetry_summary(path: Path) -> dict[str, object]:
    """Return the latest recorded probe telemetry summary from a journal."""
    summary: dict[str, object] = {}
    for key in _PROBE_TELEMETRY_KEYS:
        summary[key] = None
    summary["telemetry_count"] = 0
    if not path.is_file():
        return summary
    for event in read_events(path):
        if event.type not in _PROBE_TERMINAL_TYPES:
            continue
        for key in _PROBE_TELEMETRY_KEYS:
            value = event.payload.get(key)
            if value is None or (isinstance(value, int) and not isinstance(value, bool)):
                summary[key] = value
    return summary


def _last_seq(path: Path) -> int:
    if not path.is_file():
        return 0
    last = 0
    for event in read_events(path):
        last = event.seq
    return last


class EventLog:
    def __init__(
        self,
        path: Path,
        *,
        actor: str = "sender",
        max_queue: int = 256,
        clock: Callable[[], str] | None = None,
    ) -> None:
        if max_queue < 1:
            raise EventError("max_queue must be at least 1")
        if not actor:
            raise EventError("actor must be a non-empty string")
        self._path = path
        self._actor = actor
        self._max_queue = max_queue
        self._clock = clock or _utc_now
        self._seq = _last_seq(path)
        self._queue: list[Event] = []
        self._stream: TextIO | None = None
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._path

    @property
    def pending(self) -> int:
        return len(self._queue)

    def _next(
        self,
        event_type: str,
        subsystem: str,
        payload: Mapping[str, object] | None,
        actor: str | None,
        corr_id: str | None,
    ) -> Event:
        self._seq += 1
        return Event(
            seq=self._seq,
            ts=self._clock(),
            actor=actor or self._actor,
            type=event_type,
            subsystem=subsystem,
            payload=payload or {},
            corr_id=corr_id,
        )

    def ephemeral(
        self,
        event_type: str,
        *,
        subsystem: str,
        payload: Mapping[str, object] | None = None,
        actor: str | None = None,
        corr_id: str | None = None,
        seq: int = 1,
    ) -> Event:
        """Build an unjournaled event for the live in-memory projection."""
        return Event(
            seq=max(1, seq),
            ts=self._clock(),
            actor=actor or self._actor,
            type=event_type,
            subsystem=subsystem,
            payload=payload or {},
            corr_id=corr_id,
        )

    def append(
        self,
        event_type: str,
        *,
        subsystem: str,
        payload: Mapping[str, object] | None = None,
        actor: str | None = None,
        corr_id: str | None = None,
    ) -> Event:
        with self._lock:
            return self._append_locked(event_type, subsystem, payload, actor, corr_id)

    def _append_locked(
        self,
        event_type: str,
        subsystem: str,
        payload: Mapping[str, object] | None,
        actor: str | None,
        corr_id: str | None,
    ) -> Event:
        if len(self._queue) >= self._max_queue:
            self._queue.append(
                self._next(
                    "overflow",
                    "events",
                    {"pending": len(self._queue), "max_queue": self._max_queue},
                    None,
                    None,
                )
            )
            self.flush()
        event = self._next(event_type, subsystem, payload, actor, corr_id)
        self._queue.append(event)
        return event

    def flush(self) -> None:
        with self._lock:
            if not self._queue:
                return
            self._path.parent.mkdir(parents=True, exist_ok=True)
            if self._stream is None:
                self._stream = self._path.open("a", encoding="utf-8")
            for event in self._queue:
                self._stream.write(event.to_json() + "\n")
            self._stream.flush()
            self._queue.clear()

    def close(self) -> None:
        with self._lock:
            self.flush()
            if self._stream is not None:
                self._stream.close()
                self._stream = None

    def __enter__(self) -> EventLog:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


__all__ = [
    "EVENT_TYPES",
    "JOB_EVENT_TYPES",
    "MOTION_EVENT_TYPES",
    "PROBE_EVENT_TYPES",
    "RESERVED_EVENT_TYPES",
    "SCHEMA_VERSION",
    "Event",
    "EventError",
    "EventLog",
    "SessionEvent",
    "read_events",
]
