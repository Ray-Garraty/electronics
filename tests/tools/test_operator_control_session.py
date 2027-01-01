"""Hardware-free operator-control tests for the real Session and real firmware.

Uses the host-compiled patched Grbl firmware from TASK-4 through its real serial
byte path (docs/specs/cnc_sender_operator_control.md OC-2, OC-3, OC-5).
"""

from __future__ import annotations

import contextlib
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from tests.firmware.host_firmware import (
    FirmwareState,
    HostFirmwareTransport,
    build_host_runner,
)
from tools.cnc_sender.events import read_events
from tools.cnc_sender.session import EMERGENCY_STOP_BYTES, Session

REPO_ROOT = Path(__file__).resolve().parents[2]
MOVES_TO_FILL = 15
PAUSE_BYTE = b"!"
RESUME_BYTE = b"~"
PENDING_LINE = "G1 X2 F61"


class RecordingHostTransport:
    """Wrap the real firmware transport and record every UART byte write."""

    def __init__(self, inner: HostFirmwareTransport) -> None:
        self.inner = inner
        self.written: list[bytes] = []
        self.delay_query_reads = False
        self._delayed_reader: int | None = None
        self._lock = threading.Lock()

    def write(self, data: bytes) -> None:
        with self._lock:
            self.written.append(bytes(data))
            if self.delay_query_reads and bytes(data) == b"?":
                self._delayed_reader = threading.get_ident()
        self.inner.write(data)

    def read(self, timeout: float | None = None) -> bytes:
        with self._lock:
            if self._delayed_reader == threading.get_ident():
                self._delayed_reader = None
                delay = True
            else:
                delay = False
        if delay:
            time.sleep(0.02)
        return self.inner.read(timeout)

    def close(self) -> None:
        self.inner.close()


@pytest.fixture(scope="module")
def runner_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_host_runner(tmp_path_factory.mktemp("operator_control_session_host"))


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
    journal = tmp_path / "operator_control_session.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda _port, _baud: transport,
        timeout=4.0,
    )
    try:
        session.open(port="host")
    except Exception:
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


def _wait_until(predicate: Any, *, timeout: float = 3.0, what: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError(f"timed out waiting for {what}")


def _fill_planner_and_cycle(
    session: Session,
    transport: HostFirmwareTransport,
) -> FirmwareState:
    session.command("M3 S6000", actor="test")
    session.command("G91", actor="test")
    state = transport.state()
    for _ in range(MOVES_TO_FILL + 5):
        if state.blocks >= MOVES_TO_FILL:
            break
        session.command("G1 X2 F60", actor="test")
        state = transport.state()
    assert state.cycle and state.blocks >= MOVES_TO_FILL and state.pwm == 1
    return state


def _start_pending_line(
    session: Session, recorder: RecordingHostTransport
) -> tuple[threading.Thread, dict[str, object]]:
    result: dict[str, object] = {}

    def run() -> None:
        try:
            result["responses"] = session.command(PENDING_LINE, actor="job")
        except Exception as exc:
            result["error"] = repr(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    _wait_until(
        lambda: (
            len(session._protocol.tracker) == 1
            and recorder.written
            and recorder.written[-1] == (PENDING_LINE + "\n").encode()
        ),
        what="pending line write",
    )
    return thread, result


def test_operator_controls_pause_and_resume_while_a_line_wait_is_pending(
    firmware: tuple[Session, HostFirmwareTransport, RecordingHostTransport, Path],
) -> None:
    session, transport, recorder, _journal = firmware
    _fill_planner_and_cycle(session, transport)
    received: list[str] = []
    statuses: list[str] = []
    session.on_rx = received.append
    session.on_status = lambda state: statuses.append(state.state)

    line_thread, result = _start_pending_line(session, recorder)

    started = time.monotonic()
    session.realtime(PAUSE_BYTE, actor="gui")
    assert time.monotonic() - started < 0.5, "pause blocked on the pending line reply"
    assert recorder.written[-1] == PAUSE_BYTE
    _wait_until(lambda: transport.state().hold, what="firmware hold")
    recorder.delay_query_reads = True

    assert line_thread.is_alive(), "line wait ended before its acknowledgement"
    for _ in range(3):
        state = session.poll_status(actor="gui")
        assert state.state == "Hold"
    assert "Hold" in statuses
    assert not [line for line in received if line.startswith("<")], (
        f"status frames leaked into on_rx: {received!r}"
    )

    session.realtime(RESUME_BYTE, actor="gui")
    assert recorder.written[-1] == RESUME_BYTE
    line_thread.join(3.0)
    assert not line_thread.is_alive(), "line wait did not finish after resume"
    assert result == {"responses": ("ok",)}, (
        f"line reply must contain only the line terminal response: {result!r}"
    )
    assert len(session._protocol.tracker) == 0
    assert not [line for line in received if line.startswith("<")]
    assert received.count("ok") == 1


def test_spontaneous_status_frames_update_state_but_never_log_or_return_as_line_reply(
    firmware: tuple[Session, HostFirmwareTransport, RecordingHostTransport, Path],
) -> None:
    session, transport, recorder, journal = firmware
    _fill_planner_and_cycle(session, transport)
    received: list[str] = []
    status_states: list[str] = []
    session.on_rx = received.append
    session.on_status = lambda state: status_states.append(state.state)

    line_thread, result = _start_pending_line(session, recorder)
    session.realtime(PAUSE_BYTE, actor="gui")
    _wait_until(lambda: transport.state().hold, what="firmware hold")
    recorder.delay_query_reads = True
    session.poll_status(actor="gui")
    before_rx = len(received)
    before_statuses = len(status_states)
    for _ in range(4):
        state = session.poll_status(actor="gui")
        assert state.state == "Hold"
    assert len(status_states) > before_statuses
    assert len(received) == before_rx, "status frames duplicated operator on_rx output"
    assert not [line for line in received if line.startswith("<")]

    session.soft_stop(actor="gui")
    line_thread.join(3.0)
    assert not line_thread.is_alive()
    assert result == {"responses": ("ok",)}
    assert not [line for line in received if line.startswith("<")]
    session.flush()
    events = list(read_events(journal))
    line_acks = [
        event
        for event in events
        if event.type == "ack" and event.payload.get("line") == PENDING_LINE
    ]
    assert len(line_acks) == 1
    assert line_acks[0].payload.get("response") == ["ok"]


def test_stop_from_operator_thread_is_immediate_and_leaves_no_pending_control(
    firmware: tuple[Session, HostFirmwareTransport, RecordingHostTransport, Path],
) -> None:
    session, transport, recorder, journal = firmware
    _fill_planner_and_cycle(session, transport)
    line_thread, result = _start_pending_line(session, recorder)

    started = time.monotonic()
    session.soft_stop(actor="gui")
    assert time.monotonic() - started < 0.5, "soft stop waited for the pending line reply"
    assert recorder.written[-1] == EMERGENCY_STOP_BYTES
    line_thread.join(3.0)
    assert not line_thread.is_alive(), "pending line wait survived the stop"
    assert result == {"responses": ("ok",)}, f"unexpected stop outcome: {result!r}"
    final = transport.state()
    assert final.idle and final.suspend == 0 and final.pwm == 0 and final.blocks == 0
    assert len(session._protocol.tracker) == 0
    resumed = session.poll_status(actor="gui")
    assert resumed.state == "Idle"
    session.flush()
    events = list(read_events(journal))
    stops = [
        event
        for event in events
        if event.type == "realtime_cmd" and event.payload.get("kind") == "soft_stop"
    ]
    assert len(stops) == 1
    assert stops[0].payload.get("byte") == EMERGENCY_STOP_BYTES.hex()
    assert stops[0].actor == "gui"
    assert not [event for event in events if event.type == "gap"]
