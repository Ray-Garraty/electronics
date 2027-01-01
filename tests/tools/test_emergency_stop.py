"""Contract tests for the GUI emergency stop specification.

SSOT: `lib/sender/emergency_stop.yaml` + `docs/specs/cnc_sender_emergency_stop.md`.
The GUI stop button must immediately and unconditionally stop any operation on
any axis with no state/operation/axis prechecks.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
import yaml
from PySide6.QtWidgets import QApplication

from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.gui.controller import SenderController
from tools.cnc_sender.gui.job_panel import JobPanel
from tools.cnc_sender.session import EMERGENCY_STOP_BYTES, Session
from tools.cnc_sender.state import JobState

REPO_ROOT = Path(__file__).parents[2]
CONTRACT = REPO_ROOT / "lib" / "sender" / "emergency_stop.yaml"
SPEC = REPO_ROOT / "docs" / "specs" / "cnc_sender_emergency_stop.md"
FIXED_TS = "2026-12-14T00:00:00+00:00"


class _RecordingGrbl(FakeGrbl):
    def __init__(self) -> None:
        super().__init__()
        self.raw: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.raw.append(bytes(data))
        super().write(data)


def _session(tmp_path: Path, fake: FakeGrbl) -> tuple[Session, Path]:
    journal = tmp_path / "emergency.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    return session, journal


def test_contract_matches_spec_and_wire_bytes() -> None:
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    assert contract["contract"] == "emergency_stop"
    assert contract["trigger"] == "gui_stop_button"
    assert contract["scope"] == "any_operation"
    assert contract["axes"] == ["X", "Y", "Z"]
    assert contract["preconditions"] == []
    assert contract["state_checks"] == "none"
    assert contract["wire_bytes_hex"] == EMERGENCY_STOP_BYTES.hex() == "87"
    assert contract["wire_bytes"] == ["soft_stop"]
    assert contract["effects"] == ["decelerated_stop", "spindle_stop", "flush", "idle"]
    assert contract["forbidden"] == ["soft_reset", "alarm", "position_loss"]
    spec = SPEC.read_text(encoding="utf-8")
    assert "**any** active operation" in spec
    assert "There are no" in spec
    assert "state_checks: none" in spec


@pytest.fixture(scope="module")
def app() -> object:
    existing = QApplication.instance()
    application = existing if isinstance(existing, QApplication) else QApplication([])
    yield application


@pytest.mark.parametrize("state", ["Idle", "Run", "Hold", "Jog", "Alarm"])
def test_session_emergency_stop_is_unconditional(tmp_path: Path, state: str) -> None:
    fake = _RecordingGrbl()
    session, journal = _session(tmp_path, fake)
    fake.set_state(state)
    cancel = threading.Event()
    cancel.set()
    session.bind_cancel_event(cancel)
    try:
        session.emergency_stop(actor="gui")
        assert fake.raw[-1] == EMERGENCY_STOP_BYTES
        events = list(read_events(journal))
        stops = [
            event
            for event in events
            if event.type == "realtime_cmd" and event.payload.get("kind") == "soft_stop"
        ]
        assert stops[-1].payload["byte"] == "87"
        assert stops[-1].actor == "gui"
    finally:
        session.release()


def _wait_until(predicate: object, timeout: float = 3.0) -> None:
    assert callable(predicate)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition was not reached before the timeout")


def test_stop_aborts_an_inflight_operation_immediately(tmp_path: Path) -> None:
    fake = _RecordingGrbl()
    fake.set_wco((0.0, 0.0, 0.0))
    fake.set_delayed_completion(100000)
    controller = SenderController(
        REPO_ROOT,
        tmp_path / "gui.jsonl",
        session_factory=lambda journal: Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: fake,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        ),
    )
    logs: list[str] = []
    errors: list[str] = []
    controller.on_log = logs.append
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        session = controller._session
        assert session is not None
        session.mark_position_homed()
        controller.goto_work(50.0)
        _wait_until(lambda: fake.state == "Run")
        controller.emergency_stop()
        assert fake.raw[-1] == EMERGENCY_STOP_BYTES
        assert controller.worker.wait_idle(3.0)
        _wait_until(lambda: not controller.worker.busy)
        assert any("остановлено оператором" in line for line in logs)
        assert errors == []
        assert fake.state != "Run"
    finally:
        controller.shutdown()


def test_user_stop_stops_motion_keeps_position_no_reset_no_alarm(tmp_path: Path) -> None:
    """Integration (no machine): the GUI stop ends motion in Idle, keeps position."""
    fake = _RecordingGrbl()
    fake.set_wco((0.0, 0.0, 0.0))
    controller = SenderController(
        REPO_ROOT,
        tmp_path / "stop.jsonl",
        session_factory=lambda journal: Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: fake,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        ),
    )
    logs: list[str] = []
    errors: list[str] = []
    controller.on_log = logs.append
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        session = controller._session
        assert session is not None
        session.mark_position_homed()
        fake.set_delayed_completion(100000)
        session.command("G0 X12.5 Y4.25 Z-1.5", actor="gui")
        _wait_until(lambda: fake.state == "Run")
        before = fake.position
        assert before == (12.5, 4.25, -1.5)

        controller.emergency_stop()  # the GUI stop button path

        assert fake.raw[-1] == EMERGENCY_STOP_BYTES == b"\x87"
        assert controller.worker.wait_idle(3.0)
        _wait_until(lambda: not controller.worker.busy)
        assert fake.state == "Idle"
        assert fake.state != "Alarm"
        assert fake.position == before
        assert controller.connected is True
        assert errors == []
        events = list(read_events(controller.journal_path))
        assert not any(event.type == "gap" for event in events)
        assert not any(
            event.type == "realtime_cmd" and event.payload.get("byte") == "18" for event in events
        )
        assert not any("ALARM" in line for line in logs)

        controller.send_command("G0 X1 Y1")
        _wait_until(lambda: not controller.worker.busy)
        assert errors == []
        assert any(line.startswith("G0 X1 Y1") for line in fake.written)
    finally:
        controller.shutdown()


def test_machine_reset_shows_modal_once_and_stops_status_spam(tmp_path: Path) -> None:
    fake = _RecordingGrbl()
    controller = SenderController(
        REPO_ROOT,
        tmp_path / "reset.jsonl",
        session_factory=lambda journal: Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: fake,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        ),
    )
    logs: list[str] = []
    resets: list[str] = []
    controller.on_log = logs.append
    controller.on_machine_reset = resets.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        fake.write(b"\x18")  # a real reset: boot banner, no Alarm
        controller.refresh()
        _wait_until(lambda: len(resets) == 1)
        assert controller.connected is False
        assert not any("статус недоступен" in line for line in logs)
        controller.refresh()
        controller.refresh()
        assert len(resets) == 1
    finally:
        controller.shutdown()


def test_job_tab_stop_button_stops_the_spindle_immediately(
    app: QApplication, tmp_path: Path
) -> None:
    fake = _RecordingGrbl()
    controller = SenderController(
        REPO_ROOT,
        tmp_path / "job_stop.jsonl",
        session_factory=lambda journal: Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: fake,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        ),
    )
    panel = JobPanel()
    panel.stop_requested.connect(controller.stop_job)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        session = controller._session
        assert session is not None
        session.mark_position_homed()
        session.command("M3 S1000", actor="gui")
        assert fake._spindle == "M3"
        fake.set_state("Run")
        panel.set_connected(True)
        panel.update_job(JobState(status="running", line_count=10, lines_sent=2))
        assert panel.run_button.toolTip() == "Стоп"
        panel.run_button.click()
        assert fake.raw[-1] == EMERGENCY_STOP_BYTES
        _wait_until(lambda: not controller.worker.busy)
        assert fake._spindle == "M5"
        assert fake.state == "Idle"
    finally:
        panel.close()
        controller.shutdown()
