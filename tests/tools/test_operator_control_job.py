"""Hardware-free operator-control tests for the real JobRunner and firmware.

Uses the host-compiled patched Grbl firmware through the real Session serial
path (docs/specs/cnc_sender_operator_control.md OC-3, OC-4).
"""

from __future__ import annotations

import contextlib
import time
from pathlib import Path

import pytest

from tests.firmware.host_firmware import HostFirmwareTransport, build_host_runner
from tests.tools.test_operator_control_session import RecordingHostTransport
from tools.cnc_sender.events import Event, read_events
from tools.cnc_sender.job import Control, JobPlan, run_job
from tools.cnc_sender.session import EMERGENCY_STOP_BYTES, Session

REPO_ROOT = Path(__file__).resolve().parents[2]
MOVES_TO_FILL = 15
PAUSE_BYTE = b"!"
RESUME_BYTE = b"~"
PENDING_LINE = "G1 X2 F60"


@pytest.fixture(scope="module")
def runner_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_host_runner(tmp_path_factory.mktemp("operator_control_job_host"))


@pytest.fixture
def firmware(
    runner_binary: Path, tmp_path: Path
) -> tuple[Session, HostFirmwareTransport, RecordingHostTransport, Path]:
    inner = HostFirmwareTransport(runner_binary)
    try:
        inner.wait_boot()
    except Exception:
        inner.close()
        raise
    transport = RecordingHostTransport(inner)
    journal = tmp_path / "operator_control_job.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda _port, _baud: transport,
        timeout=4.0,
    )
    try:
        session.open(port="host")
        session.command("$22=1", actor="test")
        session.command("$$", actor="test")
    except Exception:
        with contextlib.suppress(Exception):
            session.close()
        with contextlib.suppress(Exception):
            inner.close()
        raise
    try:
        yield session, inner, transport, journal
    finally:
        try:
            session.close()
        finally:
            with contextlib.suppress(Exception):
                inner.close()


def _plan(tmp_path: Path, lines: list[str], name: str = "job.nc") -> JobPlan:
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return JobPlan.from_path(path, repo_root=REPO_ROOT)


def _moving_plan(tmp_path: Path, count: int = 20) -> JobPlan:
    return _plan(tmp_path, ["G91", *([PENDING_LINE] * count)])


def _events(journal: Path, session: Session) -> list[Event]:
    session.flush()
    return list(read_events(journal))


def test_pause_during_pending_line_waits_for_hold_and_confirms_resume(
    firmware: tuple[Session, HostFirmwareTransport, RecordingHostTransport, Path],
    tmp_path: Path,
) -> None:
    session, transport, recorder, journal = firmware
    plan = _moving_plan(tmp_path)
    state = {
        "pause_requested": False,
        "pause_seen": False,
        "resume_requested": False,
        "resume_seen": False,
        "repeat_pause": False,
        "repeat_resume": False,
        "tracker_at_pause": None,
        "state_at_resume": None,
        "writes_at_resume": None,
    }

    def poll() -> str | None:
        job = session.machine.job
        if (
            not state["pause_requested"]
            and session._protocol.tracker
            and transport.state().blocks >= MOVES_TO_FILL
        ):
            state["pause_requested"] = True
            return "pause"
        if state["pause_requested"] and not state["pause_seen"] and job.status == "paused":
            state["pause_seen"] = True
            state["tracker_at_pause"] = len(session._protocol.tracker)
            if not state["repeat_pause"] and not state["resume_requested"]:
                state["repeat_pause"] = True
                return "pause"
        if state["resume_requested"] and not state["resume_seen"] and job.status == "running":
            state["resume_seen"] = True
            state["state_at_resume"] = session.machine.state
            state["writes_at_resume"] = list(recorder.written)
        if state["pause_seen"] and not state["resume_requested"]:
            state["resume_requested"] = True
            return "resume"
        if state["resume_requested"] and not state["repeat_resume"]:
            state["repeat_resume"] = True
            return "resume"
        return None

    result = run_job(session, plan, control=Control(poll), actor="job")
    events = _events(journal, session)

    assert result.outcome == "completed"
    assert result.lines_sent == len(plan.wire_lines)
    assert state["pause_seen"] and state["resume_seen"]
    assert state["tracker_at_pause"] == 1, "pause was confirmed after the pending line acked"
    assert state["state_at_resume"] != "Hold"
    assert recorder.written.count(PAUSE_BYTE) == 1
    assert recorder.written.count(RESUME_BYTE) == 1
    writes = state["writes_at_resume"] or []
    assert any(write == RESUME_BYTE for write in writes)
    types = [event.type for event in events]
    assert types.count("job_pause") == 1
    assert types.count("job_resume") == 1
    pause = next(i for i, event in enumerate(events) if event.type == "job_pause")
    resume_cmd = next(
        i
        for i, event in enumerate(events)
        if event.type == "realtime_cmd" and event.payload.get("byte") == "7e"
    )
    resume = next(i for i, event in enumerate(events) if event.type == "job_resume")
    assert pause < resume_cmd < resume
    assert not any(
        event.type == "line_sent" and event.subsystem == "job" for event in events[pause:resume_cmd]
    )


def test_stop_during_pending_line_aborts_without_waiting_for_ack(
    firmware: tuple[Session, HostFirmwareTransport, RecordingHostTransport, Path],
    tmp_path: Path,
) -> None:
    session, transport, recorder, journal = firmware
    plan = _moving_plan(tmp_path)
    stopped = {"done": False}

    def poll() -> str | None:
        if (
            not stopped["done"]
            and session._protocol.tracker
            and transport.state().blocks >= MOVES_TO_FILL
        ):
            stopped["done"] = True
            return "stop"
        return None

    started = time.monotonic()
    result = run_job(session, plan, control=Control(poll), actor="job")
    elapsed = time.monotonic() - started
    events = _events(journal, session)
    final = transport.wait_for(
        lambda state: state.idle and state.suspend == 0 and state.pwm == 0 and state.blocks == 0
    )

    assert elapsed < 2.0, "stop waited for the pending line acknowledgement"
    assert stopped["done"] is True
    assert result.outcome == "aborted"
    assert result.reason == "operator_stop"
    assert recorder.written.count(EMERGENCY_STOP_BYTES) >= 1
    assert final.idle and final.suspend == 0 and final.pwm == 0 and final.blocks == 0
    assert len(session._protocol.tracker) == 0
    assert [event.type for event in events].count("job_abort") == 1
    soft_stops = [
        event
        for event in events
        if event.type == "realtime_cmd" and event.payload.get("kind") == "soft_stop"
    ]
    assert len(soft_stops) == 1
    assert soft_stops[0].payload.get("byte") == EMERGENCY_STOP_BYTES.hex()
    assert not any(event.type == "job_pause" for event in events)


def test_stop_while_held_and_pending_aborts_without_waiting_for_ack(
    firmware: tuple[Session, HostFirmwareTransport, RecordingHostTransport, Path],
    tmp_path: Path,
) -> None:
    session, transport, recorder, journal = firmware
    plan = _moving_plan(tmp_path)
    state = {"pause_requested": False, "stop_requested": False}

    def poll() -> str | None:
        if (
            not state["pause_requested"]
            and session._protocol.tracker
            and transport.state().blocks >= MOVES_TO_FILL
        ):
            state["pause_requested"] = True
            return "pause"
        if (
            state["pause_requested"]
            and not state["stop_requested"]
            and session.machine.job.status == "paused"
        ):
            state["stop_requested"] = True
            return "stop"
        return None

    started = time.monotonic()
    result = run_job(session, plan, control=Control(poll), actor="job")
    elapsed = time.monotonic() - started
    events = _events(journal, session)
    final = transport.wait_for(
        lambda state: state.idle and state.suspend == 0 and state.pwm == 0 and state.blocks == 0
    )

    assert elapsed < 2.0, "stop while held waited for the pending line acknowledgement"
    assert state["stop_requested"] is True
    assert result.outcome == "aborted"
    assert result.reason == "operator_stop"
    assert recorder.written.count(EMERGENCY_STOP_BYTES) >= 1
    assert recorder.written.count(RESUME_BYTE) == 0
    assert final.idle and final.suspend == 0 and final.pwm == 0 and final.blocks == 0
    assert len(session._protocol.tracker) == 0
    types = [event.type for event in events]
    assert types.count("job_pause") == 1
    assert types.count("job_abort") == 1
    assert types.count("job_resume") == 0


def test_tool_change_pause_and_resume_use_confirmed_machine(
    firmware: tuple[Session, HostFirmwareTransport, RecordingHostTransport, Path],
    tmp_path: Path,
) -> None:
    session, _transport, recorder, journal = firmware
    plan = _plan(tmp_path, ["G1 X0.1 F6000", "M0", "G1 X0.1 F6000"], name="tool_change.nc")
    state = {"resume_requested": False, "pause_state": None}

    def poll() -> str | None:
        job = session.machine.job
        if job.status == "paused" and state["pause_state"] is None:
            state["pause_state"] = session.machine.state
            state["resume_requested"] = True
            return "resume"
        return None

    result = run_job(session, plan, control=Control(poll), actor="job")
    events = _events(journal, session)

    assert result.outcome == "completed"
    assert state["pause_state"] == "Hold"
    assert recorder.written.count(RESUME_BYTE) >= 1
    types = [event.type for event in events]
    assert types.count("job_pause") == 1
    assert types.count("job_resume") == 1
    pause = next(i for i, event in enumerate(events) if event.type == "job_pause")
    resume_cmd = next(
        i
        for i, event in enumerate(events)
        if event.type == "realtime_cmd" and event.payload.get("byte") == "7e"
    )
    resume = next(i for i, event in enumerate(events) if event.type == "job_resume")
    assert pause < resume_cmd < resume


def test_check_mode_uses_the_same_machine_without_tool_change_pause(
    firmware: tuple[Session, HostFirmwareTransport, RecordingHostTransport, Path],
    tmp_path: Path,
) -> None:
    session, transport, recorder, journal = firmware
    plan = _plan(tmp_path, ["G1 X1 F60", "M0", "G1 X1 F60"], name="check_mode.nc")
    state = {"pause_requested": False, "resume_requested": False}

    def poll() -> str | None:
        job = session.machine.job
        if not state["pause_requested"] and job.line_no >= 1:
            state["pause_requested"] = True
            return "pause"
        if not state["resume_requested"] and job.status == "paused":
            state["resume_requested"] = True
            return "resume"
        return None

    result = run_job(session, plan, control=Control(poll), actor="job", check_mode=True)
    events = _events(journal, session)

    assert result.outcome == "completed"
    assert result.check_mode is True
    assert transport.state().idle
    assert recorder.written.count(PAUSE_BYTE) == 1
    assert recorder.written.count(RESUME_BYTE) == 1
    pauses = [event for event in events if event.type == "job_pause"]
    resumes = [event for event in events if event.type == "job_resume"]
    assert len(pauses) == len(resumes) == 1
    assert pauses[0].payload.get("reason") == "operator"
    assert not any(event.type == "line_error" for event in events)
    assert any(event.type == "line_sent" and event.payload.get("line") == "$C" for event in events)
