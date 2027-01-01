from __future__ import annotations

import time
from pathlib import Path

import pytest

from harness.common.gcode_contract import load_grbl_responses
from tools.cnc_sender.events import EVENT_TYPES, EventError, EventLog, read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.preflight import evaluate as evaluate_preflight
from tools.cnc_sender.protocol import MAX_PENDING_COMMANDS
from tools.cnc_sender.session import (
    PROBE_TELEMETRY_HZ,
    ConnectionLostError,
    MachineResetError,
    ProbeGuardError,
    ProbeLockError,
    Session,
    SessionError,
    load_probe_lock_contract,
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
    assert projection.baseline["$I"][0].startswith("[VER:1.1f")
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


def test_reset_banner_during_command_records_one_gap_and_interrupts_without_baseline(
    tmp_path: Path,
) -> None:
    session, journal, transport = _scripted_session(
        tmp_path,
        {"G1 X1": ["Grbl 1.1h ['$' for help]", "ok", "error:1"]},
    )
    with pytest.raises(MachineResetError, match="reset"):
        session.command("G1 X1", actor="cli")
    projection = session.projection
    with pytest.raises(MachineResetError, match="reset"):
        session.command("G4 P0", actor="cli")
    assert "G4 P0" not in transport.written
    session.release()

    assert projection.state == "Unknown"
    assert session.machine.gap_pending is True
    assert set(projection.baseline) == set()
    events = list(read_events(journal))
    gaps = [event for event in events if event.type == "gap"]
    assert len(gaps) == 1
    assert gaps[0].payload.get("reason") == "reset_banner"
    assert transport.written.count("G1 X1") == 1
    assert transport.written.count("$I") == 1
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


def test_reset_banner_pending_clears_after_reconnect(tmp_path: Path) -> None:
    session, _journal, transport = _scripted_session(
        tmp_path,
        {"G1 X1": ["Grbl 1.1h ['$' for help]", "ok"]},
        name="reset_reconnect",
    )
    with pytest.raises(MachineResetError):
        session.command("G1 X1", actor="cli")
    with pytest.raises(MachineResetError):
        session.command("G4 P0", actor="cli")
    assert "G4 P0" not in transport.written
    projection = session.reconnect("fake")
    assert projection.state == "Idle"
    assert set(projection.baseline) == BASELINE
    assert session.command("G4 P0", actor="cli") == ("ok",)
    session.release()


def test_reset_banner_during_a_status_poll_raises_without_waiting(tmp_path: Path) -> None:
    session, journal, transport = _scripted_session(tmp_path, {}, name="status_reset")
    transport.script("?", ["Grbl 1.1f ['$' for help]"])
    with pytest.raises(MachineResetError, match="reset"):
        session.poll_status(actor="gui")
    session.release()
    events = list(read_events(journal))
    gaps = [event for event in events if event.type == "gap"]
    assert [event.payload.get("reason") for event in gaps] == ["reset_banner"]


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


def test_probe_lock_contract_matches_committed_ssot() -> None:
    contract = load_probe_lock_contract(REPO_ROOT)
    assert contract.acquire == "$P=1"
    assert contract.release == "$P=0"
    assert contract.accepted_state == "Idle"
    assert contract.error == "error:9"
    assert contract.malformed_error == "error:3"
    assert contract.locked_refuses == ("X", "Y")
    assert contract.allowed_axes == ("Z",)
    assert contract.reset_clears_lock is True


@pytest.mark.parametrize("guard_state", ["blocked", "stopped"])
def test_probe_guard_records_one_event_one_alert_and_no_dollar_x(
    tmp_path: Path, guard_state: str
) -> None:
    line = f"[MSG:PROBE_EVENT axis=Z dir=-1 state={guard_state}]"
    raw = f"PROBE_EVENT axis=Z dir=-1 state={guard_state}"
    session, journal, transport = _scripted_session(
        tmp_path,
        {"G1 Z-1": [line, "ok"]},
        name=f"guard_{guard_state}",
    )
    with pytest.raises(ProbeGuardError, match="probe guard"):
        session.command("G1 Z-1", actor="probe", subsystem="probe")

    pending = session.pending_probe_guard
    assert pending is not None
    assert pending.state == guard_state
    written_before = list(transport.written)
    with pytest.raises(ProbeGuardError, match="probe guard"):
        session.command("G1 Z1", actor="probe", subsystem="probe")
    assert transport.written == written_before
    session.clear_probe_failure()
    session.release()

    events = list(read_events(journal))
    guards = [event for event in events if event.type == "probe_guard"]
    alerts = [event for event in events if event.type == "alert"]
    assert len(guards) == 1
    assert guards[0].subsystem == "probe"
    assert guards[0].payload.get("axis") == "Z"
    assert guards[0].payload.get("direction") == -1
    assert guards[0].payload.get("state") == guard_state
    assert guards[0].payload.get("raw") == raw
    assert guards[0].payload.get("position") == [0.0, 0.0, 0.0]
    assert guards[0].payload.get("pins") == []
    assert guards[0].payload.get("source") == "firmware"
    assert len(alerts) == 1
    assert alerts[0].payload.get("source") == "firmware"
    assert alerts[0].payload.get("text") == raw
    assert "$X" not in transport.written
    assert not [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]


def test_probe_lock_acquire_release_are_journaled_and_gate_xy(tmp_path: Path) -> None:
    session, journal, transport = _scripted_session(
        tmp_path,
        {"$P=1": ["ok"], "$P=0": ["ok"], "G1 Z1": ["ok"]},
        name="lock_ok",
    )
    session.set_probe_lock(True, actor="probe")
    assert session.probe_lock_active is True
    assert session.command("G1 Z1", actor="probe", subsystem="probe") == ("ok",)
    session.set_probe_lock(False, actor="probe")
    assert session.probe_lock_active is False
    session.release()

    assert transport.written.count("$P=1") == 1
    assert transport.written.count("$P=0") == 1
    assert "$X" not in transport.written
    events = list(read_events(journal))
    locks = [event for event in events if event.type == "probe_lock"]
    assert [(e.payload.get("action"), e.payload.get("outcome")) for e in locks] == [
        ("acquire", "ok"),
        ("release", "ok"),
    ]
    assert [event.payload.get("locked") for event in locks] == [True, False]
    assert [event.payload.get("command") for event in locks] == ["$P=1", "$P=0"]


def test_probe_lock_refuses_xy_before_write_and_aborts_next_wait(tmp_path: Path) -> None:
    session, journal, transport = _scripted_session(
        tmp_path,
        {"$P=1": ["ok"], "G1 Z1": ["ok"]},
        name="lock_local",
    )
    session.set_probe_lock(True, actor="probe")
    with pytest.raises(ProbeLockError, match="refusing X/Y"):
        session.command("G0 X1", actor="probe", subsystem="probe")
    assert "G0 X1" not in transport.written
    with pytest.raises(ProbeLockError):
        session.command("G1 Z1", actor="probe", subsystem="probe")
    assert transport.written.count("G1 Z1") == 0
    assert session.pending_probe_lock_failure is not None
    session.release()

    events = list(read_events(journal))
    refused = [
        event
        for event in events
        if event.type == "probe_lock" and event.payload.get("outcome") == "refused"
    ]
    assert len(refused) == 1
    assert refused[0].payload.get("line") == "G0 X1"
    assert refused[0].payload.get("locked") is True
    assert "$X" not in transport.written
    assert not [
        event
        for event in events
        if event.type == "line_sent" and event.payload.get("line") == "G0 X1"
    ]


def test_probe_lock_firmware_refusal_is_terminal_and_journaled(tmp_path: Path) -> None:
    session, journal, transport = _scripted_session(
        tmp_path,
        {"$P=1": ["ok"], "G1 Z-1": ["error:9"]},
        name="lock_refusal",
    )
    session.set_probe_lock(True, actor="probe")
    with pytest.raises(ProbeLockError, match="probe lock refusal"):
        session.command("G1 Z-1", actor="probe", subsystem="probe")
    assert session.probe_lock_active is True
    with pytest.raises(ProbeLockError):
        session.command("G1 Z1", actor="probe", subsystem="probe")
    assert "G1 Z1" not in transport.written
    session.release()

    events = list(read_events(journal))
    locks = [
        event
        for event in events
        if event.type == "probe_lock" and event.payload.get("outcome") == "refused"
    ]
    assert len(locks) == 1
    assert locks[0].payload.get("code") == "error:9"
    assert locks[0].payload.get("line") == "G1 Z-1"
    alerts = [event for event in events if event.type == "alert"]
    assert len(alerts) == 1
    assert alerts[0].payload == {"text": "error:9", "source": "firmware"}
    errors = [event for event in events if event.type == "line_error"]
    assert [event.payload.get("code") for event in errors] == ["error:9"]
    assert "$X" not in transport.written


@pytest.mark.parametrize(
    ("command", "reply", "action", "outcome", "code"),
    [
        ("$P=1", ["error:9"], "acquire", "error", "error:9"),
        ("$P=1", ["error:3"], "acquire", "malformed", "error:3"),
        ("$P=1", ["unexpected", "ok"], "acquire", "malformed", None),
        ("$P=0", ["error:9"], "release", "error", "error:9"),
    ],
)
def test_probe_lock_command_errors_reject_invalid_replies(
    tmp_path: Path,
    command: str,
    reply: list[str],
    action: str,
    outcome: str,
    code: str | None,
) -> None:
    extra = {"$P=1": ["ok"], "$P=0": ["ok"]}
    extra[command] = reply
    session, journal, transport = _scripted_session(
        tmp_path,
        extra,
        name=f"lock_error_{action}_{outcome}_{code or 'reply'}",
    )
    if command == "$P=0":
        session.set_probe_lock(True, actor="probe")
    with pytest.raises(ProbeLockError):
        session.set_probe_lock(command == "$P=1", actor="probe")
    assert session.pending_probe_lock_failure is not None
    session.release()

    events = list(read_events(journal))
    locks = [event for event in events if event.type == "probe_lock"]
    assert locks[-1].payload.get("action") == action
    assert locks[-1].payload.get("outcome") == outcome
    if code is not None:
        assert locks[-1].payload.get("code") == code
    assert "$X" not in transport.written


@pytest.mark.parametrize("locked", [True, False])
def test_probe_lock_requires_idle_before_write(tmp_path: Path, locked: bool) -> None:
    transport = _ScriptedTransport(
        {
            **_BASELINE_SCRIPT,
            "?": ["<Run|MPos:0.000,0.000,0.000|FS:0,0>"],
        }
    )
    journal = tmp_path / f"lock_state_{locked}.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    with pytest.raises(ProbeLockError, match="requires Idle"):
        session.set_probe_lock(locked, actor="probe")
    assert transport.written.count("$P=1") == 0
    assert transport.written.count("$P=0") == 0
    session.release()

    events = list(read_events(journal))
    locks = [event for event in events if event.type == "probe_lock"]
    assert len(locks) == 1
    assert locks[0].payload.get("outcome") == "refused"
    reason = locks[0].payload.get("reason")
    assert isinstance(reason, str) and reason.startswith("probe lock")


def test_reset_clears_probe_lock_and_pending_guard(tmp_path: Path) -> None:
    session, journal, _transport = _scripted_session(
        tmp_path,
        {
            "$P=1": ["ok"],
            "G1 Z1": ["Grbl 1.1h ['$' for help]", "ok"],
        },
        name="lock_reset",
    )
    session.set_probe_lock(True, actor="probe")
    with pytest.raises(MachineResetError):
        session.command("G1 Z1", actor="probe", subsystem="probe")
    assert session.probe_lock_active is False
    session.release()

    events = list(read_events(journal))
    gaps = [event for event in events if event.type == "gap"]
    assert len(gaps) == 1
    assert gaps[0].payload.get("reason") == "reset_banner"


def test_probe_telemetry_persists_order_and_monotonic_timestamps(tmp_path: Path) -> None:
    assert PROBE_TELEMETRY_HZ == 20
    status = "<Idle|MPos:1.000,2.000,3.000|WCO:0.250,0.000,0.000|Pn:P|FS:20,0>"
    transport = _ScriptedTransport({**_BASELINE_SCRIPT, "?": [status]})
    journal = tmp_path / "telemetry.jsonl"
    ticks = iter([10.0, 10.05, 10.10])
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
        monotonic=lambda: next(ticks),
    )
    session.open("fake")
    for step in range(3):
        session.poll_probe_telemetry(
            operation="heightmap",
            step=step,
            point_index=step,
            actor="probe",
        )
    session.release()

    events = list(read_events(journal))
    telemetry = [event for event in events if event.type == "probe_telemetry"]
    assert len(telemetry) == 3
    assert [event.seq for event in telemetry] == sorted(event.seq for event in telemetry)
    timestamps = [event.payload.get("monotonic_s") for event in telemetry]
    assert timestamps == [10.0, 10.05, 10.10]
    assert timestamps[0] <= timestamps[1] <= timestamps[2]
    assert [event.payload.get("step") for event in telemetry] == [0, 1, 2]
    assert [event.payload.get("point_index") for event in telemetry] == [0, 1, 2]
    first = telemetry[0].payload
    assert first.get("operation") == "heightmap"
    assert first.get("state") == "Idle"
    assert first.get("position") == [1.0, 2.0, 3.0]
    assert first.get("position_kind") == "MPos"
    assert first.get("wco") == [0.25, 0.0, 0.0]
    assert first.get("pins") == ["P"]
    assert first.get("feed") == 20.0
    assert all(event.subsystem == "probe" for event in telemetry)
    query_events = [
        event
        for event in events
        if event.type in {"line_sent", "ack"} and event.payload.get("line") == "?"
    ]
    assert len(query_events) == 2

    for event in telemetry:
        position = next(index for index, item in enumerate(events) if item is event)
        prior = events[:position]
        sent = max(
            index
            for index, item in enumerate(prior)
            if item.type == "line_sent" and item.payload.get("line") == "?"
        )
        ack = max(
            index
            for index, item in enumerate(prior)
            if item.type == "ack" and item.payload.get("line") == "?"
        )
        assert sent < ack < position
        response = prior[ack].payload.get("response")
        assert isinstance(response, list)
        assert str(response[0]).startswith("<Idle")


def test_probe_telemetry_rejects_backwards_monotonic_timestamp(tmp_path: Path) -> None:
    status = "<Idle|MPos:0.000,0.000,0.000|FS:0,0>"
    transport = _ScriptedTransport({**_BASELINE_SCRIPT, "?": [status]})
    ticks = iter([5.0, 4.999])
    session = Session(
        tmp_path / "telemetry_back.jsonl",
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
        monotonic=lambda: next(ticks),
    )
    session.open("fake")
    session.poll_probe_telemetry(operation="probe_z", step=0, actor="probe")
    with pytest.raises(SessionError, match="monotonic"):
        session.poll_probe_telemetry(operation="probe_z", step=1, actor="probe")
    session.release()


class _ChunkedTransport:
    """Transport that returns scripted raw byte chunks per written command."""

    def __init__(self, chunks: dict[str, list[bytes]], default: list[bytes] | None = None) -> None:
        self.written: list[str] = []
        self._chunks = chunks
        self._default = default or [b"ok\r\n"]
        self._queue: list[bytes] = []
        self.closed = False

    def write(self, data: bytes) -> None:
        command = data.decode("utf-8").strip("\n")
        self.written.append(command)
        self._queue.extend(self._chunks.get(command, self._default))

    def read(self, timeout: float | None = None) -> bytes:
        if not self._queue:
            return b""
        return self._queue.pop(0)

    def close(self) -> None:
        self.closed = True


def _baseline_chunks(extra: dict[str, list[bytes]] | None = None) -> dict[str, list[bytes]]:
    chunks = {
        command: [("\r\n".join(lines) + "\r\n").encode("utf-8")]
        for command, lines in _BASELINE_SCRIPT.items()
    }
    if extra:
        chunks.update(extra)
    return chunks


def _chunked_session(
    tmp_path: Path,
    chunks: dict[str, list[bytes]],
    name: str = "chunked",
) -> tuple[Session, Path, _ChunkedTransport]:
    transport = _ChunkedTransport(_baseline_chunks(chunks))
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


@pytest.mark.parametrize(
    ("chunk", "name"),
    [
        (b"<Idle|MPos:nan,0,0|FS:0,0>\r\n", "pos_nan"),
        (b"<Idle|MPos:0,0,0|WCO:inf,0,0>\r\n", "wco_inf"),
        (b"<Idle|MPos:0,0,0|FS:nan,0>\r\n", "feed_nan"),
        (b"$100=nan\r\n", "setting_nan"),
        (b"error:\r\n", "error_malformed"),
        (b"ALARM:x\r\n", "alarm_malformed"),
    ],
)
def test_malformed_response_fails_closed_with_one_event_and_no_tracker(
    tmp_path: Path, chunk: bytes, name: str
) -> None:
    session, journal, _transport = _chunked_session(
        tmp_path, {"G4 P0": [chunk]}, name=f"malformed_{name}"
    )
    before = len(list(read_events(journal)))
    with pytest.raises(SessionError, match="malformed protocol"):
        session.command("G4 P0", actor="cli")
    assert len(session._protocol.tracker) == 0
    session.flush()
    new_events = list(read_events(journal))[before:]
    session.release()
    assert [event.type for event in new_events] == ["line_sent", "transport_error"]
    event = new_events[1]
    assert event.payload.get("kind") == "protocol_error"
    assert event.payload.get("line") == "G4 P0"
    assert event.corr_id is not None
    assert not any(event.type in {"ack", "line_error"} for event in new_events)


def test_malformed_response_discards_only_its_own_tracker_entry(tmp_path: Path) -> None:
    session, _journal, _transport = _chunked_session(
        tmp_path, {"M0": [], "G4 P0": [b"error:\r\n"]}, name="malformed_after_m0"
    )
    m0_corr = session.send_unacked("M0", actor="job")
    with pytest.raises(SessionError, match="malformed protocol"):
        session.command("G4 P0", actor="cli")
    assert len(session._protocol.tracker) == 1
    pending = session._protocol.tracker.pop()
    assert pending is not None
    assert pending.corr_id == m0_corr
    session.release()


def test_trailing_limit_event_in_same_chunk_as_ok_is_recorded_and_alerted(
    tmp_path: Path,
) -> None:
    session, journal, transport = _chunked_session(
        tmp_path,
        {
            "G4 P0": [b"ok\r\n" + _LIMIT_LINE.encode("utf-8") + b"\r\n"],
            "$X": [b"ok\r\n"],
        },
        name="trailing_limit",
    )
    assert session.command("G4 P0", actor="cli") == ("ok",)
    session.release()

    assert transport.written.count("$X") == 1
    events = list(read_events(journal))
    hits = [event for event in events if event.type == "limit_hit"]
    alerts = [event for event in events if event.type == "alert"]
    assert len(hits) == 1
    assert hits[0].payload.get("axis") == "X"
    assert hits[0].payload.get("direction") == 1
    assert hits[0].payload.get("state") == "cancelled"
    assert [event.payload.get("text") for event in alerts] == [_LIMIT_LINE[len("[MSG:") : -1]]


def test_partial_line_is_retained_across_commands(tmp_path: Path) -> None:
    session, journal, _transport = _chunked_session(
        tmp_path,
        {
            "G4 P0": [b"ok\r\n<Idle|MPos:0,0,0|Pn:"],
            "G4 P1": [b"P|FS:0,0>\r\nok\r\n"],
        },
        name="partial_retention",
    )
    assert session.command("G4 P0", actor="cli") == ("ok",)
    responses = session.command("G4 P1", actor="cli")
    session.release()

    assert responses == ("<Idle|MPos:0,0,0|Pn:P|FS:0,0>", "ok")
    events = list(read_events(journal))
    triggers = [event for event in events if event.type == "probe_trigger"]
    assert len(triggers) == 1
    assert triggers[0].payload.get("pins") == ["P"]
    assert not [
        event
        for event in events
        if event.type == "transport_error" and event.payload.get("kind") == "protocol_error"
    ]


def test_clean_release_records_no_transport_error(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path, name="clean_release")
    session.open("fake")
    session.command("G4 P0", actor="cli")
    session.release()
    events = list(read_events(journal))
    assert not [event for event in events if event.type == "transport_error"]


def test_genuine_transport_timeout_error_remains_recorded(tmp_path: Path) -> None:
    transport = _ChunkedTransport(_baseline_chunks({"G4 P0": []}))
    journal = tmp_path / "timeout_error.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=0.05,
    )
    session.open("fake")
    with pytest.raises(SessionError, match="timeout"):
        session.command("G4 P0", actor="cli")
    session.release()
    errors = [event for event in list(read_events(journal)) if event.type == "transport_error"]
    assert len(errors) == 1
    assert errors[0].payload.get("kind") == "timeout"
    assert errors[0].payload.get("line") == "G4 P0"


def test_transport_close_failure_is_recorded_but_clean_close_is_not(tmp_path: Path) -> None:
    class _CloseErrorFake(FakeGrbl):
        def close(self) -> None:
            raise OSError(5, "close failed")

    journal = tmp_path / "close_error.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: _CloseErrorFake(),
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    session.release()
    errors = [event for event in list(read_events(journal)) if event.type == "transport_error"]
    assert len(errors) == 1
    assert errors[0].payload.get("kind") == "close_error"
    assert "close failed" in str(errors[0].payload.get("error"))


def test_duplicate_seq_journal_fails_closed_on_open(tmp_path: Path) -> None:
    journal = tmp_path / "duplicate_open.jsonl"
    journal.write_text(
        '{"actor":"sender","corr_id":null,"payload":{},"schema_version":1,"seq":1,'
        '"subsystem":"session","ts":"2026-12-14T00:00:00+00:00","type":"session_start"}\n'
        '{"actor":"sender","corr_id":null,"payload":{},"schema_version":1,"seq":1,'
        '"subsystem":"session","ts":"2026-12-14T00:00:00+00:00","type":"session_start"}\n',
        encoding="utf-8",
    )
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: FakeGrbl(),
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    with pytest.raises(EventError, match="strictly increasing"):
        session.open("fake")
    assert session._transport is None
    assert session._log is None


@pytest.mark.parametrize(
    ("chunk", "kind"),
    [
        (b"\xff\xfe\r\n", "framing_error"),
        (b"x" * 100_000 + b"\r\n", "framing_error"),
    ],
)
def test_malformed_framing_fails_closed_with_journal_event(
    tmp_path: Path, chunk: bytes, kind: str
) -> None:
    session, journal, _transport = _chunked_session(
        tmp_path,
        {"G4 P0": [chunk], "G4 P1": [b"ok\r\n"]},
        name=f"framing_{kind}",
    )
    with pytest.raises(SessionError, match="malformed protocol"):
        session.command("G4 P0", actor="cli")
    assert len(session._protocol.tracker) == 0
    assert session.command("G4 P1", actor="cli") == ("ok",)
    session.release()
    events = list(read_events(journal))
    errors = [
        event
        for event in events
        if event.type == "transport_error" and event.payload.get("kind") == kind
    ]
    assert len(errors) == 1
    assert errors[0].payload.get("line") == "G4 P0"


def test_cr_only_response_framing_is_accepted(tmp_path: Path) -> None:
    session, _journal, _transport = _chunked_session(
        tmp_path,
        {"G4 P0": [b"ok\r"]},
        name="cr_only",
    )
    assert session.command("G4 P0", actor="cli") == ("ok",)
    session.release()


def test_unknown_status_state_is_unknown_in_session_projection(tmp_path: Path) -> None:
    session, _journal, _transport = _chunked_session(
        tmp_path,
        {"?": [b"<Bogus:7|MPos:0,0,0|FS:0,0>\r\n"]},
        name="unknown_state",
    )
    machine = session.machine
    assert machine.state == "Unknown"
    assert machine.known is False
    session.release()


def test_command_tracker_backpressure_refuses_before_write(tmp_path: Path) -> None:
    session, journal, transport = _chunked_session(
        tmp_path,
        {"G4 P0": [b"ok\r\n"]},
        name="tracker_backpressure",
    )
    for _ in range(MAX_PENDING_COMMANDS):
        session.send_unacked("M0", actor="job")
    assert len(session._protocol.tracker) == MAX_PENDING_COMMANDS
    with pytest.raises(SessionError, match="tracker"):
        session.command("G4 P0", actor="cli")
    assert "G4 P0" not in transport.written
    session.release()
    events = list(read_events(journal))
    assert not [
        event
        for event in events
        if event.type == "line_sent" and event.payload.get("line") == "G4 P0"
    ]
    assert any(
        event.type == "transport_error" and event.payload.get("kind") == "tracker_full"
        for event in events
    )


def test_check_mode_through_fake_keeps_position_and_pinned_identity(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    projection = session.open("fake")
    assert projection.baseline["$I"][0] == "[VER:1.1f.20170801:]"
    session.command("$C", actor="cli")
    session.command("G1 X5 F100", actor="cli")
    status = session.poll_status(actor="cli")
    session.release()
    assert status.state == "Check"
    assert status.position == (0.0, 0.0, 0.0)
    assert fake.position == (0.0, 0.0, 0.0)
    events = list(read_events(journal))
    assert any(event.type == "line_sent" and event.payload.get("line") == "$C" for event in events)


def test_reset_while_running_alerts_and_rebaselines_g92_clean(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    session.open("fake")
    session.command("G0 Z5", actor="cli")
    session.command("G92 Z0", actor="cli")
    fake.set_state("Run")
    projection = session.soft_reset("job_stop", actor="cli")
    session.release()
    assert projection.state == "Alarm"
    events = list(read_events(journal))
    alerts = [event for event in events if event.type == "alert"]
    assert [event.payload.get("text") for event in alerts] == ["Reset while running"]
    errors = [event for event in events if event.type == "line_error"]
    assert [event.payload.get("code") for event in errors] == ["ALARM:3"]
    baseline = projection.baseline.get("$#", ())
    assert "[G92:0.000,0.000,0.000]" in baseline
    assert "[TLO:0.000]" in baseline


def test_malformed_and_overlong_lines_from_fake_fail_closed(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    session.open("fake")
    session.command("G1 Xabc", actor="cli")
    session.command("G0 X" + "1" * 100, actor="cli")
    session.release()
    events = list(read_events(journal))
    codes = [event.payload.get("code") for event in events if event.type == "line_error"]
    assert codes == ["error:2", "error:11"]
    assert fake.position == (0.0, 0.0, 0.0)


def _seed_history(journal: Path) -> None:
    with EventLog(journal, clock=lambda: FIXED_TS, actor="sender") as log:
        log.append(
            "probe_guard",
            subsystem="probe",
            payload={
                "axis": "Z",
                "direction": -1,
                "state": "stopped",
                "raw": "PROBE_EVENT axis=Z dir=-1 state=stopped",
                "position": [0.0, 0.0, 0.0],
                "pins": ["P"],
                "source": "firmware",
            },
        )
        log.append(
            "alert",
            subsystem="session",
            payload={"text": "PROBE_EVENT axis=Z dir=-1 state=stopped", "source": "firmware"},
        )
        log.append(
            "limit_hit",
            subsystem="session",
            payload={
                "axis": "X",
                "direction": 1,
                "state": "cancelled",
                "code": None,
                "position": [0.0, 0.0, 0.0],
                "pins": [],
                "source": "firmware",
            },
        )
        log.append(
            "alert",
            subsystem="session",
            payload={"text": "LIMIT_EVENT axis=X dir=+1 state=cancelled", "source": "firmware"},
        )


def test_on_event_never_delivers_history_loaded_at_open(tmp_path: Path) -> None:
    from tools.cnc_sender.events import SessionEvent

    journal = tmp_path / "history.jsonl"
    _seed_history(journal)
    session, _journal, _fake = _session(tmp_path, "history")
    received: list[SessionEvent] = []
    session.on_event = received.append
    session.open("fake")
    session.release()
    assert received
    assert session.generation == 1
    assert received[0].event.type == "session_start"
    assert received[0].generation == 1
    assert all(isinstance(item, SessionEvent) for item in received)
    assert all(item.event.seq > 4 for item in received)
    assert all(item.generation == 1 for item in received)
    assert {item.event.type for item in received}.isdisjoint({"probe_guard", "limit_hit"})
    assert not [item for item in received if item.event.type == "alert"]


def test_on_event_delivers_every_persisted_event_type_once_in_order(tmp_path: Path) -> None:
    from tools.cnc_sender.events import SessionEvent

    session, _journal, _fake = _session(tmp_path, "all_types")
    received: list[SessionEvent] = []
    session.on_event = received.append
    session.open("fake")
    received.clear()
    for event_type in sorted(EVENT_TYPES):
        session.record(event_type, subsystem="test", payload={"marker": event_type})
    session.release()
    assert [item.event.type for item in received] == sorted(EVENT_TYPES)
    assert all(item.generation == 1 for item in received)
    assert all(item.event.payload.get("marker") == item.event.type for item in received)


def test_on_event_never_delivers_ephemeral_status_ack(tmp_path: Path) -> None:
    from tools.cnc_sender.events import SessionEvent

    session, _journal, _fake = _session(tmp_path, "ephemeral")
    received: list[SessionEvent] = []
    session.on_event = received.append
    session.open("fake")
    received.clear()
    ephemeral = session._record_event(
        "ack",
        subsystem="session",
        payload={"line": "?", "response": ["<Idle|MPos:0,0,0>"]},
        persist=False,
    )
    session.release()
    assert ephemeral.seq > 0
    assert received == []


def test_reconnect_delivers_live_gap_and_reconnect_with_same_generation(tmp_path: Path) -> None:
    from tools.cnc_sender.events import SessionEvent

    journal = tmp_path / "reconnect.jsonl"
    fakes: list[FakeGrbl] = []

    def factory(port: str, baud: int) -> FakeGrbl:
        fake = FakeGrbl()
        fakes.append(fake)
        return fake

    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=factory,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    received: list[SessionEvent] = []
    session.on_event = received.append
    session.open("fake")
    last_before = received[-1].event.seq
    received.clear()
    session.reconnect("fake")
    session.release()
    assert session.generation == 1
    types = [item.event.type for item in received]
    assert "gap" in types
    assert "reconnect" in types
    assert "session_start" not in types
    assert all(item.generation == 1 for item in received)
    assert all(item.event.seq > last_before for item in received)
    assert types.index("gap") < types.index("reconnect")


def test_reopen_increments_generation_and_delivers_new_session_start(tmp_path: Path) -> None:
    from tools.cnc_sender.events import SessionEvent

    journal = tmp_path / "reopen.jsonl"
    fakes: list[FakeGrbl] = []

    def factory(port: str, baud: int) -> FakeGrbl:
        fake = FakeGrbl()
        fakes.append(fake)
        return fake

    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=factory,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    received: list[SessionEvent] = []
    session.on_event = received.append
    session.open("fake")
    last_first = received[-1].event.seq
    received.clear()
    session.release()
    session.open("fake")
    session.release()
    assert session.generation == 2
    assert received[0].event.type == "session_start"
    assert received[0].generation == 2
    assert all(item.generation == 2 for item in received)
    assert all(item.event.seq > last_first for item in received)
    assert not [item for item in received if item.event.type == "session_start"][1:]


def test_on_event_exception_propagates_after_recording(tmp_path: Path) -> None:
    from tools.cnc_sender.events import SessionEvent

    session, journal, _fake = _session(tmp_path, "callback_error")
    calls: list[str] = []

    def fail(item: SessionEvent) -> None:
        event = item.event
        calls.append(event.type)
        if event.type == "alert" and event.payload.get("text") == "x":
            raise RuntimeError("callback failed")

    session.on_event = fail
    session.open("fake")
    with pytest.raises(RuntimeError, match="callback failed"):
        session.record("alert", subsystem="session", payload={"source": "file", "text": "x"})
    session.release()
    assert calls[0] == "session_start"
    assert calls[-1] == "alert"
    assert any(
        event.type == "alert" and event.payload.get("text") == "x" for event in read_events(journal)
    )
