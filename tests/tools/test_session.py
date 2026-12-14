from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.session import Session, SessionError

REPO_ROOT = Path(__file__).parents[2]
CORE = REPO_ROOT / "tools" / "cnc_sender"
FIXED_TS = "2026-12-14T00:00:00+00:00"
BASELINE = {"$I", "$$", "$#", "$G", "?"}


def _session(tmp_path: Path, name: str = "events") -> tuple[Session, Path, FakeGrbl]:
    fake = FakeGrbl()
    journal = tmp_path / f"{name}.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    return session, journal, fake


def test_open_baselines_and_projects_idle(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    projection = session.open("fake")
    session.release()
    assert projection.state == "Idle"
    assert set(projection.baseline) == BASELINE
    assert projection.baseline["$I"][0].startswith("[VER:1.1h")
    events = list(read_events(journal))
    assert events[0].type == "session_start"
    assert any(event.type == "line_sent" and event.payload.get("line") == "$I" for event in events)


def test_command_carries_actor_and_corr_id(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    session.open("fake")
    session.command("G4 P0", actor="cli")
    session.release()
    events = list(read_events(journal))
    sent = [
        event
        for event in events
        if event.type == "line_sent" and event.payload.get("line") == "G4 P0"
    ]
    assert len(sent) == 1
    assert sent[0].actor == "cli"
    assert sent[0].corr_id is not None
    acks = [
        event for event in events if event.type == "ack" and event.payload.get("line") == "G4 P0"
    ]
    assert len(acks) == 1
    assert acks[0].corr_id == sent[0].corr_id


def test_line_error_uses_the_response_taxonomy(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    session.open("fake")
    session.command("M6", actor="cli")
    session.release()
    events = list(read_events(journal))
    errors = [event for event in events if event.type == "line_error"]
    assert len(errors) == 1
    assert errors[0].payload.get("code") == "error:20"
    assert errors[0].payload.get("cause")
    assert errors[0].corr_id is not None


def test_session_lock_rejects_second_opener(tmp_path: Path) -> None:
    journal = tmp_path / "events.jsonl"
    first = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: FakeGrbl(),
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    second = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: FakeGrbl(),
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    first.open("fake")
    with pytest.raises(SessionError, match="lock"):
        second.open("fake")
    first.release()
    second.open("fake")
    second.release()


def test_realtime_is_emitted_and_forwarded(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    session.open("fake")
    session.realtime(b"!", actor="cli")
    session.release()
    events = list(read_events(journal))
    realtime = [event for event in events if event.type == "realtime_cmd"]
    assert len(realtime) == 1
    assert realtime[0].actor == "cli"
    assert realtime[0].payload.get("byte") == "21"
    assert "!" in fake.written


def test_reconnect_emits_gap_and_rebaselines(tmp_path: Path) -> None:
    fakes: list[FakeGrbl] = []

    def factory(port: str, baud: int) -> FakeGrbl:
        fake = FakeGrbl()
        fakes.append(fake)
        return fake

    journal = tmp_path / "events.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=factory,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    projection = session.reconnect("fake")
    session.release()
    assert len(fakes) == 2
    assert projection.state == "Idle"
    events = list(read_events(journal))
    types = [event.type for event in events]
    assert "gap" in types
    assert "reconnect" in types
    assert types.index("gap") < types.index("reconnect")
    after_gap = events[types.index("gap") :]
    assert any(
        event.type == "line_sent" and event.payload.get("line") == "$I" for event in after_gap
    )


def test_two_sessions_produce_identical_events(tmp_path: Path) -> None:
    def run(name: str) -> list[str]:
        session, journal, _fake = _session(tmp_path, name)
        session.open("fake")
        session.command("G4 P0", actor="cli")
        session.release()
        return [event.to_json() for event in read_events(journal)]

    assert run("first") == run("second")


def _calls_open_serial(text: str) -> bool:
    return any(
        "open_serial(" in line and "def open_serial(" not in line for line in text.splitlines()
    )


def test_no_adapter_opens_the_serial_port() -> None:
    callers = sorted(
        path.name
        for path in CORE.glob("*.py")
        if _calls_open_serial(path.read_text(encoding="utf-8"))
    )
    assert callers == ["session.py"]
    importers = sorted(
        path.name
        for path in CORE.glob("*.py")
        if "import serial" in path.read_text(encoding="utf-8")
    )
    assert importers == ["serial_io.py", "transport.py"]
    for adapter in ("cli.py", "__main__.py"):
        path = CORE / adapter
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert "open_serial" not in text
            assert "SerialTransport" not in text
