from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from tools.cnc_sender.diagnostics.digest import (
    DIGEST_CAP_BYTES,
    digest_from_file,
    digest_json,
)
from tools.cnc_sender.events import Event

START = datetime(2026, 12, 14, 0, 0, 0, tzinfo=UTC)


class _Writer:
    def __init__(self, path: Path) -> None:
        self._stream = path.open("w", encoding="utf-8")
        self._seq = 0
        self._second = 0

    def event(
        self,
        event_type: str,
        subsystem: str,
        payload: dict[str, object],
        *,
        corr_id: str | None = None,
        step_ms: int = 10,
    ) -> None:
        self._seq += 1
        self._second += step_ms
        moment = START + timedelta(milliseconds=self._second)
        event = Event(
            seq=self._seq,
            ts=moment.isoformat(timespec="milliseconds"),
            actor="synthetic",
            type=event_type,
            subsystem=subsystem,
            payload=payload,
            corr_id=corr_id,
        )
        self._stream.write(event.to_json() + "\n")

    def close(self) -> None:
        self._stream.close()


def _generate(path: Path) -> None:
    writer = _Writer(path)
    try:
        writer.event("session_start", "session", {"port": "synthetic"}, step_ms=0)
        for index in range(20_000):
            corr = f"c{index}"
            writer.event(
                "line_sent",
                "stream",
                {"line": "G1 X10", "bytes": 6},
                corr_id=corr,
            )
            writer.event("ack", "stream", {"line": "G1 X10", "response": ["ok"]}, corr_id=corr)
        for index in range(1_200):
            writer.event(
                "ack",
                "stream",
                {
                    "line": "?",
                    "response": [f"<Idle|MPos:{index}.000,0.000,0.000|FS:0,0>"],
                },
                step_ms=1_000,
            )
        for index in range(50):
            corr = f"e{index}"
            writer.event("line_sent", "stream", {"line": "M6", "bytes": 2}, corr_id=corr)
            writer.event(
                "line_error",
                "stream",
                {
                    "line": "M6",
                    "code": "error:20",
                    "cause": "unsupported command",
                    "checks": ["check the G-code dialect"],
                    "response": ["error:20"],
                },
                corr_id=corr,
            )
    finally:
        writer.close()


def _section(digest: dict[str, object], key: str) -> dict[str, object]:
    value = digest[key]
    assert isinstance(value, dict)
    return value


def test_generated_stream_stays_under_the_hard_cap(tmp_path: Path) -> None:
    journal = tmp_path / "generated.jsonl"
    _generate(journal)
    digest = digest_from_file(journal)
    assert len(digest_json(digest).encode("utf-8")) <= DIGEST_CAP_BYTES
    errors = _section(digest, "errors")
    assert errors["count"] == 50
    items = errors["items"]
    assert isinstance(items, list)
    assert len(items) == 50
    status = _section(digest, "status")
    assert status["samples"] == 1_200
    buckets = status["buckets"]
    assert isinstance(buckets, list)
    assert 0 < len(buckets) <= 600
    assert _section(digest, "patterns")["omitted"] == 0


def test_two_reductions_of_the_generated_stream_are_identical(tmp_path: Path) -> None:
    journal = tmp_path / "generated.jsonl"
    _generate(journal)
    first = digest_json(digest_from_file(journal))
    second = digest_json(digest_from_file(journal))
    assert first == second
