"""Bounded, deterministic reduction of the append-only event journal.

The reducer streams one event at a time. It keeps bounded aggregates (1 Hz
status buckets, repeated-pattern counts, correlation summaries) and never loads
the archive into memory. Wall-clock timestamps are not part of the digest; the
status timeline is expressed as relative second buckets, so two reductions of
the same journal are byte-identical.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections import Counter, deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import cast

from harness.common.hashing import canonical_sha
from tools.cnc_sender.events import Event, read_events
from tools.cnc_sender.protocol import ProtocolError, StatusReport, parse_status

DIGEST_SCHEMA_VERSION = 1
DIGEST_CAP_BYTES = 128 * 1024
_MAX_BUCKETS = 600
_MAX_PATTERNS = 128
_MAX_SESSION_EVENTS = 128
_MAX_ERROR_WINDOWS = 32
_MAX_MESSAGES = 32
_SIGNATURE_LIMIT = 160
_BASELINE_COMMANDS = frozenset({"$I", "$$", "$#", "$G"})
_SESSION_EVENT_TYPES = frozenset({"session_start", "gap", "reconnect"})
_PATTERN_EVENT_TYPES = frozenset(
    {"line_sent", "ack", "realtime_cmd", "buffer_accounting", "transform_applied"}
)
_MESSAGE_LINE = re.compile(r"^\[MSG:(.*)\]$")
Digest = dict[str, object]


class DigestBudgetError(Exception):
    """The digest cannot satisfy the hard cap without dropping error events."""


@dataclass
class _Extrema:
    low: float | None = None
    high: float | None = None

    def add(self, value: float) -> None:
        self.low = value if self.low is None else min(self.low, value)
        self.high = value if self.high is None else max(self.high, value)

    def merge(self, other: _Extrema) -> None:
        if other.low is not None:
            self.add(other.low)
        if other.high is not None:
            self.add(other.high)

    def to_json(self) -> list[float] | None:
        if self.low is None:
            return None
        high = self.low if self.high is None else self.high
        return [self.low, high]


@dataclass
class _Bucket:
    second: int
    span: int = 1
    samples: int = 0
    states: Counter[str] = field(default_factory=lambda: Counter[str]())
    kinds: Counter[str] = field(default_factory=lambda: Counter[str]())
    positions: dict[int, _Extrema] = field(
        default_factory=lambda: {0: _Extrema(), 1: _Extrema(), 2: _Extrema(), 3: _Extrema()}
    )
    feed: _Extrema = field(default_factory=_Extrema)
    spindle: _Extrema = field(default_factory=_Extrema)
    blocks: _Extrema = field(default_factory=_Extrema)
    rx_bytes: _Extrema = field(default_factory=_Extrema)
    pins: set[str] = field(default_factory=set[str])
    overrides: list[_Extrema] = field(default_factory=lambda: [_Extrema(), _Extrema(), _Extrema()])

    def add(self, status: StatusReport) -> None:
        self.samples += 1
        self.states[status.state] += 1
        if status.position_kind is not None:
            self.kinds[status.position_kind] += 1
        for index, value in enumerate(status.position or ()):
            if index in self.positions:
                self.positions[index].add(value)
        if status.feed is not None:
            self.feed.add(status.feed)
        if status.spindle is not None:
            self.spindle.add(status.spindle)
        if status.buffer is not None:
            self.blocks.add(float(status.buffer.blocks_available))
            self.rx_bytes.add(float(status.buffer.rx_bytes_available))
        self.pins.update(status.pins)
        if status.overrides is not None:
            self.overrides[0].add(float(status.overrides.feed))
            self.overrides[1].add(float(status.overrides.rapid))
            self.overrides[2].add(float(status.overrides.spindle))

    def merge(self, other: _Bucket) -> None:
        self.span += other.span
        self.samples += other.samples
        self.states.update(other.states)
        self.kinds.update(other.kinds)
        for index, extrema in other.positions.items():
            self.positions[index].merge(extrema)
        self.feed.merge(other.feed)
        self.spindle.merge(other.spindle)
        self.blocks.merge(other.blocks)
        self.rx_bytes.merge(other.rx_bytes)
        self.pins.update(other.pins)
        for index, extrema in enumerate(other.overrides):
            self.overrides[index].merge(extrema)

    def to_json(self) -> Digest:
        return {
            "second": self.second,
            "span_seconds": self.span,
            "samples": self.samples,
            "states": dict(sorted(self.states.items())),
            "position_kind": dict(sorted(self.kinds.items())),
            "x": self.positions[0].to_json(),
            "y": self.positions[1].to_json(),
            "z": self.positions[2].to_json(),
            "feed": self.feed.to_json(),
            "spindle": self.spindle.to_json(),
            "buffer_blocks": self.blocks.to_json(),
            "buffer_rx": self.rx_bytes.to_json(),
            "pins": sorted(self.pins),
            "overrides": [item.to_json() for item in self.overrides],
        }


@dataclass
class _Pattern:
    event_type: str
    subsystem: str
    signature: str
    count: int
    first_seq: int
    last_seq: int


@dataclass
class _Pending:
    line: str
    actor: str
    seq: int


def _parse_ts(value: str) -> int | None:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return int(moment.timestamp() * 1000)


def _signature(event: Event) -> str | None:
    if event.type not in _PATTERN_EVENT_TYPES:
        return None
    if event.type in {"line_sent", "ack"}:
        text = event.payload.get("line")
    elif event.type == "realtime_cmd":
        text = event.payload.get("byte")
    elif event.type == "buffer_accounting":
        text = event.payload.get("state")
    else:
        text = canonical_sha(dict(event.payload))[:16]
    if not isinstance(text, str):
        text = ""
    return text[:_SIGNATURE_LIMIT]


def _baseline_lines(lines: Iterable[object]) -> tuple[str, ...]:
    return tuple(str(item) for item in lines if str(item) != "ok")


def _baseline_diff(
    old: Mapping[str, tuple[str, ...]], new: Mapping[str, tuple[str, ...]]
) -> list[Digest]:
    changes: list[Digest] = []
    for command in sorted(set(old) | set(new)):
        before = set(old.get(command, ()))
        after = set(new.get(command, ()))
        added = sorted(after - before)
        removed = sorted(before - after)
        if added or removed:
            changes.append({"command": command, "added": added, "removed": removed})
    return changes


class _Builder:
    def __init__(self) -> None:
        self.event_count = 0
        self.first_seq = 0
        self.last_seq = 0
        self.by_type: Counter[str] = Counter()
        self.actors: Counter[str] = Counter()
        self.subsystems: Counter[str] = Counter()
        self.schema_versions: set[int] = set()
        self.sessions = 0
        self.gaps = 0
        self.reconnects = 0
        self.overflow = 0
        self.session_events: list[Digest] = []
        self.session_events_omitted = 0
        self.buckets: deque[_Bucket] = deque()
        self.overall = _Bucket(second=0, span=0)
        self.first_ts_ms: int | None = None
        self.last_second = 0
        self.patterns: dict[tuple[str, str, str], _Pattern] = {}
        self.patterns_omitted = 0
        self.pending: dict[str, _Pending] = {}
        self.acked = 0
        self.unmatched_acks = 0
        self.error_items: list[Digest] = []
        self.errors_by_code: Counter[str] = Counter()
        self.transport_items: list[Digest] = []
        self.transport_by_kind: Counter[str] = Counter()
        self.messages: Counter[str] = Counter()
        self.messages_omitted = 0
        self.baseline_snapshot: dict[str, tuple[str, ...]] = {}
        self.last_baseline: dict[str, tuple[str, ...]] = {}
        self.baseline_diffs: list[Digest] = []
        self.truncated = False
        self.omitted_buckets = 0

    def add(self, event: Event) -> None:
        self.event_count += 1
        if self.first_seq == 0:
            self.first_seq = event.seq
        self.last_seq = event.seq
        self.by_type[event.type] += 1
        self.actors[event.actor] += 1
        self.subsystems[event.subsystem] += 1
        self.schema_versions.add(event.schema_version)
        self._advance_clock(event)
        self._add_pattern(event)
        if event.type == "line_sent":
            self._on_line_sent(event)
        elif event.type == "ack":
            self._on_ack(event)
        elif event.type == "line_error":
            self._on_line_error(event)
        elif event.type == "buffer_accounting":
            self._on_buffer(event)
        elif event.type in _SESSION_EVENT_TYPES:
            self._on_session_event(event)
        elif event.type == "transport_error":
            self._on_transport_error(event)
        elif event.type == "overflow":
            self.overflow += 1

    def _advance_clock(self, event: Event) -> None:
        moment = _parse_ts(event.ts)
        if moment is None:
            return
        if self.first_ts_ms is None:
            self.first_ts_ms = moment
        self.last_second = max(0, (moment - self.first_ts_ms) // 1000)

    def _add_pattern(self, event: Event) -> None:
        signature = _signature(event)
        if signature is None:
            return
        key = (event.type, event.subsystem, signature)
        pattern = self.patterns.get(key)
        if pattern is not None:
            pattern.count += 1
            pattern.last_seq = event.seq
            return
        if len(self.patterns) >= _MAX_PATTERNS:
            self.patterns_omitted += 1
            return
        self.patterns[key] = _Pattern(
            event_type=event.type,
            subsystem=event.subsystem,
            signature=signature,
            count=1,
            first_seq=event.seq,
            last_seq=event.seq,
        )

    def _on_line_sent(self, event: Event) -> None:
        line = event.payload.get("line")
        if event.corr_id is not None and isinstance(line, str):
            self.pending[event.corr_id] = _Pending(line=line, actor=event.actor, seq=event.seq)

    def _on_ack(self, event: Event) -> None:
        if event.corr_id is not None and self.pending.pop(event.corr_id, None) is not None:
            self.acked += 1
        elif event.corr_id is not None:
            self.unmatched_acks += 1
        line = event.payload.get("line")
        response = event.payload.get("response")
        if not isinstance(line, str) or not isinstance(response, list):
            return
        lines = cast(list[object], response)
        if line in _BASELINE_COMMANDS:
            self.baseline_snapshot[line] = _baseline_lines(lines)
        for raw in lines:
            text = str(raw)
            message = _MESSAGE_LINE.fullmatch(text)
            if message is not None:
                self._add_message(message.group(1))
            if not (text.startswith("<") and text.endswith(">")):
                continue
            with contextlib.suppress(ProtocolError):
                self._add_status(parse_status(text))

    def _add_message(self, text: str) -> None:
        if text in self.messages:
            self.messages[text] += 1
        elif len(self.messages) < _MAX_MESSAGES:
            self.messages[text] = 1
        else:
            self.messages_omitted += 1

    def _add_status(self, status: StatusReport) -> None:
        self.overall.add(status)
        if not self.buckets or self.buckets[-1].second != self.last_second:
            self.buckets.append(_Bucket(second=self.last_second))
        self.buckets[-1].add(status)
        while len(self.buckets) > _MAX_BUCKETS:
            first = self.buckets.popleft()
            second = self.buckets.popleft()
            first.merge(second)
            self.buckets.appendleft(first)

    def _on_buffer(self, event: Event) -> None:
        blocks = event.payload.get("blocks_available")
        rx_bytes = event.payload.get("rx_bytes_available")
        if not isinstance(blocks, int) or not isinstance(rx_bytes, int):
            return
        target = self.buckets[-1] if self.buckets else self.overall
        target.blocks.add(float(blocks))
        target.rx_bytes.add(float(rx_bytes))

    def _on_line_error(self, event: Event) -> None:
        pending = self.pending.pop(event.corr_id, None) if event.corr_id else None
        code = event.payload.get("code")
        code_text = code if isinstance(code, str) else "unknown"
        self.errors_by_code[code_text] += 1
        item: Digest = {
            "seq": event.seq,
            "actor": event.actor,
            "corr_id": event.corr_id,
            "line": event.payload.get("line", ""),
            "code": code_text,
            "cause": event.payload.get("cause", "unknown"),
            "checks": event.payload.get("checks", []),
        }
        if pending is not None:
            item["line_sent_seq"] = pending.seq
            item["line_actor"] = pending.actor
        self.error_items.append(item)

    def _on_session_event(self, event: Event) -> None:
        if event.type == "session_start":
            self._finalize_baseline()
            self.sessions += 1
        elif event.type == "gap":
            self.gaps += 1
        elif event.type == "reconnect":
            self.reconnects += 1
        if len(self.session_events) < _MAX_SESSION_EVENTS:
            self.session_events.append(
                {
                    "seq": event.seq,
                    "type": event.type,
                    "actor": event.actor,
                    "payload": dict(event.payload),
                }
            )
        else:
            self.session_events_omitted += 1

    def _on_transport_error(self, event: Event) -> None:
        kind = event.payload.get("kind")
        kind_text = kind if isinstance(kind, str) else "unknown"
        self.transport_by_kind[kind_text] += 1
        self.transport_items.append(
            {
                "seq": event.seq,
                "actor": event.actor,
                "corr_id": event.corr_id,
                "kind": kind_text,
                "line": event.payload.get("line", ""),
            }
        )

    def _finalize_baseline(self) -> None:
        if not self.baseline_snapshot:
            return
        if self.last_baseline:
            diff = _baseline_diff(self.last_baseline, self.baseline_snapshot)
            if diff:
                self.baseline_diffs.append({"from_session": max(1, self.sessions), "changes": diff})
        self.last_baseline = dict(self.baseline_snapshot)
        self.baseline_snapshot.clear()

    def _payload(self) -> Digest:
        if self.last_baseline or self.baseline_snapshot:
            current = self.last_baseline or self.baseline_snapshot
            baseline: Digest = {
                "commands": sorted(current),
                "sha256": canonical_sha({key: list(value) for key, value in current.items()}),
                "diffs": self.baseline_diffs,
            }
        else:
            baseline = {"commands": [], "sha256": canonical_sha({}), "diffs": []}
        patterns = [
            {
                "type": item.event_type,
                "subsystem": item.subsystem,
                "signature": item.signature,
                "count": item.count,
                "first_seq": item.first_seq,
                "last_seq": item.last_seq,
            }
            for item in self.patterns.values()
        ]
        patterns.sort(key=lambda item: (-cast(int, item["count"]), cast(int, item["first_seq"])))
        status = self.overall.to_json()
        status["buckets"] = [item.to_json() for item in self.buckets]
        status["omitted_buckets"] = self.omitted_buckets
        payload: Digest = {
            "schema_version": DIGEST_SCHEMA_VERSION,
            "event_schema_versions": sorted(self.schema_versions),
            "events": {
                "total": self.event_count,
                "first_seq": self.first_seq,
                "last_seq": self.last_seq,
                "by_type": dict(sorted(self.by_type.items())),
                "actors": dict(sorted(self.actors.items())),
                "subsystems": dict(sorted(self.subsystems.items())),
            },
            "sessions": {
                "starts": self.sessions,
                "gaps": self.gaps,
                "reconnects": self.reconnects,
                "overflow": self.overflow,
                "events": self.session_events,
                "events_omitted": self.session_events_omitted,
            },
            "baseline": baseline,
            "status": status,
            "messages": {
                "counts": dict(sorted(self.messages.items())),
                "omitted": self.messages_omitted,
            },
            "patterns": {"items": patterns, "omitted": self.patterns_omitted},
            "correlations": {
                "acked": self.acked,
                "errors": len(self.error_items),
                "pending": len(self.pending),
                "unmatched_acks": self.unmatched_acks,
                "error_windows": self.error_items[-_MAX_ERROR_WINDOWS:],
                "error_windows_omitted": max(0, len(self.error_items) - _MAX_ERROR_WINDOWS),
            },
            "errors": {
                "count": len(self.error_items),
                "by_code": dict(sorted(self.errors_by_code.items())),
                "items": self.error_items,
            },
            "transport": {
                "errors": len(self.transport_items),
                "by_kind": dict(sorted(self.transport_by_kind.items())),
                "items": self.transport_items,
            },
            "truncated": self.truncated,
        }
        return payload

    def finish(self) -> Digest:
        self._finalize_baseline()
        payload = self._payload()
        while len(canonical_json(payload).encode("utf-8")) > DIGEST_CAP_BYTES - 128:
            if self.buckets:
                self.buckets.popleft()
                self.omitted_buckets += 1
                self.truncated = True
            elif self.patterns:
                key = next(reversed(self.patterns))
                self.patterns_omitted += self.patterns[key].count
                del self.patterns[key]
                self.truncated = True
            elif self.session_events:
                self.session_events.pop(0)
                self.session_events_omitted += 1
                self.truncated = True
            else:
                raise DigestBudgetError(
                    "digest exceeds the hard cap even after trimming non-error sections"
                )
            payload = self._payload()
        payload["digest_sha256"] = canonical_sha(payload)
        if len(canonical_json(payload).encode("utf-8")) > DIGEST_CAP_BYTES:
            raise DigestBudgetError("digest with its hash exceeds the hard cap")
        return payload


def build_digest(events: Iterable[Event]) -> Digest:
    builder = _Builder()
    for event in events:
        builder.add(event)
    return builder.finish()


def digest_from_file(path: Path) -> Digest:
    return build_digest(read_events(path))


def canonical_json(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def digest_json(digest: Digest) -> str:
    return canonical_json(digest)


def _section(digest: Digest, key: str) -> Mapping[str, object]:
    value = digest.get(key)
    if not isinstance(value, dict):
        return {}
    return cast(Mapping[str, object], value)


def _number(mapping: Mapping[str, object], key: str) -> int:
    value = mapping.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _baseline_commands_text(baseline: Mapping[str, object]) -> str:
    commands = baseline.get("commands")
    if not isinstance(commands, list):
        return ""
    return ", ".join(str(item) for item in cast(list[object], commands))


def digest_markdown(digest: Digest) -> str:
    events = _section(digest, "events")
    sessions = _section(digest, "sessions")
    errors = _section(digest, "errors")
    correlations = _section(digest, "correlations")
    transport = _section(digest, "transport")
    status = _section(digest, "status")
    baseline = _section(digest, "baseline")
    lines = [
        "# CNC sender digest",
        "",
        f"- events: {_number(events, 'total')} "
        f"(seq {_number(events, 'first_seq')}..{_number(events, 'last_seq')})",
        f"- sessions: {_number(sessions, 'starts')}, gaps: {_number(sessions, 'gaps')}, "
        f"reconnects: {_number(sessions, 'reconnects')}",
        f"- status samples: {_number(status, 'samples')}",
        f"- line errors: {_number(errors, 'count')}; "
        f"acked: {_number(correlations, 'acked')}; "
        f"pending: {_number(correlations, 'pending')}",
        f"- transport errors: {_number(transport, 'errors')}",
        f"- baseline commands: {_baseline_commands_text(baseline)}",
        f"- truncated: {digest.get('truncated', False)}",
    ]
    by_code = errors.get("by_code")
    if isinstance(by_code, dict) and by_code:
        lines.extend(["", "## Errors", ""])
        for code, count in sorted(cast(Mapping[str, object], by_code).items()):
            lines.append(f"- `{code}`: {count}")
    states = status.get("states")
    if isinstance(states, dict) and states:
        lines.extend(["", "## States", ""])
        for state, count in sorted(cast(Mapping[str, object], states).items()):
            lines.append(f"- {state}: {count}")
    lines.extend(["", f"digest sha256: `{digest.get('digest_sha256', '')}`", ""])
    return "\n".join(lines)


__all__ = [
    "DIGEST_CAP_BYTES",
    "DIGEST_SCHEMA_VERSION",
    "Digest",
    "DigestBudgetError",
    "build_digest",
    "canonical_json",
    "digest_from_file",
    "digest_json",
    "digest_markdown",
]
