"""Controller operator-control dispatch tests (plan 022 TASK-7)."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.gui.controller import SenderController
from tools.cnc_sender.session import Session

REPO_ROOT = Path(__file__).parents[2]
FIXED_TS = "2026-12-14T00:00:00+00:00"


def _wait_until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition was not reached before the timeout")


def _controller(tmp_path: Path, fake: FakeGrbl | None = None) -> SenderController:
    transport = fake if fake is not None else FakeGrbl()
    transport.set_wco((0.0, 0.0, 0.0))

    def factory(journal: Path) -> Session:
        return Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: transport,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        )

    return SenderController(
        REPO_ROOT,
        tmp_path / "gui.jsonl",
        session_factory=factory,
    )


def _stop_events(controller: SenderController) -> list[object]:
    return [
        event
        for event in read_events(controller.journal_path)
        if event.type == "realtime_cmd" and event.payload.get("kind") == "soft_stop"
    ]


def test_pause_and_resume_requests_are_idempotent_and_logged_once(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    logs: list[str] = []
    errors: list[str] = []
    controller.on_log = logs.append
    controller.on_error = errors.append
    try:
        controller.pause_job()
        controller.pause_job()

        assert controller._poll_control() == "pause"
        assert controller._poll_control() is None
        assert sum("пауза" in line.lower() for line in logs) == 1
        assert errors == []

        controller.resume_job()
        controller.resume_job()

        assert controller._poll_control() == "resume"
        assert controller._poll_control() is None
        assert sum("продолж" in line.lower() for line in logs) == 1
        assert errors == []
    finally:
        controller.shutdown()


def test_stop_without_active_job_is_immediate_logged_once_and_queued_once(
    tmp_path: Path,
) -> None:
    controller = _controller(tmp_path)
    logs: list[str] = []
    errors: list[str] = []
    controller.on_log = logs.append
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)

        controller.stop_job()
        assert controller._session is not None
        assert len(_stop_events(controller)) == 1
        assert sum("остановка" in line.lower() for line in logs) == 1
        assert errors == []

        controller.stop_job()
        assert len(_stop_events(controller)) == 2
        assert sum("остановка" in line.lower() for line in logs) == 2
        assert controller._poll_control() == "stop"
        assert controller._poll_control() is None
        assert errors == []
    finally:
        controller.shutdown()


def test_stop_during_blocked_held_operation_has_no_error_dialog(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_delayed_completion(100000)
    controller = _controller(tmp_path, fake)
    logs: list[str] = []
    errors: list[str] = []
    statuses: list[object] = []
    controller.on_log = logs.append
    controller.on_error = errors.append
    controller.on_status = statuses.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        session = controller._session
        assert session is not None
        session.mark_position_homed()
        controller.goto_work(50.0)
        _wait_until(lambda: fake.state == "Run")
        session.realtime(b"!", actor="gui")
        _wait_until(lambda: fake.state == "Hold")

        controller.stop_job()

        assert fake.state == "Idle"
        assert len(_stop_events(controller)) == 1
        assert controller.worker.wait_idle(3.0)
        _wait_until(lambda: not controller.worker.busy)
        assert sum("остановка" in line.lower() for line in logs) == 1
        assert any("остановлено оператором" in line for line in logs)
        assert errors == []
        assert statuses
    finally:
        controller.shutdown()


def test_confirmed_job_resume_emits_updated_status_projection(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    statuses: list[object] = []
    events: list[object] = []
    controller.on_status = statuses.append
    controller.on_session_event = events.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        session = controller._session
        assert session is not None
        session.record(
            "job_start",
            subsystem="job",
            actor="job",
            payload={"file_sha256": "abc", "line_count": 3, "check_mode": False},
        )
        session.record(
            "job_pause",
            subsystem="job",
            actor="job",
            payload={"reason": "operator"},
        )
        statuses.clear()
        events.clear()

        session.record(
            "job_resume",
            subsystem="job",
            actor="job",
            payload={"reason": "operator"},
        )

        assert statuses, "confirmed job_resume must deliver an updated status projection"
        assert statuses[-1].job.status == "running"
        assert [item.event.type for item in events] == ["job_resume"]
    finally:
        controller.shutdown()
