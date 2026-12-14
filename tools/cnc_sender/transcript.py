from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from tools.cnc_sender.transport import TransportError

_DIRECTIONS = frozenset({"tx", "rx"})


class TranscriptError(Exception):
    """A transcript is malformed or does not match the replayed session."""


@dataclass(frozen=True)
class TranscriptRecord:
    direction: str
    data: str

    def __post_init__(self) -> None:
        if self.direction not in _DIRECTIONS:
            raise TranscriptError(f"unknown transcript direction '{self.direction}'")
        if not self.data:
            raise TranscriptError("transcript data must be non-empty")

    def to_json(self) -> str:
        return json.dumps(
            {"direction": self.direction, "data": self.data},
            sort_keys=True,
            separators=(",", ":"),
        )

    @classmethod
    def from_json(cls, line: str, *, lineno: int | None = None) -> TranscriptRecord:
        where = f"line {lineno}: " if lineno is not None else ""
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TranscriptError(f"{where}invalid JSON: {exc.msg}") from exc
        if not isinstance(raw, dict):
            raise TranscriptError(f"{where}record must be a JSON object")
        record = cast(dict[str, object], raw)
        try:
            direction = record["direction"]
            data = record["data"]
        except KeyError as exc:
            raise TranscriptError(f"{where}missing field {exc}") from exc
        if not isinstance(direction, str) or not isinstance(data, str):
            raise TranscriptError(f"{where}direction and data must be strings")
        try:
            return cls(direction=direction, data=data)
        except TranscriptError as exc:
            raise TranscriptError(f"{where}{exc}") from exc


def read_transcript(path: Path) -> tuple[TranscriptRecord, ...]:
    records: list[TranscriptRecord] = []
    with path.open("r", encoding="utf-8") as stream:
        for lineno, line in enumerate(stream, start=1):
            text = line.strip()
            if not text:
                continue
            records.append(TranscriptRecord.from_json(text, lineno=lineno))
    return tuple(records)


def write_transcript(path: Path, records: Iterable[TranscriptRecord]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(record.to_json() + "\n")


def transcript_digest(records: Sequence[TranscriptRecord]) -> str:
    payload = "\n".join(record.to_json() for record in records).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class TranscriptTransport:
    """Replay a JSONL TX/RX stream and record the bytes that were actually used."""

    def __init__(self, records: Sequence[TranscriptRecord]) -> None:
        self._records = tuple(records)
        self._index = 0
        self._rx = bytearray()
        self._trace: list[TranscriptRecord] = []
        self._closed = False

    @property
    def trace(self) -> tuple[TranscriptRecord, ...]:
        return tuple(self._trace)

    @property
    def remaining(self) -> int:
        return len(self._records) - self._index

    def digest(self) -> str:
        return transcript_digest(self._trace)

    def _buffer_pending_rx(self) -> None:
        while self._index < len(self._records):
            record = self._records[self._index]
            if record.direction != "rx":
                break
            self._rx.extend(record.data.encode("utf-8"))
            self._trace.append(record)
            self._index += 1

    def write(self, data: bytes) -> None:
        if self._closed:
            raise TransportError("transcript transport is closed")
        self._buffer_pending_rx()
        text = data.decode("utf-8", errors="replace").strip("\r\n")
        self._trace.append(TranscriptRecord("tx", text))
        if self._index >= len(self._records):
            raise TranscriptError(f"transcript ended before tx '{text}'")
        record = self._records[self._index]
        if record.direction != "tx" or record.data != text:
            raise TranscriptError(f"expected tx '{record.data}', got '{text}'")
        self._index += 1

    def read(self, timeout: float | None = None) -> bytes:
        if self._closed:
            raise TransportError("transcript transport is closed")
        if not self._rx:
            self._buffer_pending_rx()
        data = bytes(self._rx)
        self._rx.clear()
        return data

    def close(self) -> None:
        self._closed = True


__all__ = [
    "TranscriptError",
    "TranscriptRecord",
    "TranscriptTransport",
    "read_transcript",
    "transcript_digest",
    "write_transcript",
]
