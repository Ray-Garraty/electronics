from __future__ import annotations

import time
from pathlib import Path

import pytest

from harness.common.gcode_contract import load_grbl_responses
from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.preflight import evaluate as evaluate_preflight
from tools.cnc_sender.session import (
    ConnectionLostError,
    MachineResetError,
    Session,
    SessionError,
)
from tools.cnc_sender.state import project_events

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


def test_transport_io_error_is_reported_as_connection_lost(tmp_path: Path) -> None:
    class _IoErrorGrbl(FakeGrbl):
        def __init__(self) -> None:
            super().__init__()
            self.fail_io = False

        def write(self, data: bytes) -> None:
            if self.fail_io:
                raise OSError(5, "Input/output error")
            super().write(data)

    fake = _IoErrorGrbl()
    session = Session(
        tmp_path / "lost.jsonl",
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    try:
        fake.fail_io = True
        with pytest.raises(ConnectionLostError, match="Input/output error") as caught:
            session.poll_status()
        assert isinstance(caught.value, SessionError)
    finally:
        session.release()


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


def test_io_observers_report_lines_and_hide_automatic_status_polls(tmp_path: Path) -> None:
    session, _journal, _fake = _session(tmp_path)
    sent: list[str] = []
    received: list[str] = []
    session.on_tx = sent.append
    session.on_rx = received.append
    session.open("fake")
    session.command("G4 P0", actor="cli")
    session.poll_status(actor="cli")
    session.release()
    assert "G4 P0" in sent
    assert "ok" in received
    assert sent.count("?") == 1
    assert len([line for line in received if line.startswith("<")]) == 1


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


def test_open_does_not_auto_unlock_a_connection_time_alarm(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    fake.set_state("Alarm")
    projection = session.open("fake")
    session.release()
    assert projection.state == "Alarm"
    events = list(read_events(journal))
    sent = [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]
    assert sent == []


def test_command_alarm_is_not_auto_unlocked(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    session.open("fake")
    fake.alarm_next(4)
    session.command("G38.2 Z-1", actor="cli")
    projection = session.projection
    session.release()
    assert projection.state == "Alarm"
    events = list(read_events(journal))
    errors = [event for event in events if event.type == "line_error"]
    assert [event.payload.get("code") for event in errors] == ["ALARM:4"]
    unlocked = [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]
    assert unlocked == []


def test_reconnect_does_not_auto_unlock_a_generic_alarm(tmp_path: Path) -> None:
    fakes: list[FakeGrbl] = []

    def factory(port: str, baud: int) -> FakeGrbl:
        fake = FakeGrbl()
        if len(fakes) == 1:
            fake.set_state("Alarm")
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
    assert projection.state == "Alarm"
    events = list(read_events(journal))
    assert not any(
        event.type == "line_sent" and event.payload.get("line") == "$X" for event in events
    )


class _DelayedAckTransport:
    def __init__(self) -> None:
        self.written: list[bytes] = []
        self._ack_ready = False
        self.closed = False

    def write(self, data: bytes) -> None:
        self.written.append(data)
        if data == b"!":
            self._ack_ready = True

    def read(self, timeout: float | None = None) -> bytes:
        if self._ack_ready:
            self._ack_ready = False
            return b"ok\r\n"
        return b""

    def close(self) -> None:
        self.closed = True


def test_status_query_skips_the_command_tracker(tmp_path: Path) -> None:
    session, _journal, _fake = _session(tmp_path)
    session.open("fake")
    session.command("?", actor="cli")
    assert len(session._protocol.tracker) == 0
    session.command("G4 P0", actor="cli")
    assert len(session._protocol.tracker) == 0
    session.release()


def test_poll_hook_runs_while_a_command_waits(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    session.open("fake")
    transport = _DelayedAckTransport()
    session._transport = transport
    polls: list[int] = []

    def on_poll() -> None:
        polls.append(len(polls))
        if len(polls) == 2:
            session.realtime(b"!", actor="cli")

    session.command("G1 X0", actor="cli", on_poll=on_poll)
    session.release()
    assert len(polls) >= 2
    assert b"!" in transport.written
    events = list(read_events(journal))
    realtime = [event for event in events if event.type == "realtime_cmd"]
    assert [event.payload.get("byte") for event in realtime] == ["21"]


def test_unacked_m0_defers_its_ack_to_the_next_status(tmp_path: Path) -> None:
    session, _journal, _fake = _session(tmp_path)
    session.open("fake")
    session.send_unacked("M0", actor="job")
    assert len(session._protocol.tracker) == 1
    hold = session.command("?", actor="job")
    assert any(line.startswith("<Hold") for line in hold)
    assert len(session._protocol.tracker) == 1
    session.realtime(b"~", actor="job")
    resumed = session.command("?", actor="job")
    assert any(line.startswith("<Idle") for line in resumed)
    assert len(session._protocol.tracker) == 0
    session.command("G4 P0", actor="job")
    assert len(session._protocol.tracker) == 0
    session.release()


def test_polling_is_not_recorded_but_a_probe_trigger_is(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    session.open("fake")
    baseline = list(read_events(journal))
    baseline_queries = [
        event
        for event in baseline
        if event.type in {"line_sent", "ack"} and event.payload.get("line") == "?"
    ]
    assert len(baseline_queries) == 2

    assert session.poll_status(actor="gui").probe_triggered is False
    fake.set_pins("P")
    state = session.poll_status(actor="gui")
    assert state.probe_triggered is True
    session.poll_status(actor="gui")
    fake.set_pins("")
    session.poll_status(actor="gui")
    fake.set_pins("P")
    session.poll_status(actor="gui")
    session.release()

    events = list(read_events(journal))
    queries = [
        event
        for event in events
        if event.type in {"line_sent", "ack"} and event.payload.get("line") == "?"
    ]
    assert queries == baseline_queries
    triggers = [event for event in events if event.type == "probe_trigger"]
    assert len(triggers) == 2
    assert triggers[0].subsystem == "probe"
    assert triggers[0].payload.get("pins") == ["P"]


def test_send_unacked_is_durable_after_flush(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    session.open("fake")
    session.send_unacked("M0", actor="job")
    session.flush()
    events = list(read_events(journal))
    assert any(event.type == "line_sent" and event.payload.get("line") == "M0" for event in events)
    session.release()


def test_soft_reset_in_run_records_gap_before_the_baseline(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    session.open("fake")
    fake.set_state("Run")
    projection = session.soft_reset("job_stop", actor="cli")
    session.release()
    assert projection.state == "Alarm"
    events = list(read_events(journal))
    resets = [
        i
        for i, event in enumerate(events)
        if event.type == "realtime_cmd" and event.payload.get("byte") == "18"
    ]
    gaps = [i for i, event in enumerate(events) if event.type == "gap"]
    alarms = [
        i
        for i, event in enumerate(events)
        if event.type == "line_error" and event.payload.get("code") == "ALARM:3"
    ]
    unlocks = [
        i
        for i, event in enumerate(events)
        if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]
    baselines = [
        i
        for i, event in enumerate(events)
        if event.type == "line_sent" and event.payload.get("line") == "$I"
    ]
    reset, gap, alarm = (resets[0], gaps[0], alarms[0])
    baseline = next(i for i in baselines if i > gap)
    assert unlocks == []
    assert reset < gap < alarm
    assert gap < baseline


class _RecordingFake(FakeGrbl):
    def __init__(self) -> None:
        super().__init__()
        self.raw: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.raw.append(data)
        super().write(data)


class _SlowFake(FakeGrbl):
    def __init__(self) -> None:
        super().__init__()
        self.delay = 0.0
        self._release_at = 0.0

    def write(self, data: bytes) -> None:
        super().write(data)
        if self.delay:
            self._release_at = time.monotonic() + self.delay

    def read(self, timeout: float | None = None) -> bytes:
        if time.monotonic() < self._release_at:
            return b""
        return super().read(timeout)


class _AlarmSilentFake(FakeGrbl):
    def _status(self) -> None:
        if self._state == "Alarm":
            return
        super()._status()


def test_realtime_jog_cancel_is_forwarded(tmp_path: Path) -> None:
    fake = _RecordingFake()
    session = Session(
        tmp_path / "jog.jsonl",
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    session.realtime(b"\x85", actor="cli")
    session.release()
    events = list(read_events(tmp_path / "jog.jsonl"))
    realtime = [event for event in events if event.type == "realtime_cmd"]
    assert [event.payload.get("byte") for event in realtime] == ["85"]
    assert b"\x85" in fake.raw


def test_per_command_timeout_overrides_the_default(tmp_path: Path) -> None:
    fake = _SlowFake()
    session = Session(
        tmp_path / "slow.jsonl",
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=0.05,
    )
    session.open("fake")
    fake.delay = 0.2
    assert session.command("G4 P0", actor="cli", timeout=2.0) == ("ok",)
    session.release()


def test_default_timeout_still_applies(tmp_path: Path) -> None:
    fake = _SlowFake()
    session = Session(
        tmp_path / "deadline.jsonl",
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=0.05,
    )
    session.open("fake")
    fake.delay = 0.2
    with pytest.raises(SessionError, match="timeout"):
        session.command("G4 P0", actor="cli")
    session.release()


def test_poll_status_does_not_auto_unlock_a_generic_alarm(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    session.open("fake")
    fake.alarm_next(4)
    session.command("G38.2 Z-1", actor="cli")
    state = session.poll_status(actor="cli")
    session.release()
    assert state.state == "Alarm"
    events = list(read_events(journal))
    unlocked = [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]
    assert unlocked == []


def test_poll_status_reports_an_ignored_status_during_alarm(tmp_path: Path) -> None:
    fake = _AlarmSilentFake()
    session = Session(
        tmp_path / "alarm.jsonl",
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=0.05,
    )
    session.open("fake")
    fake.alarm_next(4)
    session.command("G38.2 Z-1", actor="cli")
    with pytest.raises(SessionError, match="Alarm"):
        session.poll_status(actor="cli")
    session.release()


class _ScriptedTransport:
    """A transport that returns scripted lines for each written command."""

    def __init__(self, responses: dict[str, list[str]]) -> None:
        self.written: list[str] = []
        self._responses = responses
        self._queue: list[str] = []
        self.closed = False

    def write(self, data: bytes) -> None:
        command = data.decode("utf-8").strip("\n")
        self.written.append(command)
        self._queue.extend(self._responses.get(command, ["ok"]))

    def read(self, timeout: float | None = None) -> bytes:
        if not self._queue:
            return b""
        return (self._queue.pop(0) + "\r\n").encode("utf-8")

    def script(self, command: str, lines: list[str]) -> None:
        self._responses[command] = lines

    def close(self) -> None:
        self.closed = True


_BASELINE_SCRIPT = {
    "$I": ["[VER:1.1f.20170801:]", "[OPT:V,15,128]", "ok"],
    "$$": ["$0=10", "ok"],
    "$#": ["[G54:0.000,0.000,0.000]", "ok"],
    "$G": ["[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]", "ok"],
    "?": ["<Idle|MPos:0.000,0.000,0.000|FS:0,0>"],
}
_LIMIT_LINE = "[MSG:LIMIT_EVENT axis=X dir=+1 state=cancelled]"


def _limit_session(
    tmp_path: Path, extra: dict[str, list[str]]
) -> tuple[Session, Path, _ScriptedTransport]:
    transport = _ScriptedTransport({**_BASELINE_SCRIPT, **extra})
    journal = tmp_path / "limit.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    return session, journal, transport


def test_limit_event_records_hit_stops_the_job_and_sends_one_dollar_x(
    tmp_path: Path,
) -> None:
    session, journal, transport = _limit_session(tmp_path, {"G1 X1": [_LIMIT_LINE, "ok"]})
    with pytest.raises(SessionError, match="limit event"):
        session.command("G1 X1", actor="job", subsystem="job")
    session.release()

    assert transport.written.count("$X") == 1
    events = list(read_events(journal))
    hits = [event for event in events if event.type == "limit_hit"]
    assert len(hits) == 1
    assert hits[0].payload.get("axis") == "X"
    assert hits[0].payload.get("direction") == 1
    assert hits[0].payload.get("state") == "cancelled"
    alerts = [event for event in events if event.type == "alert"]
    assert [event.payload.get("source") for event in alerts] == ["firmware"]
    assert alerts[0].payload.get("text") == _LIMIT_LINE[len("[MSG:") : -1]
    assert [event.payload.get("line") for event in events if event.type == "line_sent"].count(
        "G1 X1"
    ) == 1


def test_limit_event_on_a_status_query_does_not_raise_but_unlocks(tmp_path: Path) -> None:
    session, journal, transport = _limit_session(tmp_path, {})
    transport.script("?", [_LIMIT_LINE, "<Idle|MPos:0.000,0.000,0.000|FS:0,0>"])
    responses = session.command("?", actor="gui", subsystem="session")
    session.release()

    assert any(line.startswith("<Idle") for line in responses)
    assert transport.written.count("$X") == 1
    events = list(read_events(journal))
    assert len([event for event in events if event.type == "limit_hit"]) == 1


def _scripted_session(
    tmp_path: Path, extra: dict[str, list[str]], name: str = "scripted"
) -> tuple[Session, Path, _ScriptedTransport]:
    transport = _ScriptedTransport({**_BASELINE_SCRIPT, **extra})
    journal = tmp_path / f"{name}.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    return session, journal, transport


def test_reset_banner_during_command_records_one_gap_and_rebaselines(tmp_path: Path) -> None:
    session, journal, transport = _scripted_session(
        tmp_path,
        {"G1 X1": ["Grbl 1.1h ['$' for help]", "ok", "error:1"]},
    )
    with pytest.raises(MachineResetError, match="reset"):
        session.command("G1 X1", actor="cli")
    projection = session.projection
    session.release()

    assert projection.state == "Idle"
    assert set(projection.baseline) == BASELINE
    events = list(read_events(journal))
    gaps = [event for event in events if event.type == "gap"]
    assert len(gaps) == 1
    assert gaps[0].payload.get("reason") == "reset_banner"
    assert transport.written.count("G1 X1") == 1
    assert not [
        event for event in events if event.type == "ack" and event.payload.get("line") == "G1 X1"
    ]
    assert not [
        event
        for event in events
        if event.type == "line_error" and event.payload.get("line") == "G1 X1"
    ]
    stale = [
        event
        for event in events
        if event.type == "transport_error" and event.payload.get("kind") == "stale_reply"
    ]
    assert [event.payload.get("reply") for event in stale] == ["ok", "error:1"]

    responses = load_grbl_responses(REPO_ROOT)
    gap_index = next(index for index, event in enumerate(events) if event.type == "gap")
    at_gap = project_events(events[: gap_index + 1], responses=responses)
    assert at_gap.state == "Unknown"
    assert at_gap.gap_pending is True
    assert set(at_gap.baseline) == set()
    report = evaluate_preflight(at_gap)
    assert report.ok is False
    assert next(check.ok for check in report.checks if check.name == "connection") is False


class _LossyFake(FakeGrbl):
    def __init__(self) -> None:
        super().__init__()
        self.fail_io = False

    def write(self, data: bytes) -> None:
        if self.fail_io:
            raise OSError(5, "Input/output error")
        super().write(data)

    def read(self, timeout: float | None = None) -> bytes:
        if self.fail_io:
            raise OSError(5, "Input/output error")
        return super().read(timeout)


def test_connection_loss_records_one_gap_and_requires_reconnect(tmp_path: Path) -> None:
    fakes: list[_LossyFake] = []

    def factory(port: str, baud: int) -> _LossyFake:
        fake = _LossyFake()
        fakes.append(fake)
        return fake

    journal = tmp_path / "loss.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=factory,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    fakes[0].fail_io = True
    with pytest.raises(ConnectionLostError):
        session.command("G4 P0", actor="cli")
    with pytest.raises(ConnectionLostError):
        session.command("G4 P1", actor="cli")
    projection = session.projection
    assert projection.state == "Unknown"
    assert set(projection.baseline) == set()
    reconnected = session.reconnect("fake")
    session.release()

    assert reconnected.state == "Idle"
    assert set(reconnected.baseline) == BASELINE
    assert len(fakes) == 2
    events = list(read_events(journal))
    gaps = [event for event in events if event.type == "gap"]
    assert len(gaps) == 1
    assert gaps[0].payload.get("reason") == "connection_lost"
    assert any(event.type == "reconnect" for event in events)


def test_extra_replies_after_a_command_never_ack_the_next_command(tmp_path: Path) -> None:
    session, journal, _transport = _scripted_session(
        tmp_path,
        {"G4 P0": ["ok", "ok", "error:1"]},
    )
    assert session.command("G4 P0", actor="cli") == ("ok",)
    assert session.command("G4 P1", actor="cli") == ("ok",)
    session.release()

    events = list(read_events(journal))
    stale = [
        event
        for event in events
        if event.type == "transport_error" and event.payload.get("kind") == "stale_reply"
    ]
    assert [event.payload.get("reply") for event in stale] == ["ok", "error:1"]
    sent_p1 = [
        event
        for event in events
        if event.type == "line_sent" and event.payload.get("line") == "G4 P1"
    ]
    acks_p1 = [
        event for event in events if event.type == "ack" and event.payload.get("line") == "G4 P1"
    ]
    assert len(sent_p1) == 1
    assert len(acks_p1) == 1
    assert acks_p1[0].corr_id == sent_p1[0].corr_id
    assert not [
        event
        for event in events
        if event.type == "line_error" and event.payload.get("line") == "G4 P0"
    ]
