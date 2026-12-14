from __future__ import annotations

from pathlib import Path

from tools.cnc_sender.events import read_events
from tools.cnc_sender.session import Session
from tools.cnc_sender.transcript import (
    TranscriptTransport,
    read_transcript,
    transcript_digest,
    write_transcript,
)

REPO_ROOT = Path(__file__).parents[2]
FIXTURES = Path(__file__).parent / "fixtures" / "transcripts"
FIXED_TS = "2026-12-14T00:00:00+00:00"


def _replay(tmp_path: Path, name: str) -> tuple[TranscriptTransport, list[str]]:
    transport = TranscriptTransport(read_transcript(FIXTURES / "baseline.jsonl"))
    journal = tmp_path / f"{name}.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("transcript")
    session.command("G4 P0", actor="test")
    session.release()
    events = [event.to_json() for event in read_events(journal)]
    return transport, events


def test_transcript_round_trip(tmp_path: Path) -> None:
    records = read_transcript(FIXTURES / "baseline.jsonl")
    target = tmp_path / "copy.jsonl"
    write_transcript(target, records)
    assert read_transcript(target) == records
    assert transcript_digest(read_transcript(target)) == transcript_digest(records)


def test_two_replays_are_identical(tmp_path: Path) -> None:
    first_transport, first_events = _replay(tmp_path, "first")
    second_transport, second_events = _replay(tmp_path, "second")
    assert first_transport.remaining == 0
    assert second_transport.remaining == 0
    assert first_transport.digest() == second_transport.digest()
    assert first_events == second_events


def _replay_reset(tmp_path: Path, name: str) -> tuple[TranscriptTransport, list[object]]:
    transport = TranscriptTransport(read_transcript(FIXTURES / "reset.jsonl"))
    journal = tmp_path / f"{name}.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("transcript")
    session.soft_reset("test")
    session.release()
    return transport, list(read_events(journal))


def test_reset_transcript_replays_twice_identically(tmp_path: Path) -> None:
    first_transport, first_events = _replay_reset(tmp_path, "reset_first")
    second_transport, second_events = _replay_reset(tmp_path, "reset_second")
    assert first_transport.remaining == 0
    assert second_transport.remaining == 0
    assert first_transport.digest() == second_transport.digest()
    assert [event.to_json() for event in first_events] == [
        event.to_json() for event in second_events
    ]
    alerts = [event for event in first_events if event.type == "alert"]
    assert [event.payload.get("text") for event in alerts] == ["Reset while running"]
    errors = [event for event in first_events if event.type == "line_error"]
    assert [event.payload.get("code") for event in errors] == ["ALARM:3"]
