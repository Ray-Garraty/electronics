"""Grbl 1.1 response parsing and command/response correlation.

The parser is deliberately stateless about the machine: it turns one received
line into a typed value. ``GrblProtocol`` adds the two pieces of session state
Grbl requires, the active ``$`` settings and a FIFO of lines already sent, so an
``ok`` or ``error:N`` is attributed to the exact line that produced it.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TypeAlias, cast

import yaml

from harness.common.gcode_contract import GrblResponses, ResponseDiagnostic

FIRMWARE_EVENTS_PATH = Path("lib") / "sender" / "firmware_events.yaml"
PROBE_EVENTS_PATH = Path("lib") / "sender" / "probe_events.yaml"
_FIRMWARE_CONTRACT = "limit_events"
_PROBE_CONTRACT = "probe_events"

ERROR_CODE = re.compile(r"^(error|ALARM):([0-9]+)$")
RESET_BANNER = re.compile(r"^Grbl\s+[0-9]")
SETTING_LINE = re.compile(r"^\$([0-9]+)=(.+)$")
VERSION_LINE = re.compile(r"^\[VER:([^\]]*)\]$")
OPTION_LINE = re.compile(r"^\[OPT:([^\]]*)\]$")
MODAL_LINE = re.compile(r"^\[GC:([^\]]*)\]$")
MESSAGE_LINE = re.compile(r"^\[MSG:([^\]]*)\]$")
STATUS_LINE = re.compile(r"^<([^>]*)>$")


MAX_PENDING_COMMANDS = 128


class ProtocolError(Exception):
    """A received line of a known type is malformed."""


@dataclass(frozen=True)
class BufferState:
    blocks_available: int
    rx_bytes_available: int


@dataclass(frozen=True)
class Overrides:
    feed: int
    rapid: int
    spindle: int


@dataclass(frozen=True)
class StatusReport:
    raw: str
    state: str
    substate: int | None
    position_kind: str | None
    position: tuple[float, ...] | None
    wco: tuple[float, ...] | None
    buffer: BufferState | None
    pins: frozenset[str]
    overrides: Overrides | None
    feed: float | None
    spindle: float | None
    fields: Mapping[str, str]

    @property
    def probe_triggered(self) -> bool:
        return "P" in self.pins


@dataclass(frozen=True)
class Ack:
    corr_id: str | None
    line: str | None


@dataclass(frozen=True)
class ErrorResponse:
    kind: str
    number: int
    code: str
    diagnostic: ResponseDiagnostic | None
    corr_id: str | None
    line: str | None

    @property
    def known(self) -> bool:
        return self.diagnostic is not None


@dataclass(frozen=True)
class SettingLine:
    key: int
    value: float
    raw: str


@dataclass(frozen=True)
class VersionInfo:
    version: str | None
    options: str | None


@dataclass(frozen=True)
class ModalState:
    words: tuple[str, ...]


@dataclass(frozen=True)
class Message:
    text: str


@dataclass(frozen=True)
class LimitEvent:
    """A recoverable limit event parsed from ``[MSG:LIMIT_EVENT ...]`` (plan 008)."""

    axis: str
    direction: int
    state: str
    raw: str


@dataclass(frozen=True)
class ProbeGuardEvent:
    """A probe-guard event parsed from ``[MSG:PROBE_EVENT ...]`` (plan 014 C-4)."""

    axis: str
    direction: int
    state: str
    raw: str


@dataclass(frozen=True)
class FirmwareEvents:
    """A committed firmware-event contract (limit or probe-guard events)."""

    source: str
    version: int
    prefix: str
    fields: tuple[str, ...]
    axes: frozenset[str]
    directions: frozenset[str]
    states: frozenset[str]
    path: Path
    sha256: str


ParsedLine: TypeAlias = (
    StatusReport
    | Ack
    | ErrorResponse
    | SettingLine
    | VersionInfo
    | ModalState
    | Message
    | LimitEvent
    | ProbeGuardEvent
)


def _contract_string(value: object, label: str, contract_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ProtocolError(f"{contract_name}: {label} must be a non-empty string")
    return value


def _contract_list(value: object, label: str, contract_name: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ProtocolError(f"{contract_name}: {label} must be a list")
    items = cast(list[object], value)
    result = tuple(_contract_string(item, label, contract_name) for item in items)
    if not result:
        raise ProtocolError(f"{contract_name}: {label} must not be empty")
    return result


def _load_event_contract(
    repo_root: Path,
    relative_path: Path,
    expected_contract: str,
    label: str,
) -> FirmwareEvents:
    path = repo_root / relative_path
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProtocolError(
            f"{label}-event contract is missing from {relative_path}; "
            "restore the committed contract"
        ) from exc
    try:
        raw = cast(object, yaml.safe_load(text))
    except yaml.YAMLError as exc:
        raise ProtocolError(f"{label}-event contract '{path}' is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ProtocolError(f"{label}-event contract must be a mapping")
    document = cast(dict[str, object], raw)
    contract = _contract_string(document.get("contract"), "contract", expected_contract)
    if contract != expected_contract:
        raise ProtocolError(
            f"'{path}' declares contract '{contract}', expected '{expected_contract}'"
        )
    version = document.get("version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise ProtocolError(f"{expected_contract}: version must be an integer")
    return FirmwareEvents(
        source=_contract_string(document.get("source"), "source", expected_contract),
        version=version,
        prefix=_contract_string(document.get("prefix"), "prefix", expected_contract),
        fields=_contract_list(document.get("fields"), "fields", expected_contract),
        axes=frozenset(_contract_list(document.get("axes"), "axes", expected_contract)),
        directions=frozenset(
            _contract_list(document.get("directions"), "directions", expected_contract)
        ),
        states=frozenset(_contract_list(document.get("states"), "states", expected_contract)),
        path=path,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def load_firmware_events(repo_root: Path) -> FirmwareEvents:
    """Load and validate the committed limit-event contract; fail closed when missing."""
    return _load_event_contract(repo_root, FIRMWARE_EVENTS_PATH, _FIRMWARE_CONTRACT, "limit")


def load_probe_events(repo_root: Path) -> FirmwareEvents:
    """Load and validate the committed probe-guard event contract; fail closed when missing."""
    return _load_event_contract(repo_root, PROBE_EVENTS_PATH, _PROBE_CONTRACT, "probe")


def _parse_event_values(
    text: str,
    contract: FirmwareEvents,
    label: str,
) -> tuple[str, int, str] | None:
    if text == contract.prefix:
        body = ""
    elif text.startswith(contract.prefix + " "):
        body = text[len(contract.prefix) + 1 :]
    else:
        return None
    values: dict[str, str] = {}
    for token in body.split():
        key, separator, value = token.partition("=")
        if not separator or not key or not value:
            raise ProtocolError(f"{label} event field is malformed: {token!r}")
        if key in values:
            raise ProtocolError(f"{label} event repeats field '{key}'")
        values[key] = value
    if set(values) != set(contract.fields):
        raise ProtocolError(
            f"{label} event fields {sorted(values)} do not match {sorted(contract.fields)}"
        )
    axis = values["axis"]
    raw_direction = values["dir"]
    state = values["state"]
    if axis not in contract.axes:
        raise ProtocolError(f"{label} event axis '{axis}' is not in {sorted(contract.axes)}")
    if raw_direction not in contract.directions:
        raise ProtocolError(
            f"{label} event direction '{raw_direction}' is not in {sorted(contract.directions)}"
        )
    if state not in contract.states:
        raise ProtocolError(f"{label} event state '{state}' is not in {sorted(contract.states)}")
    return axis, int(raw_direction), state


def parse_limit_event(text: str, contract: FirmwareEvents) -> LimitEvent | None:
    """Parse one ``LIMIT_EVENT ...`` note, or return None when the prefix does not match."""
    parsed = _parse_event_values(text, contract, "limit")
    if parsed is None:
        return None
    axis, direction, state = parsed
    return LimitEvent(axis=axis, direction=direction, state=state, raw=text)


def parse_probe_event(text: str, contract: FirmwareEvents) -> ProbeGuardEvent | None:
    """Parse one ``PROBE_EVENT ...`` note, or return None when the prefix does not match."""
    parsed = _parse_event_values(text, contract, "probe")
    if parsed is None:
        return None
    axis, direction, state = parsed
    return ProbeGuardEvent(axis=axis, direction=direction, state=state, raw=text)


@dataclass(frozen=True)
class GrblSettings:
    values: Mapping[int, float] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "values", MappingProxyType(dict(self.values)))

    @classmethod
    def empty(cls) -> GrblSettings:
        return cls()

    @classmethod
    def from_lines(cls, lines: Iterable[str]) -> GrblSettings:
        settings = cls.empty()
        for line in lines:
            parsed = parse_setting_line(line)
            if parsed is not None:
                settings = settings.with_setting(parsed.key, parsed.value)
        return settings

    def with_setting(self, key: int, value: float) -> GrblSettings:
        values = dict(self.values)
        values[key] = value
        return GrblSettings(values=values)

    def get_int(self, key: int) -> int | None:
        value = self.values.get(key)
        return None if value is None else int(value)

    def get_float(self, key: int) -> float | None:
        return self.values.get(key)

    @property
    def status_report_mask(self) -> int:
        return self.get_int(10) or 0

    @property
    def position_kind(self) -> str:
        return "MPos" if self.status_report_mask & 0b1 else "WPos"

    @property
    def reports_buffer(self) -> bool:
        return bool(self.status_report_mask & 0b10)

    @property
    def probe_inverted(self) -> bool:
        return bool(self.get_int(6) or 0)

    @property
    def soft_limits_enabled(self) -> bool:
        return bool(self.get_int(20) or 0)

    @property
    def homing_enabled(self) -> bool:
        return bool(self.get_int(22) or 0)


def _floats(value: str, label: str) -> tuple[float, ...]:
    try:
        numbers = tuple(float(part) for part in value.split(",") if part != "")
    except ValueError as exc:
        raise ProtocolError(f"{label} is not a numeric list: {value!r}") from exc
    if not all(math.isfinite(number) for number in numbers):
        raise ProtocolError(f"{label} contains a non-finite value: {value!r}")
    return numbers


def _ints(value: str, label: str, expected: int) -> tuple[int, ...]:
    try:
        parts = tuple(int(part) for part in value.split(",") if part != "")
    except ValueError as exc:
        raise ProtocolError(f"{label} is not an integer list: {value!r}") from exc
    if len(parts) != expected:
        raise ProtocolError(f"{label} must have {expected} values, got {value!r}")
    return parts


@dataclass
class _StatusParts:
    position_kind: str | None = None
    position: tuple[float, ...] | None = None
    wco: tuple[float, ...] | None = None
    buffer: BufferState | None = None
    pins: frozenset[str] = frozenset()
    overrides: Overrides | None = None
    feed: float | None = None
    spindle: float | None = None
    extras: dict[str, str] = field(default_factory=dict[str, str])


def _parse_status_field(parts: _StatusParts, token: str) -> None:
    key, separator, value = token.partition(":")
    if not separator:
        raise ProtocolError(f"status field has no value: {token!r}")
    if key in {"MPos", "WPos"}:
        parts.position_kind = key
        parts.position = _floats(value, key)
    elif key == "WCO":
        parts.wco = _floats(value, key)
    elif key == "Bf":
        blocks, rx_bytes = _ints(value, key, 2)
        parts.buffer = BufferState(blocks_available=blocks, rx_bytes_available=rx_bytes)
    elif key == "Pn":
        parts.pins = frozenset(value)
    elif key == "Ov":
        feed_value, rapid, spindle_value = _ints(value, key, 3)
        parts.overrides = Overrides(feed=feed_value, rapid=rapid, spindle=spindle_value)
    elif key == "FS":
        values = _floats(value, key)
        if len(values) != 2:
            raise ProtocolError(f"FS must have two values: {value!r}")
        parts.feed, parts.spindle = values
    elif key == "F":
        parts.feed = _floats(value, key)[0]
    else:
        parts.extras[key] = value


def _parse_state_text(state_text: str) -> tuple[str, int | None]:
    state, separator, substate_text = state_text.partition(":")
    if not state:
        raise ProtocolError(f"status report has no machine state: {state_text!r}")
    if not separator:
        return state, None
    try:
        return state, int(substate_text)
    except ValueError as exc:
        raise ProtocolError(f"status substate is not an integer: {state_text!r}") from exc


def parse_status(line: str) -> StatusReport:
    match = STATUS_LINE.fullmatch(line)
    if match is None:
        raise ProtocolError(f"not a status report: {line!r}")
    state_text, _, rest = match.group(1).partition("|")
    state, substate = _parse_state_text(state_text)
    parts = _StatusParts()
    for token in rest.split("|") if rest else ():
        _parse_status_field(parts, token)
    return StatusReport(
        raw=line,
        state=state,
        substate=substate,
        position_kind=parts.position_kind,
        position=parts.position,
        wco=parts.wco,
        buffer=parts.buffer,
        pins=parts.pins,
        overrides=parts.overrides,
        feed=parts.feed,
        spindle=parts.spindle,
        fields=MappingProxyType(parts.extras),
    )


def parse_setting_line(line: str) -> SettingLine | None:
    match = SETTING_LINE.fullmatch(line)
    if match is None:
        return None
    try:
        value = float(match.group(2))
    except ValueError as exc:
        raise ProtocolError(f"setting value is not numeric: {line!r}") from exc
    if not math.isfinite(value):
        raise ProtocolError(f"setting value is not finite: {line!r}")
    return SettingLine(key=int(match.group(1)), value=value, raw=line)


def is_comment_or_empty(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith(("(", ";"))


def is_reset_banner(line: str) -> bool:
    """True for the Grbl startup banner emitted after a reset."""
    return RESET_BANNER.match(line.strip()) is not None


@dataclass(frozen=True)
class PendingCommand:
    corr_id: str
    line: str


class CommandTracker:
    """FIFO of sent lines awaiting an ``ok`` or error response."""

    def __init__(self, max_pending: int = MAX_PENDING_COMMANDS) -> None:
        if max_pending < 1:
            raise ProtocolError("command tracker cap must be at least 1")
        self._max_pending = max_pending
        self._pending: deque[PendingCommand] = deque()

    @property
    def max_pending(self) -> int:
        return self._max_pending

    def push(self, corr_id: str, line: str) -> None:
        if len(self._pending) >= self._max_pending:
            raise ProtocolError(f"command tracker is full ({self._max_pending} pending)")
        self._pending.append(PendingCommand(corr_id=corr_id, line=line))

    def pop(self) -> PendingCommand | None:
        return self._pending.popleft() if self._pending else None

    def complete(self, corr_id: str) -> PendingCommand | None:
        if self._pending and self._pending[0].corr_id == corr_id:
            return self._pending.popleft()
        return None

    def discard(self, corr_id: str) -> PendingCommand | None:
        for item in list(self._pending):
            if item.corr_id == corr_id:
                self._pending.remove(item)
                return item
        return None

    def clear(self) -> None:
        self._pending.clear()

    def __len__(self) -> int:
        return len(self._pending)


class GrblProtocol:
    """Parse received lines and correlate terminal responses to sent lines."""

    def __init__(
        self,
        responses: GrblResponses | None = None,
        firmware_events: FirmwareEvents | None = None,
        probe_events: FirmwareEvents | None = None,
    ) -> None:
        self._responses = responses
        self._firmware_events = firmware_events
        self._probe_events = probe_events
        self._settings = GrblSettings.empty()
        self._tracker = CommandTracker()

    @property
    def settings(self) -> GrblSettings:
        return self._settings

    @property
    def tracker(self) -> CommandTracker:
        return self._tracker

    def push_sent(self, corr_id: str, line: str) -> None:
        self._tracker.push(corr_id, line)

    def reset(self) -> None:
        """Drop queued replies and cached modal/settings state after a gap."""
        self._tracker.clear()
        self._settings = GrblSettings.empty()

    def complete(self, corr_id: str) -> PendingCommand | None:
        return self._tracker.complete(corr_id)

    def abandon(self, corr_id: str) -> PendingCommand | None:
        return self._tracker.discard(corr_id)

    def classify(self, kind: str, number: int) -> ResponseDiagnostic | None:
        if self._responses is None:
            return None
        return self._responses.responses.get(f"{kind}:{number}")

    def _message(self, text: str) -> Message | LimitEvent | ProbeGuardEvent:
        if self._firmware_events is not None:
            limit = parse_limit_event(text, self._firmware_events)
            if limit is not None:
                return limit
        if self._probe_events is not None:
            probe = parse_probe_event(text, self._probe_events)
            if probe is not None:
                return probe
        return Message(text)

    def consume(self, line: str) -> ParsedLine | None:
        if line == "ok":
            pending = self._tracker.pop()
            return Ack(
                corr_id=None if pending is None else pending.corr_id,
                line=None if pending is None else pending.line,
            )
        error_match = ERROR_CODE.fullmatch(line)
        if error_match is None and line.startswith(("error:", "ALARM:")):
            raise ProtocolError(f"malformed error response: {line!r}")
        if error_match is not None:
            pending = self._tracker.pop()
            kind = error_match.group(1)
            number = int(error_match.group(2))
            return ErrorResponse(
                kind=kind,
                number=number,
                code=f"{kind}:{number}",
                diagnostic=self.classify(kind, number),
                corr_id=None if pending is None else pending.corr_id,
                line=None if pending is None else pending.line,
            )
        if line.startswith("<"):
            return parse_status(line)
        message_match = MESSAGE_LINE.fullmatch(line)
        if message_match is not None:
            return self._message(message_match.group(1))
        modal_match = MODAL_LINE.fullmatch(line)
        if modal_match is not None:
            return ModalState(words=tuple(modal_match.group(1).split()))
        version_match = VERSION_LINE.fullmatch(line)
        if version_match is not None:
            return VersionInfo(version=version_match.group(1), options=None)
        option_match = OPTION_LINE.fullmatch(line)
        if option_match is not None:
            return VersionInfo(version=None, options=option_match.group(1))
        setting = parse_setting_line(line)
        if setting is not None:
            self._settings = self._settings.with_setting(setting.key, setting.value)
            return setting
        return None


__all__ = [
    "FIRMWARE_EVENTS_PATH",
    "MAX_PENDING_COMMANDS",
    "PROBE_EVENTS_PATH",
    "Ack",
    "BufferState",
    "CommandTracker",
    "ErrorResponse",
    "FirmwareEvents",
    "GrblProtocol",
    "GrblSettings",
    "LimitEvent",
    "Message",
    "ModalState",
    "Overrides",
    "ParsedLine",
    "PendingCommand",
    "ProbeGuardEvent",
    "ProtocolError",
    "SettingLine",
    "StatusReport",
    "VersionInfo",
    "is_comment_or_empty",
    "is_reset_banner",
    "load_firmware_events",
    "load_probe_events",
    "parse_limit_event",
    "parse_probe_event",
    "parse_setting_line",
    "parse_status",
]
