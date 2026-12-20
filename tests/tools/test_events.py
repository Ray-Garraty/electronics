from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.events import (
    EVENT_TYPES,
    JOB_EVENT_TYPES,
    MOTION_EVENT_TYPES,
    PROBE_EVENT_TYPES,
    RESERVED_EVENT_TYPES,
    SCHEMA_VERSION,
    Event,
    EventError,
    EventLog,
    read_events,
)

FIXTURES = Path(__file__).parent / "fixtures" / "events"
FIXED_TS = "2026-12-14T00:00:00+00:00"
D11_TYPES = {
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


def _clock() -> str:
    return FIXED_TS


def _event(event_type: str, *, seq: int = 1) -> Event:
    return Event(
        seq=seq,
        ts=FIXED_TS,
        actor="sender",
        type=event_type,
        subsystem="test",
        payload={"test": True},
    )


def test_event_round_trip() -> None:
    event = _event("session_start")
    assert Event.from_json(event.to_json()) == event


def test_reader_returns_events_in_seq_order() -> None:
    events = list(read_events(FIXTURES / "session.jsonl"))
    assert [event.seq for event in events] == [1, 2]
    assert [event.type for event in events] == ["session_start", "buffer_accounting"]
    assert all(event.schema_version == SCHEMA_VERSION for event in events)


def test_writer_appends_and_flushes(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path, clock=_clock, max_queue=8)
    first = log.append("session_start", subsystem="session", payload={"firmware": "Grbl 1.1h"})
    second = log.append("ack", subsystem="stream", corr_id="c1", payload={})
    assert log.pending == 2
    log.close()
    assert list(read_events(path)) == [first, second]


def test_writer_continues_seq_when_reopened(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    with EventLog(path, clock=_clock) as log:
        log.append("session_start", subsystem="session")
    with EventLog(path, clock=_clock) as log:
        event = log.append("ack", subsystem="stream", corr_id="c1")
        assert event.seq == 2


def test_queue_pressure_emits_overflow_and_keeps_errors(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path, clock=_clock, max_queue=2)
    log.append("line_error", subsystem="stream", corr_id="c1", payload={"code": "error:20"})
    log.append("ack", subsystem="stream", corr_id="c2")
    log.append("line_error", subsystem="stream", corr_id="c3", payload={"code": "error:22"})
    log.close()
    events = list(read_events(path))
    assert "overflow" in [event.type for event in events]
    assert [event.corr_id for event in events if event.type == "line_error"] == ["c1", "c3"]
    assert [event.seq for event in events] == sorted(event.seq for event in events)


def test_unknown_event_type_is_rejected() -> None:
    with pytest.raises(EventError, match="unknown event type"):
        _event("mystery")


def test_malformed_line_fails_closed() -> None:
    with pytest.raises(EventError, match="line 1"):
        list(read_events(FIXTURES / "malformed.jsonl"))


def test_missing_field_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "broken.jsonl"
    path.write_text('{"seq": 1}\n', encoding="utf-8")
    with pytest.raises(EventError, match="line 1"):
        list(read_events(path))


def test_reserved_types_cover_d11() -> None:
    assert D11_TYPES <= RESERVED_EVENT_TYPES
    assert D11_TYPES <= EVENT_TYPES
    assert "overflow" in EVENT_TYPES


def test_job_types_are_additive_and_disjoint() -> None:
    assert JOB_EVENT_TYPES <= EVENT_TYPES
    assert not JOB_EVENT_TYPES & RESERVED_EVENT_TYPES
    assert "alert" in JOB_EVENT_TYPES


def test_probe_types_are_additive_and_disjoint() -> None:
    assert PROBE_EVENT_TYPES <= EVENT_TYPES
    assert not PROBE_EVENT_TYPES & RESERVED_EVENT_TYPES
    assert not PROBE_EVENT_TYPES & JOB_EVENT_TYPES
    assert {
        "probe_start",
        "probe_point",
        "probe_end",
        "probe_fail",
        "probe_trigger",
        "probe_guard",
        "probe_lock",
        "probe_telemetry",
    } <= PROBE_EVENT_TYPES


def test_motion_types_are_additive_and_disjoint() -> None:
    assert MOTION_EVENT_TYPES <= EVENT_TYPES
    assert not MOTION_EVENT_TYPES & RESERVED_EVENT_TYPES
    assert not MOTION_EVENT_TYPES & JOB_EVENT_TYPES
    assert not MOTION_EVENT_TYPES & PROBE_EVENT_TYPES
    assert {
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
    } <= MOTION_EVENT_TYPES


def test_probe_telemetry_round_trips_with_schema_one(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    log = EventLog(path, clock=_clock)
    event = log.append(
        "probe_telemetry",
        subsystem="probe",
        actor="probe",
        payload={
            "monotonic_s": 12.5,
            "operation": "heightmap",
            "step": 2,
            "point_index": 1,
            "state": "Run",
            "position": [1.0, 2.0, 3.0],
            "position_kind": "MPos",
            "wco": [0.0, 0.0, 0.0],
            "pins": [],
            "feed": 20.0,
        },
    )
    log.close()
    loaded = list(read_events(path))
    assert loaded == [event]
    assert loaded[0].schema_version == 1
    assert loaded[0].type == "probe_telemetry"
    assert loaded[0].payload["monotonic_s"] == 12.5


def test_every_reserved_type_round_trips() -> None:
    for event_type in sorted(
        RESERVED_EVENT_TYPES
        | JOB_EVENT_TYPES
        | PROBE_EVENT_TYPES
        | MOTION_EVENT_TYPES
        | {"overflow"}
    ):
        event = _event(event_type)
        assert Event.from_json(event.to_json()) == event


def test_non_monotonic_replay_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "replay.jsonl"
    path.write_text(
        _event("session_start", seq=2).to_json() + "\n" + _event("ack", seq=1).to_json() + "\n",
        encoding="utf-8",
    )
    with pytest.raises(EventError, match="strictly increasing"):
        list(read_events(path))


def test_duplicate_seq_fails_closed_on_reopen(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.jsonl"
    path.write_text(
        _event("session_start", seq=2).to_json() + "\n" + _event("ack", seq=2).to_json() + "\n",
        encoding="utf-8",
    )
    with pytest.raises(EventError, match="strictly increasing"):
        list(read_events(path))
    with pytest.raises(EventError, match="strictly increasing"):
        EventLog(path, clock=_clock)


def test_corrupt_json_control_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "corrupt.jsonl"
    path.write_text('{"seq": 1, "type": \n', encoding="utf-8")
    with pytest.raises(EventError, match=r"line 1.*invalid JSON"):
        list(read_events(path))
