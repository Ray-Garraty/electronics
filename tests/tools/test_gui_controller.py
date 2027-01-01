from __future__ import annotations

import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from tools.cnc_sender.events import Event, EventLog, read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.gui.controller import (
    ControlGate,
    ControllerError,
    HeightmapReport,
    ProbeReport,
    SenderController,
    control_gate,
)
from tools.cnc_sender.gui.tasks import SerialWorker
from tools.cnc_sender.job import JobResult
from tools.cnc_sender.limits_config import load_limits_config
from tools.cnc_sender.mapfile import CandleMap
from tools.cnc_sender.protocol import GrblSettings
from tools.cnc_sender.session import Session
from tools.cnc_sender.state import MachineState, MotionState

REPO_ROOT = Path(__file__).parents[2]
JOBS = Path(__file__).parent / "fixtures" / "jobs"
MAP_FIXTURE = Path(__file__).parent / "fixtures" / "maps" / "candle_v3_3x2_lf.map"
FIXED_TS = "2026-12-14T00:00:00+00:00"


def _wait_until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition was not reached before the timeout")


def _controller(
    tmp_path: Path,
    fake: FakeGrbl | None = None,
    *,
    healthy: bool = True,
) -> SenderController:
    transport = fake if fake is not None else FakeGrbl()
    if healthy:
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


def _mark_homed(controller: SenderController) -> None:
    session = controller._session
    assert session is not None
    session.mark_position_homed()


def _profile_repo(tmp_path: Path) -> Path:
    root = tmp_path / "profile_repo"
    machine_dir = root / "lib" / "machine" / "cnc3020"
    (root / "boards" / "test_board").mkdir(parents=True)
    machine_dir.mkdir(parents=True)
    (root / "workspace.yaml").write_text("active_board: test_board\n", encoding="utf-8")
    (root / "boards" / "test_board" / "board.yaml").write_text(
        "machine: cnc3020\n", encoding="utf-8"
    )
    for name in ("limits.yaml", "probing.yaml", "serial.yaml"):
        shutil.copy2(REPO_ROOT / "lib" / "machine" / "cnc3020" / name, machine_dir / name)
    return root


def _controller_in(root: Path, tmp_path: Path, fake: FakeGrbl) -> SenderController:
    fake.set_wco((0.0, 0.0, 0.0))

    def factory(journal: Path) -> Session:
        return Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: fake,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        )

    return SenderController(root, tmp_path / "gui.jsonl", session_factory=factory)


def test_connect_and_disconnect_publish_the_machine_state(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    statuses: list[MachineState] = []
    controller.on_status = statuses.append
    try:
        controller.connect("fake")
        _wait_until(
            lambda: controller.connected and bool(statuses) and statuses[-1].state == "Idle"
        )
        assert any(state.state == "Idle" for state in statuses)
        controller.disconnect()
        _wait_until(lambda: not controller.connected)
        assert statuses[-1].state == "Unknown"
    finally:
        controller.shutdown()


def _seed_historical_alerts(journal: Path) -> None:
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


def test_controller_forwards_only_live_session_events_in_order(tmp_path: Path) -> None:
    from tools.cnc_sender.events import SessionEvent

    _seed_historical_alerts(tmp_path / "gui.jsonl")
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    received: list[SessionEvent] = []
    statuses: list[MachineState] = []
    alerts: list[str] = []
    controller.on_session_event = received.append
    controller.on_status = statuses.append
    controller.on_alert = alerts.append
    try:
        controller.connect("fake")
        _wait_until(
            lambda: (
                controller.connected
                and not controller.worker.busy
                and any(item.event.type == "session_start" for item in received)
            )
        )
        assert received[0].event.type == "session_start"
        assert received[0].generation == 1
        assert all(item.event.seq > 3 for item in received)
        assert all(item.generation == 1 for item in received)
        assert not [item for item in received if item.event.type == "limit_hit"]

        fake.emit_probe_guard_next("stopped", on="$J=G91 Z-")
        controller.jog("Z", -1, 1.0, 100.0)
        _wait_until(
            lambda: (
                not controller.worker.busy
                and any(item.event.type == "probe_guard" for item in received)
                and any(item.event.type == "alert" for item in received)
            )
        )
        live = [item.event for item in received if item.event.seq > 3]
        assert [event.type for event in live].count("probe_guard") == 1
        assert [event.type for event in live].count("alert") == 1
        guard = next(event for event in live if event.type == "probe_guard")
        alert = next(event for event in live if event.type == "alert")
        assert guard.payload.get("state") == "stopped"
        assert alert.payload.get("source") == "firmware"
        assert all(item.generation == 1 for item in received)
        assert alerts == []
        assert any(
            item.source == "firmware" and "PROBE_EVENT" in item.text for item in statuses[-1].alerts
        )
    finally:
        controller.shutdown()


def test_connection_loss_disconnects_once_and_stops_refresh(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    lost: list[str] = []
    errors: list[str] = []
    statuses: list[MachineState] = []
    controller.on_connection_lost = lost.append
    controller.on_error = errors.append
    controller.on_status = statuses.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle()
        fake.close()
        controller.refresh()
        _wait_until(lambda: bool(lost))
        _wait_until(lambda: not controller.connected)
        assert lost == ["fake Grbl transport is closed"]
        assert errors == []
        assert statuses[-1].state == "Unknown"
        controller.refresh()
        time.sleep(0.05)
        assert len(lost) == 1
    finally:
        controller.shutdown()


def test_connect_uses_the_machine_profile_baud(tmp_path: Path) -> None:
    fake = FakeGrbl()
    seen: list[int] = []

    def factory(journal: Path) -> Session:
        def transport_factory(port: str, baud: int) -> FakeGrbl:
            seen.append(baud)
            return fake

        return Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=transport_factory,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        )

    controller = SenderController(
        REPO_ROOT,
        tmp_path / "gui.jsonl",
        session_factory=factory,
    )
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert seen == [115200]
    finally:
        controller.shutdown()


def test_jog_uses_the_core_jog_line_and_reports_status(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    statuses: list[MachineState] = []
    controller.on_status = statuses.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.jog("X", 1, 1.0)
        _wait_until(lambda: "$J=G91 X+1.000 F200" in fake.written)
        _wait_until(lambda: bool(statuses) and statuses[-1].state == "Idle")
        assert statuses[-1].state == "Idle"
    finally:
        controller.shutdown()


def test_z_up_jog_is_sent_after_a_probe_guard_stops_a_z_down_jog(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.emit_probe_guard_next("stopped", on="$J=G91 Z-")
    controller = _controller(tmp_path, fake)
    errors: list[str] = []
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.jog("Z", -1, 7.0, 500.0)
        _wait_until(lambda: bool(errors) and not controller.worker.busy)
        assert "probe guard" in errors[0]
        before = len(fake.written)
        controller.jog("Z", 1, 7.0, 500.0)
        _wait_until(
            lambda: "$J=G91 Z+7.000 F500" in fake.written[before:] and not controller.worker.busy
        )
        assert not [error for error in errors[1:] if "probe guard" in error]
    finally:
        controller.shutdown()


def test_jog_publishes_the_sent_command_and_machine_response_to_the_log(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    logs: list[str] = []
    controller.on_log = logs.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.jog("X", 1, 1.0)
        _wait_until(lambda: "> $J=G91 X+1.000 F200" in logs)
        tx_index = logs.index("> $J=G91 X+1.000 F200")
        _wait_until(lambda: "< ok" in logs[tx_index + 1 :])
    finally:
        controller.shutdown()


def test_jog_to_limit_sends_the_profile_travel_line_to_the_log_and_machine(
    tmp_path: Path,
) -> None:
    fake = FakeGrbl()
    fake.limit_event_next("X", 1, "cancelled")
    controller = _controller(tmp_path, fake)
    travel = controller.calibration_defaults()["X"]
    assert travel is not None
    logs: list[str] = []
    statuses: list[MachineState] = []
    controller.on_log = logs.append
    controller.on_status = statuses.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.jog_to_limit("X", 1, 200.0)
        _wait_until(lambda: f"> $J=G91 X+{travel:.3f} F200" in logs)
        _wait_until(lambda: f"$J=G91 X+{travel:.3f} F200" in fake.written)
        _wait_until(
            lambda: (
                bool(statuses)
                and statuses[-1].position is not None
                and abs(statuses[-1].position[0] + 2.0) < 1e-6
            )
        )
    finally:
        controller.shutdown()


def test_send_command_reports_core_errors_through_the_error_callback(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    errors: list[str] = []
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.send_command("G4 P0")
        _wait_until(lambda: "G4 P0" in fake.written)
        _wait_until(lambda: not controller.worker.busy)
        controller.send_command("M6")
        _wait_until(lambda: bool(errors))
        assert "error:20" in errors[-1]
    finally:
        controller.shutdown()


def test_job_progress_reaches_the_wire_line_count(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    progress: list[tuple[str, int, int]] = []
    finished: list[JobResult] = []
    controller.on_progress = lambda kind, done, total: progress.append((kind, done, total))
    controller.on_job_finished = finished.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None)
        controller.start_job()
        _wait_until(lambda: bool(finished))
        plan = controller.current_plan
        assert plan is not None
        total = len(plan.wire_lines)
        assert progress[-1] == ("job", total, total)
        assert finished[-1].outcome == "completed"
    finally:
        controller.shutdown()


def test_heightmap_probe_reports_points_and_publishes_the_map(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    progress: list[tuple[str, int, int]] = []
    maps: list[CandleMap] = []
    starts: list[tuple[int, int, object]] = []
    points: list[tuple[int, int, float]] = []
    controller.on_progress = lambda kind, done, total: progress.append((kind, done, total))
    controller.on_map_ready = maps.append
    controller.on_map_start = lambda x, y, border: starts.append((x, y, border))
    controller.on_map_point = lambda row, column, delta: points.append((row, column, delta))
    map_path = tmp_path / "surface.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None)
        controller.build_heightmap(3, 2, map_path)
        _wait_until(lambda: bool(maps))
        assert map_path.is_file()
        assert (maps[-1].grid_x, maps[-1].grid_y) == (3, 2)
        assert progress[-1] == ("map", 6, 6)
        assert controller.current_map is maps[-1]
        assert len(starts) == 1
        assert starts[0][:2] == (3, 2)
        assert len(points) == 6
        assert {(row, column) for row, column, _delta in points} == {
            (0, 0),
            (0, 1),
            (0, 2),
            (1, 0),
            (1, 1),
            (1, 2),
        }
        values = maps[-1].values
        for row, column, delta in points:
            assert delta == pytest.approx(values[row][column])
    finally:
        controller.shutdown()


def test_heightmap_probe_retracts_by_the_requested_lift_from_each_contact(
    tmp_path: Path,
) -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 0.3)
    controller = _controller(tmp_path, fake)
    reports: list[HeightmapReport] = []
    controller.on_heightmap_report = reports.append
    map_path = tmp_path / "lift.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.build_heightmap(2, 2, map_path, publish=False, retract_mm=3)
        _wait_until(lambda: bool(reports) and not controller.worker.busy)
        assert reports[0].ok is True
        assert fake.written.count("G0 Z3.300") == 4
        assert fake.written.count("G0 Z5.000") == 1
    finally:
        controller.shutdown()


def test_heightmap_rejects_an_out_of_range_retract_before_any_motion(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 0.3)
    controller = _controller(tmp_path, fake)
    reports: list[HeightmapReport] = []
    controller.on_heightmap_report = reports.append
    map_path = tmp_path / "bad_lift.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        before = len(fake.written)
        controller.build_heightmap(2, 2, map_path, publish=False, retract_mm=0)
        _wait_until(lambda: bool(reports) and not controller.worker.busy)
        assert reports[0].ok is False
        assert "retract" in reports[0].reason
        assert len(fake.written) == before
        assert not map_path.exists()
    finally:
        controller.shutdown()


def test_heightmap_deferred_build_reports_success_without_binding_the_map(
    tmp_path: Path,
) -> None:
    controller = _controller(tmp_path)
    reports: list[HeightmapReport] = []
    maps: list[CandleMap] = []
    logs: list[str] = []
    controller.on_heightmap_report = reports.append
    controller.on_map_ready = maps.append
    controller.on_log = logs.append
    map_path = tmp_path / "staged.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.build_heightmap(3, 2, map_path, publish=False)
        _wait_until(lambda: bool(reports) and not controller.worker.busy)
        assert len(reports) == 1
        report = reports[0]
        assert report.ok is True
        assert report.points_done == report.points_total == 6
        assert report.heightmap is not None
        assert report.heightmap.path == map_path
        assert (report.heightmap.grid_x, report.heightmap.grid_y) == (3, 2)
        assert map_path.is_file()
        assert maps == []
        assert controller.current_map is None
        assert any("карта построена" in line and "телеметрия" in line for line in logs)
    finally:
        controller.shutdown()


def test_staged_heightmap_status_keeps_the_saved_path_not_the_temp_file(
    tmp_path: Path,
) -> None:
    controller = _controller(tmp_path)
    reports: list[HeightmapReport] = []
    statuses: list[MachineState] = []
    controller.on_heightmap_report = reports.append
    controller.on_status = statuses.append
    staging = tmp_path / "staged.map"
    saved = tmp_path / "surface.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.build_heightmap(3, 2, staging, publish=False)
        _wait_until(lambda: bool(reports) and not controller.worker.busy)
        assert statuses[-1].map.path is None
        saved.write_bytes(staging.read_bytes())
        staging.unlink()
        controller.load_map_file(saved)
        _wait_until(lambda: controller.current_map is not None and not controller.worker.busy)
        assert statuses[-1].map.path == str(saved)
        assert (statuses[-1].map.grid_x, statuses[-1].map.grid_y) == (3, 2)
    finally:
        controller.shutdown()


def test_connect_does_not_restore_a_height_map_from_the_journal(tmp_path: Path) -> None:
    first = _controller(tmp_path)
    map_path = tmp_path / "surface.map"
    try:
        first.connect("fake")
        _wait_until(lambda: first.connected and not first.worker.busy)
        _mark_homed(first)
        first.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: first.current_plan is not None and not first.worker.busy)
        first.build_heightmap(2, 2, map_path)
        _wait_until(lambda: first.current_map is not None and not first.worker.busy)
        assert map_path.is_file()
    finally:
        first.shutdown()

    second = _controller(tmp_path)
    statuses: list[MachineState] = []
    second.on_status = statuses.append
    try:
        second.connect("fake")
        _wait_until(lambda: bool(statuses) and statuses[-1].state == "Idle")
        assert second.current_map is None
        assert all(state.map.path is None for state in statuses)
        assert all(state.probe.status == "idle" for state in statuses)
    finally:
        second.shutdown()


def test_heightmap_failure_emits_a_failure_report_and_no_map(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 0.3)
    fake.emit_probe_guard_next("blocked", on="G38.2")
    controller = _controller(tmp_path, fake)
    reports: list[HeightmapReport] = []
    controller.on_heightmap_report = reports.append
    map_path = tmp_path / "failed.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.build_heightmap(2, 2, map_path, publish=False)
        _wait_until(lambda: bool(reports) and not controller.worker.busy)
        assert len(reports) == 1
        assert reports[0].ok is False
        assert "blocked" in reports[0].reason
        assert reports[0].heightmap is None
        assert not map_path.exists()
        assert controller.current_map is None
    finally:
        controller.shutdown()


def test_the_serial_worker_never_runs_two_tasks_at_once() -> None:
    worker = SerialWorker()
    worker.start()
    lock = threading.Lock()
    active = {"now": 0, "max": 0}
    order: list[str] = []

    def task(name: str) -> None:
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
        order.append(f"{name}-start")
        time.sleep(0.02)
        order.append(f"{name}-end")
        with lock:
            active["now"] -= 1

    try:
        for name in ("a", "b", "c"):
            worker.submit(lambda value=name: task(value))
        assert worker.wait_idle(2.0)
        assert active["max"] == 1
        assert order == [
            "a-start",
            "a-end",
            "b-start",
            "b-end",
            "c-start",
            "c-end",
        ]
    finally:
        worker.stop()


def test_preflight_runs_automatically_after_connect(tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    reports: list[object] = []
    controller.on_preflight = reports.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _wait_until(lambda: bool(reports))
        report = reports[-1]
        assert report.ok is True
        names = {check.name for check in report.checks}
        assert "connection" in names
    finally:
        controller.shutdown()


def test_preflight_logs_the_firmware_warning_for_an_outdated_controller(
    tmp_path: Path,
) -> None:
    controller = _controller(tmp_path)
    logs: list[str] = []
    reports: list[object] = []
    controller.on_log = logs.append
    controller.on_preflight = reports.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and bool(reports))
        _wait_until(lambda: not controller.worker.busy)
        report = reports[-1]
        firmware = next(check for check in report.checks if check.name == "firmware")
        assert firmware.warning is True
        assert any(
            line.startswith("preflight firmware: WARN") and "1.1f.20170801" in line for line in logs
        )
    finally:
        controller.shutdown()


def test_connect_clears_alarm_during_preflight_and_readies_the_gate(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_state("Alarm")
    controller = _controller(tmp_path, fake)
    reports: list[object] = []
    controller.on_preflight = reports.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _wait_until(lambda: bool(reports))
        report = reports[-1]
        assert report.ok is True
        assert "$X" in fake.written
        gate = controller.control_gate()
        assert gate.ready is True
        assert gate.home is True
    finally:
        controller.shutdown()


class _SlowStatusGrbl(FakeGrbl):
    def __init__(self) -> None:
        super().__init__()
        self.slow_status = False
        self.status_started = threading.Event()
        self.release_status = threading.Event()

    def write(self, data: bytes) -> None:
        if self.slow_status and data == b"?":
            self.status_started.set()
            self.release_status.wait(2.0)
        super().write(data)


def test_macro_action_is_accepted_while_a_status_refresh_is_in_flight(tmp_path: Path) -> None:
    fake = _SlowStatusGrbl()
    controller = _controller(tmp_path, fake)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        fake.slow_status = True
        controller.refresh()
        assert fake.status_started.wait(2.0)
        controller.home()
        fake.release_status.set()
        _wait_until(lambda: "$H" in fake.written)
        _wait_until(lambda: not controller.worker.busy)
    finally:
        fake.release_status.set()
        controller.shutdown()


def test_status_refresh_does_not_toggle_the_busy_indicator(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    busy: list[bool] = []
    controller.on_busy = busy.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.worker.wait_idle(3.0)
        busy.clear()
        controller.refresh()
        _wait_until(lambda: not controller.worker.busy)
        time.sleep(0.05)
        assert busy == []
    finally:
        controller.shutdown()


def test_calibrate_homes_then_jogs_negative_to_the_limit_without_writing(
    tmp_path: Path,
) -> None:
    fake = FakeGrbl()
    fake.limit_event_next("X", -1, "cancelled")
    controller = _controller(tmp_path, fake)
    travel = controller.calibration_defaults()["X"]
    assert travel is not None
    references = []
    controller.on_calibration = references.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.calibrate("X")
        _wait_until(lambda: bool(references))
        reference = references[-1]
        assert reference.axis == "X"
        assert reference.commanded_mm == pytest.approx(travel)
        assert reference.old_steps_per_mm == pytest.approx(800.0)
        assert "$H" in fake.written
        assert f"$J=G91 X-{travel:.3f} F200" in fake.written
        assert "$100=" not in "\n".join(fake.written)
    finally:
        controller.shutdown()


def test_save_calibration_writes_the_setting_and_updates_the_profile(tmp_path: Path) -> None:
    root = _profile_repo(tmp_path)
    limits_path = root / "lib" / "machine" / "cnc3020" / "limits.yaml"
    before = load_limits_config(limits_path)
    fake = FakeGrbl()
    controller = _controller_in(root, tmp_path, fake)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.save_calibration("X", 792.03, 280.0)
        _wait_until(lambda: "$100=792.030" in fake.written)
        controller.worker.wait_idle(3.0)
        profile = load_limits_config(limits_path)
        assert profile.travel_x_mm == pytest.approx(280.0)
        assert profile.travel_y_mm == before.travel_y_mm
        assert controller.calibration_defaults()["X"] == pytest.approx(280.0)
    finally:
        controller.shutdown()


_BASELINE = {
    "$I": ("ok",),
    "$$": ("ok",),
    "$#": ("[G54:0.000,0.000,0.000]", "[G92:0.000,0.000,0.000]", "ok"),
    "$G": ("ok",),
    "?": ("<Idle|MPos:0.000,0.000,0.000|FS:0,0|WCO:0.000,0.000,0.000>",),
}


def _healthy_state(**overrides: object) -> MachineState:
    values: dict[str, object] = {
        "state": "Idle",
        "position": (0.0, 0.0, 0.0),
        "wco": (0.0, 0.0, 0.0),
        "baseline": _BASELINE,
        "preflight_ok": True,
        "settings": GrblSettings.from_lines(("$22=1",)),
    }
    values.update(overrides)
    return MachineState(**values)  # type: ignore[arg-type]


def test_control_gate_allows_only_a_healthy_idle_frame() -> None:
    assert control_gate(_healthy_state(), connected=True, homed=True) == ControlGate(
        ready=True, home=True, goto_work=True, coordinates=True
    )
    assert control_gate(_healthy_state(), connected=True) == ControlGate(ready=True, home=True)
    assert control_gate(_healthy_state(), connected=False, homed=True) == ControlGate()


@pytest.mark.parametrize(
    "overrides",
    [
        {"state": "Unknown"},
        {"state": "Run"},
        {"state": "Hold"},
        {"state": "Alarm"},
        {"gap_pending": True},
        {"baseline": {"$I": ("ok",)}},
    ],
)
def test_control_gate_refuses_invalid_state(overrides: dict[str, object]) -> None:
    assert control_gate(_healthy_state(**overrides), connected=True, homed=True) == ControlGate()


@pytest.mark.parametrize(
    "overrides",
    [
        {"preflight_ok": False},
        {"preflight_ok": None},
        {"position": None},
        {"position": (0.0, float("nan"), 0.0)},
        {"wco": None},
        {"wco": (0.0, float("inf"), 0.0)},
    ],
)
def test_control_gate_blocks_ready_and_coordinates_but_keeps_homing(
    overrides: dict[str, object],
) -> None:
    assert control_gate(_healthy_state(**overrides), connected=True, homed=True) == ControlGate(
        home=True
    )


def test_active_probe_pin_does_not_block_control_gate() -> None:
    state = _healthy_state(pins=frozenset({"P"}))
    assert control_gate(state, connected=True, homed=True) == ControlGate(
        ready=True, home=True, goto_work=True, coordinates=True
    )


@pytest.mark.parametrize(
    "settings",
    [GrblSettings.empty(), GrblSettings.from_lines(("$22=0",))],
)
def test_home_control_requires_homing_enabled(settings: GrblSettings) -> None:
    gate = control_gate(_healthy_state(settings=settings), connected=True)
    assert gate.ready is True
    assert gate.home is False


def test_goto_work_gate_ignores_z_and_g92_offsets() -> None:
    missing_g92 = dict(_BASELINE)
    missing_g92["$#"] = ("[G54:0.000,0.000,0.000]", "ok")
    gate = control_gate(_healthy_state(baseline=missing_g92), connected=True, homed=True)
    assert gate.ready is True
    assert gate.goto_work is True
    gate = control_gate(
        _healthy_state(gaps=1, motion=MotionState(g92=None)),
        connected=True,
        homed=True,
    )
    assert gate.ready is True
    assert gate.goto_work is True
    high_work_z = _healthy_state(
        position=(0.0, 0.0, 30.0),
        baseline={
            **_BASELINE,
            "$#": ("[G54:0.000,0.000,-30.730]", "[G92:0.000,0.000,1.530]", "ok"),
        },
    )
    gate = control_gate(high_work_z, connected=True, homed=True)
    assert gate.goto_work is True


def test_controller_rejects_motion_controls_in_invalid_states_without_wire_writes(
    tmp_path: Path,
) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        blocking_states = [
            _healthy_state(state="Run"),
            _healthy_state(state="Hold"),
            _healthy_state(state="Alarm"),
            _healthy_state(state="Unknown"),
            _healthy_state(gap_pending=True),
        ]
        ready_blocking_states = [
            _healthy_state(preflight_ok=False),
            _healthy_state(wco=None),
        ]
        actions = [
            lambda: controller.jog("X", 1, 1.0),
            lambda: controller.goto_work(),
            lambda: controller.probe_z(),
            lambda: controller.set_work_zero(),
            lambda: controller.raise_z(),
            lambda: controller.send_command("G4 P0"),
            lambda: controller.start_job(),
            lambda: controller.build_heightmap(2, 2, tmp_path / "map.map"),
            lambda: controller.calibrate("X"),
            lambda: controller.save_calibration("X", 800.0, 100.0),
        ]
        for state in [*blocking_states, *ready_blocking_states]:
            controller._state = state  # type: ignore[attr-defined]
            for action in actions:
                before = list(fake.written)
                with pytest.raises(ControllerError):
                    action()
                assert fake.written == before
        for state in blocking_states:
            controller._state = state  # type: ignore[attr-defined]
            before = list(fake.written)
            with pytest.raises(ControllerError):
                controller.home()
            assert fake.written == before
        controller._state = _healthy_state(  # type: ignore[attr-defined]
            settings=GrblSettings.from_lines(("$22=0",))
        )
        before = list(fake.written)
        with pytest.raises(ControllerError):
            controller.home()
        assert fake.written == before
    finally:
        controller.shutdown()


def test_controller_rejects_disconnected_busy_and_unhealthy_idle(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake, healthy=False)
    try:
        before = list(fake.written)
        with pytest.raises(ControllerError):
            controller.jog("X", 1, 1.0)
        assert fake.written == before
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        assert controller.control_gate() == ControlGate(home=True)
        before = list(fake.written)
        with pytest.raises(ControllerError):
            controller.probe_z()
        assert fake.written == before
        blocker = threading.Event()
        controller._submit("блокировка", blocker.wait)
        try:
            _wait_until(lambda: controller.worker.busy)
            before = list(fake.written)
            with pytest.raises(ControllerError, match="занят"):
                controller.jog("X", 1, 1.0)
            assert fake.written == before
        finally:
            blocker.set()
            controller.worker.wait_idle(3.0)
    finally:
        controller.shutdown()


def test_controller_goto_work_runs_without_g92_reference(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        _mark_homed(controller)
        missing_g92 = dict(_BASELINE)
        missing_g92["$#"] = ("[G54:0.000,0.000,0.000]", "ok")
        controller._state = _healthy_state(baseline=missing_g92)  # type: ignore[attr-defined]
        assert controller.control_gate().goto_work is True
        before = list(fake.written)
        controller.goto_work(85.0)
        _wait_until(lambda: "G1 X0 Y0 F85" in fake.written)
        controller.worker.wait_idle(3.0)
        added = fake.written[len(before) :]
        assert not any("Z" in line for line in added if line != "?")
    finally:
        controller.shutdown()


class _BlockingGrbl(FakeGrbl):
    def __init__(self, marker: bytes) -> None:
        super().__init__()
        self._marker = marker
        self.armed = threading.Event()

    def write(self, data: bytes) -> None:
        super().write(data)
        if self._marker in data:
            self.armed.set()

    def read(self, timeout: float | None = None) -> bytes:
        if self.armed.is_set():
            time.sleep(0.02 if timeout is None else min(timeout, 0.02))
            return b""
        return super().read(timeout)


def test_shutdown_cancels_blocked_probe_worker(tmp_path: Path) -> None:
    fake = _BlockingGrbl(b"G38.2")
    controller = _controller(tmp_path, fake)
    statuses: list[MachineState] = []
    busy: list[bool] = []
    errors: list[str] = []
    controller.on_status = statuses.append
    controller.on_busy = busy.append
    controller.on_error = errors.append
    map_path = tmp_path / "blocked.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.build_heightmap(2, 2, map_path)
        assert fake.armed.wait(3.0)
        _wait_until(lambda: controller.worker.busy)
        started = time.monotonic()
        controller.shutdown()
        elapsed = time.monotonic() - started
        assert elapsed < 2.0
        assert not controller.worker.alive
        assert not controller.worker.busy
        assert controller.connected is False
        assert controller.current_plan is None
        assert fake.closed
        assert statuses[-1].state == "Unknown"
        assert busy[-1] is False
        assert errors == []
        assert not map_path.exists()
        written = list(fake.written)
        time.sleep(0.05)
        assert fake.written == written
    finally:
        controller.shutdown()


def test_shutdown_during_m0_paused_job_aborts_cleanly(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    busy: list[bool] = []
    controller.on_busy = busy.append
    journal = tmp_path / "gui.jsonl"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "runner.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.start_job()
        _wait_until(lambda: fake.state == "Hold" and "M0" in fake.written, 3.0)
        time.sleep(0.1)
        started = time.monotonic()
        controller.shutdown()
        elapsed = time.monotonic() - started
        assert elapsed < 2.0
        assert not controller.worker.alive
        assert not controller.worker.busy
        assert controller.connected is False
        assert fake.closed
        assert not any("G1 X20 Y0" in line for line in fake.written)
        events = list(read_events(journal))
        ends = [event for event in events if event.type == "job_end"]
        assert ends
        assert ends[-1].payload.get("outcome") == "aborted"
        assert ends[-1].payload.get("reason") == "operator_stop"
        assert busy[-1] is False
    finally:
        controller.shutdown()


def test_disconnect_during_blocked_move_cancels_and_resets(tmp_path: Path) -> None:
    fake = _BlockingGrbl(b"$J=G91")
    controller = _controller(tmp_path, fake)
    statuses: list[MachineState] = []
    busy: list[bool] = []
    errors: list[str] = []
    controller.on_status = statuses.append
    controller.on_busy = busy.append
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.jog("X", 1, 1.0)
        assert fake.armed.wait(3.0)
        _wait_until(lambda: controller.worker.busy)
        started = time.monotonic()
        controller.disconnect()
        _wait_until(lambda: not controller.connected and not controller.worker.busy, 3.0)
        elapsed = time.monotonic() - started
        assert elapsed < 2.0
        assert controller.worker.alive
        assert controller.connected is False
        assert controller.current_plan is None
        assert fake.closed
        assert statuses[-1].state == "Unknown"
        assert busy[-1] is False
        assert errors == []
        written = list(fake.written)
        time.sleep(0.05)
        assert fake.written == written
    finally:
        controller.shutdown()


def test_shutdown_while_idle_releases_session_and_resets_state(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    statuses: list[MachineState] = []
    busy: list[bool] = []
    controller.on_status = statuses.append
    controller.on_busy = busy.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.shutdown()
        assert not controller.worker.alive
        assert not controller.worker.busy
        assert controller.connected is False
        assert fake.closed
        assert statuses[-1].state == "Unknown"
        assert busy[-1] is False
    finally:
        controller.shutdown()


def test_serial_worker_stop_drops_queued_tasks_and_cancels_active() -> None:
    worker = SerialWorker()
    worker.start()
    started = threading.Event()
    release = threading.Event()
    ran: list[str] = []

    def active() -> None:
        started.set()
        assert release.wait(2.0)

    try:
        worker.submit(active)
        assert started.wait(2.0)
        worker.submit(lambda: ran.append("queued"))
        worker.stop(timeout=2.0, cancel=release.set)
        assert not worker.alive
        assert not worker.busy
        assert worker.pending == 0
        assert ran == []
    finally:
        release.set()
        worker.stop()


def _wire_has_xy(line: str) -> bool:
    return any(token[:1].upper() in {"X", "Y"} for token in line.split() if token[:1].isalpha())


def test_connect_rejects_over_cap_probe_profile_before_opening_a_port(tmp_path: Path) -> None:
    root = _profile_repo(tmp_path)
    probing = root / "lib" / "machine" / "cnc3020" / "probing.yaml"
    text = probing.read_text(encoding="utf-8")
    assert "probe_feed_mm_min: 20" in text
    probing.write_text(
        text.replace("probe_feed_mm_min: 20", "probe_feed_mm_min: 21"), encoding="utf-8"
    )
    opened: list[Path] = []
    errors: list[str] = []

    def factory(journal: Path) -> Session:
        opened.append(journal)
        raise AssertionError("over-cap probing profile must not open a session")

    controller = SenderController(root, tmp_path / "gui.jsonl", session_factory=factory)
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: bool(errors) and not controller.worker.busy)
        assert not controller.connected
        assert opened == []
        assert "max_probe_feed_z_mm_min" in errors[-1]
    finally:
        controller.shutdown()


def test_connect_rejects_a_missing_unbound_probe_profile_before_opening_a_port(
    tmp_path: Path,
) -> None:
    root = _profile_repo(tmp_path)
    (root / "lib" / "machine" / "cnc3020" / "probing.yaml").unlink()
    opened: list[Path] = []
    errors: list[str] = []

    def factory(journal: Path) -> Session:
        opened.append(journal)
        raise AssertionError("missing probing profile must not open a session")

    controller = SenderController(root, tmp_path / "gui.jsonl", session_factory=factory)
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: bool(errors) and not controller.worker.busy)
        assert not controller.connected
        assert opened == []
        assert "probing profile not found" in errors[-1]
    finally:
        controller.shutdown()


def test_probe_z_guard_abort_alerts_and_keeps_zero_xy(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 2.0)
    fake.emit_probe_guard_next("blocked", on="G38.2")
    controller = _controller(tmp_path, fake)
    alerts: list[str] = []
    errors: list[str] = []
    controller.on_alert = alerts.append
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.probe_z()
        _wait_until(lambda: bool(alerts) and not controller.worker.busy)
        assert any(
            "проба прервана" in alert and "guard" in alert and "telemetry_count" in alert
            for alert in alerts
        )
        assert errors
        assert fake.probe_lock is False
        assert "G92 Z0" not in fake.written
        assert not [line for line in fake.written if _wire_has_xy(line)]
    finally:
        controller.shutdown()


def test_probe_z_success_emits_a_probe_report_with_the_workpiece_z(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 2.0)
    controller = _controller(tmp_path, fake)
    reports: list[ProbeReport] = []
    controller.on_probe_report = reports.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.probe_z()
        _wait_until(lambda: bool(reports) and not controller.worker.busy)
        assert len(reports) == 1
        assert reports[0].ok is True
        assert reports[0].z_mm == pytest.approx(2.0)
        assert reports[0].reason == ""
    finally:
        controller.shutdown()


def test_probe_z_failure_emits_a_failed_probe_report(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 2.0)
    fake.emit_probe_guard_next("blocked", on="G38.2")
    controller = _controller(tmp_path, fake)
    reports: list[ProbeReport] = []
    errors: list[str] = []
    controller.on_probe_report = reports.append
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.probe_z()
        _wait_until(lambda: bool(reports) and bool(errors) and not controller.worker.busy)
        assert len(reports) == 1
        assert reports[0].ok is False
        assert reports[0].z_mm is None
        assert reports[0].reason
    finally:
        controller.shutdown()


def test_home_alarm8_reset_silence_surfaces_error_unknown_and_clears_busy(
    tmp_path: Path,
) -> None:
    fake = FakeGrbl()
    fake.set_wco((0.0, 0.0, 0.0))
    fake.homing_alarm_then_reset(8)

    def factory(journal: Path) -> Session:
        return Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: fake,
            clock=lambda: FIXED_TS,
        )

    controller = SenderController(REPO_ROOT, tmp_path / "gui_reset.jsonl", session_factory=factory)
    statuses: list[MachineState] = []
    errors: list[str] = []
    busy: list[bool] = []
    controller.on_status = statuses.append
    controller.on_error = errors.append
    controller.on_busy = busy.append
    journal = tmp_path / "gui_reset.jsonl"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        controller.home()
        _wait_until(
            lambda: (
                bool(errors)
                and bool(statuses)
                and statuses[-1].state == "Unknown"
                and not controller.worker.busy
            ),
            3.0,
        )
        assert controller.worker.wait_idle(1.0)
        assert "reset" in errors[-1]
        assert statuses[-1].state == "Unknown"
        assert busy[-1] is False
        assert controller.control_gate().ready is False
        written = list(fake.written)
        controller.refresh()
        _wait_until(lambda: not controller.worker.busy, 3.0)
        assert fake.written == written
        events = list(read_events(journal))
        assert any(
            event.type == "line_error" and event.payload.get("code") == "ALARM:8"
            for event in events
        )
        assert any(event.type == "home_fail" for event in events)
    finally:
        controller.shutdown()


def test_probe_z_refuses_a_lost_position_frame_after_a_reset_until_homed(
    tmp_path: Path,
) -> None:
    fake = FakeGrbl()
    fake.write(b"G10 L2 P1 Z-25.000\n")
    fake.read()
    fake.set_probe_surface(lambda x, y: -5.0)
    fake.set_state("Alarm")
    controller = _controller(tmp_path, fake)
    errors: list[str] = []
    alerts: list[str] = []
    controller.on_error = errors.append
    controller.on_alert = alerts.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert fake.state == "Idle"
        assert "$X" in fake.written
        before = len(fake.written)
        with pytest.raises(ControllerError, match="не готово"):
            controller.probe_z()
        sent = fake.written[before:]
        assert not [line for line in sent if line.startswith(("$P=1", "G1 Z", "G38.2", "G92"))], (
            "the Z probe moved in a frame whose position the reset had lost"
        )
        assert errors == []
    finally:
        controller.shutdown()


def test_probe_z_runs_after_an_explicit_home_restores_the_position_frame(
    tmp_path: Path,
) -> None:
    fake = FakeGrbl()
    fake.write(b"G10 L2 P1 Z-25.000\n")
    fake.read()
    fake.set_probe_surface(lambda x, y: -5.0)
    fake.set_state("Alarm")
    controller = _controller(tmp_path, fake)
    errors: list[str] = []
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.home()
        _wait_until(lambda: "$H" in fake.written and not controller.worker.busy)
        fake.set_probe_surface(lambda x, y: -25.0)
        controller.probe_z()
        _wait_until(
            lambda: not controller.worker.busy and (bool(errors) or "G92 Z0" in fake.written)
        )
        assert errors == []
        assert "G92 Z0" in fake.written
    finally:
        controller.shutdown()


def test_probe_z_reports_telemetry_and_zero_xy(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 2.0)
    controller = _controller(tmp_path, fake)
    logs: list[str] = []
    errors: list[str] = []
    controller.on_log = logs.append
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.probe_z()
        _wait_until(
            lambda: any("телеметрия" in line for line in logs) and not controller.worker.busy
        )
        assert any(
            "Z0 на контакте: 2.000 мм" in line and "'telemetry_count': 3" in line for line in logs
        )
        assert errors == []
        assert "$P=1" in fake.written
        assert "$P=0" in fake.written
        assert not [line for line in fake.written if _wire_has_xy(line)]
        assert "G92 Z0" in fake.written
    finally:
        controller.shutdown()


def test_heightmap_guard_abort_alerts_and_leaves_no_map(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 0.3)
    fake.emit_probe_guard_next("blocked", on="G38.2")
    controller = _controller(tmp_path, fake)
    alerts: list[str] = []
    errors: list[str] = []
    maps: list[CandleMap] = []
    controller.on_alert = alerts.append
    controller.on_error = errors.append
    controller.on_map_ready = maps.append
    map_path = tmp_path / "blocked.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.build_heightmap(2, 2, map_path)
        _wait_until(lambda: bool(alerts) and not controller.worker.busy)
        assert any(
            "проба прервана" in alert and "guard" in alert and "telemetry_count" in alert
            for alert in alerts
        )
        assert not map_path.exists()
        assert not map_path.with_name(map_path.name + ".tmp").exists()
        assert maps == []
        assert "G92 Z0" not in fake.written
        assert "$X" not in fake.written
        locked = False
        for line in fake.written:
            if line == "$P=1":
                locked = True
            elif line == "$P=0":
                locked = False
            elif locked and line != "?":
                assert not _wire_has_xy(line)
    finally:
        controller.shutdown()


def test_heightmap_build_reports_telemetry_and_lock_serialized_xy(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 0.3)
    controller = _controller(tmp_path, fake)
    logs: list[str] = []
    maps: list[CandleMap] = []
    controller.on_log = logs.append
    controller.on_map_ready = maps.append
    map_path = tmp_path / "surface.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.build_heightmap(2, 2, map_path)
        _wait_until(lambda: bool(maps) and not controller.worker.busy)
        assert any("телеметрия" in line and "'telemetry_count': 0" not in line for line in logs)
        locked = False
        for line in fake.written:
            if line == "$P=1":
                locked = True
            elif line == "$P=0":
                locked = False
            elif locked and line != "?":
                assert not _wire_has_xy(line)
        assert fake.written.count("$P=1") >= 1
        assert fake.written.count("$P=0") >= 1
    finally:
        controller.shutdown()


def _line_sent_events(journal: Path) -> list[Event]:
    if not journal.exists():
        return []
    return [event for event in read_events(journal) if event.type == "line_sent"]


def test_busy_worker_rejects_motion_jog_raw_and_start_submissions_without_queue_growth(
    tmp_path: Path,
) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    journal = tmp_path / "gui.jsonl"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        blocker = threading.Event()
        controller._submit("блокировка", blocker.wait)
        try:
            _wait_until(lambda: controller.worker.busy)
            pending = controller.worker.pending
            written = list(fake.written)
            lines_before = [event.payload.get("line") for event in _line_sent_events(journal)]
            actions = [
                lambda: controller.jog("X", 1, 1.0),
                lambda: controller.jog_to_limit("X", 1, 200.0),
                lambda: controller.home(),
                lambda: controller.goto_work(),
                lambda: controller.probe_z(),
                lambda: controller.set_work_zero(),
                lambda: controller.raise_z(),
                lambda: controller.send_command("G4 P0"),
                lambda: controller.start_job(),
                lambda: controller.build_heightmap(2, 2, tmp_path / "busy.map"),
                lambda: controller.calibrate("X"),
                lambda: controller.save_calibration("X", 800.0, 100.0),
            ]
            for action in actions:
                with pytest.raises(ControllerError, match="занят"):
                    action()
            assert controller.worker.pending == pending
            assert fake.written == written
            assert [
                event.payload.get("line") for event in _line_sent_events(journal)
            ] == lines_before
        finally:
            blocker.set()
            controller.worker.wait_idle(3.0)
    finally:
        controller.shutdown()


@pytest.mark.parametrize(
    "text",
    [
        "G0 X1\nG1 Y2",
        "G0 X1\rG1 Y2",
        "G0 X",
        "G0 X1 Y",
        "G99 X1",
        "M999",
        "A1 X1",
        "$J=G91 X1 A2",
        "$UNKNOWN",
        "",
        "   ",
    ],
)
def test_invalid_raw_commands_are_rejected_before_any_wire_write_or_line_sent(
    tmp_path: Path, text: str
) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    journal = tmp_path / "gui.jsonl"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        written = list(fake.written)
        lines_before = [event.payload.get("line") for event in _line_sent_events(journal)]
        with pytest.raises(ControllerError):
            controller.send_command(text)
        assert fake.written == written
        assert [event.payload.get("line") for event in _line_sent_events(journal)] == lines_before
        assert not controller.worker.busy
    finally:
        controller.shutdown()


@pytest.mark.parametrize("state", ["Hold", "Alarm"])
@pytest.mark.parametrize("raw", ["G0 X1", "G92 Z0", "$X"])
def test_raw_motion_offset_and_reset_are_rejected_when_state_is_not_ready(
    tmp_path: Path, state: str, raw: str
) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    journal = tmp_path / "gui.jsonl"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        controller._state = _healthy_state(state=state)  # type: ignore[attr-defined]
        written = list(fake.written)
        lines_before = [event.payload.get("line") for event in _line_sent_events(journal)]
        with pytest.raises(ControllerError):
            controller.send_command(raw)
        assert fake.written == written
        assert [event.payload.get("line") for event in _line_sent_events(journal)] == lines_before
        controller._state = _healthy_state(  # type: ignore[attr-defined]
            gap_pending=True
        )
        with pytest.raises(ControllerError):
            controller.send_command(raw)
        assert fake.written == written
        assert [event.payload.get("line") for event in _line_sent_events(journal)] == lines_before
    finally:
        controller.shutdown()


def test_set_spindle_speed_sends_an_s_word_and_rejects_out_of_range(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        assert controller.spindle_rpm_limit() == 12000
        controller.set_spindle_speed(3000)
        _wait_until(lambda: "S3000" in fake.written)
        assert controller.worker.wait_idle(3.0)
        written = list(fake.written)
        with pytest.raises(ControllerError):
            controller.set_spindle_speed(12001)
        assert fake.written == written
    finally:
        controller.shutdown()


def test_valid_single_raw_command_keeps_gui_actor_and_metadata(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    journal = tmp_path / "gui.jsonl"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        controller.send_command("G0 X5")
        _wait_until(lambda: "G0 X5" in fake.written)
        assert controller.worker.wait_idle(3.0)
        assert fake.written.count("G0 X5") == 1
        sent = [
            event for event in _line_sent_events(journal) if event.payload.get("line") == "G0 X5"
        ]
        assert len(sent) == 1
        assert sent[0].actor == "gui"
        assert sent[0].payload.get("raw_kind") == "motion"
        assert sent[0].payload.get("bytes") == len(b"G0 X5\n")
    finally:
        controller.shutdown()


class _DropOnWriteGrbl(FakeGrbl):
    def __init__(self, marker: bytes) -> None:
        super().__init__()
        self._marker = marker

    def write(self, data: bytes) -> None:
        if self._marker in data:
            raise OSError("link dropped")
        super().write(data)


def test_disconnect_clears_loaded_job_map_and_blocks_stale_start(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_wco((0.0, 0.0, 0.0))
    opened: list[FakeGrbl] = []

    def factory(journal: Path) -> Session:
        transport = fake if not opened else FakeGrbl()
        transport.set_wco((0.0, 0.0, 0.0))
        opened.append(transport)
        return Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: transport,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        )

    controller = SenderController(REPO_ROOT, tmp_path / "gui.jsonl", session_factory=factory)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.load_map_file(MAP_FIXTURE)
        _wait_until(lambda: controller.current_map is not None and not controller.worker.busy)
        assert controller.current_plan is not None
        assert controller.current_map is not None
        controller.disconnect()
        _wait_until(lambda: not controller.connected and not controller.worker.busy)
        assert controller.current_plan is None
        assert controller.current_map is None
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        _mark_homed(controller)
        written = list(fake.written)
        with pytest.raises(ControllerError, match="NC-файл не загружен"):
            controller.start_job()
        assert fake.written == written
        assert controller.current_plan is None
        assert controller.current_map is None
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        with pytest.raises(ControllerError, match="карта высот не загружена"):
            controller.start_job(use_map=True)
        assert fake.written == written
    finally:
        controller.shutdown()


def test_connection_loss_mid_job_records_lost_result_and_one_modal(tmp_path: Path) -> None:
    fake = _DropOnWriteGrbl(b"G1 X10 Y0 F200")
    controller = _controller(tmp_path, fake)
    journal = tmp_path / "gui.jsonl"
    order: list[str] = []
    alerts: list[str] = []
    finished: list[JobResult] = []
    lost: list[str] = []
    controller.on_alert = lambda text: (alerts.append(text), order.append("alert"))
    controller.on_job_finished = lambda result: (
        finished.append(result),
        order.append("job_finished"),
    )
    controller.on_connection_lost = lambda text: (lost.append(text), order.append("lost_modal"))
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(JOBS / "runner.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.start_job()
        _wait_until(lambda: bool(lost) and not controller.worker.busy)
        assert len(lost) == 1
        assert len(finished) == 1
        assert finished[0].outcome == "lost"
        assert "link dropped" in finished[0].reason
        assert alerts and any("потеря связи" in alert for alert in alerts)
        assert order.index("alert") < order.index("lost_modal")
        assert order.index("job_finished") < order.index("lost_modal")
        assert not controller.connected
        assert controller.current_plan is None
        assert controller.current_map is None
        assert fake.closed
        events = list(read_events(journal))
        ends = [event for event in events if event.type == "job_end"]
        assert ends
        assert ends[-1].payload.get("outcome") == "lost"
    finally:
        controller.shutdown()


def test_probe_guard_journals_events_and_surfaces_firmware_alert(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 2.0)
    fake.emit_probe_guard_next("blocked", on="G38.2")
    controller = _controller(tmp_path, fake)
    journal = tmp_path / "gui.jsonl"
    alerts: list[str] = []
    statuses: list[MachineState] = []
    errors: list[str] = []
    controller.on_alert = alerts.append
    controller.on_status = statuses.append
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.probe_z()
        _wait_until(
            lambda: (
                bool(alerts)
                and bool(errors)
                and bool(statuses)
                and any(alert.source == "firmware" for alert in statuses[-1].alerts)
                and not controller.worker.busy
            )
        )
        assert any("проба прервана" in alert for alert in alerts)
        events = list(read_events(journal))
        guards = [event for event in events if event.type == "probe_guard"]
        journal_alerts = [event for event in events if event.type == "alert"]
        assert len(guards) == 1
        assert guards[0].payload.get("state") == "blocked"
        assert guards[0].payload.get("source") == "firmware"
        firmware_alerts = [
            event for event in journal_alerts if event.payload.get("source") == "firmware"
        ]
        assert len(firmware_alerts) == 1
        assert "PROBE_EVENT" in str(firmware_alerts[0].payload.get("text"))
        assert statuses
        assert any(
            alert.source == "firmware" and "PROBE_EVENT" in alert.text
            for alert in statuses[-1].alerts
        )
    finally:
        controller.shutdown()


@pytest.mark.parametrize(
    "overrides",
    [{"state": "Hold"}, {"state": "Alarm"}, {"gap_pending": True}],
)
def test_calibration_start_and_save_are_rejected_when_not_ready(
    tmp_path: Path, overrides: dict[str, object]
) -> None:
    root = _profile_repo(tmp_path)
    limits_path = root / "lib" / "machine" / "cnc3020" / "limits.yaml"
    before = limits_path.read_bytes()
    fake = FakeGrbl()
    controller = _controller_in(root, tmp_path, fake)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        controller._state = _healthy_state(**overrides)  # type: ignore[attr-defined]
        written = list(fake.written)
        with pytest.raises(ControllerError):
            controller.calibrate("X")
        with pytest.raises(ControllerError):
            controller.save_calibration("X", 792.03, 280.0)
        assert fake.written == written
        assert limits_path.read_bytes() == before
    finally:
        controller.shutdown()


def test_save_calibration_with_read_only_profile_leaves_eeprom_and_profile_unchanged(
    tmp_path: Path,
) -> None:
    root = _profile_repo(tmp_path)
    limits_path = root / "lib" / "machine" / "cnc3020" / "limits.yaml"
    before = limits_path.read_bytes()
    fake = FakeGrbl()
    controller = _controller_in(root, tmp_path, fake)
    errors: list[str] = []
    controller.on_error = errors.append
    limits_path.chmod(0o444)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        written = list(fake.written)
        controller.save_calibration("X", 792.03, 280.0)
        _wait_until(lambda: bool(errors) and not controller.worker.busy)
        assert any("read-only" in error for error in errors)
        assert fake.written == written
        assert "$100=" not in "\n".join(fake.written)
        assert limits_path.read_bytes() == before
    finally:
        limits_path.chmod(0o644)
        controller.shutdown()


class _RejectSettingGrbl(FakeGrbl):
    def __init__(self, prefix: str) -> None:
        super().__init__()
        self.prefix = prefix
        self.rejected: list[str] = []

    def _respond(self, line: str) -> None:
        if line.startswith(self.prefix):
            self.rejected.append(line)
            self._send("error:7")
            return
        super()._respond(line)


def test_save_calibration_eeprom_rejection_rolls_back_the_profile(tmp_path: Path) -> None:
    root = _profile_repo(tmp_path)
    limits_path = root / "lib" / "machine" / "cnc3020" / "limits.yaml"
    before = limits_path.read_bytes()
    fake = _RejectSettingGrbl("$100=")
    controller = _controller_in(root, tmp_path, fake)
    errors: list[str] = []
    saved: list[str] = []
    controller.on_error = errors.append
    controller.on_calibration_saved = lambda axis, actual: saved.append(axis)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        controller.save_calibration("X", 792.03, 280.0)
        _wait_until(lambda: bool(errors) and not controller.worker.busy)
        assert fake.rejected == ["$100=792.030"]
        assert any("error:7" in error for error in errors)
        assert saved == []
        assert limits_path.read_bytes() == before
        assert list(limits_path.parent.glob(".*.tmp")) == []
        assert list(limits_path.parent.glob(".*.check")) == []
    finally:
        controller.shutdown()


class _IgnoreSettingGrbl(FakeGrbl):
    def __init__(self, prefix: str) -> None:
        super().__init__()
        self.prefix = prefix
        self.settings_written: list[str] = []

    def _respond(self, line: str) -> None:
        if line.startswith(self.prefix):
            self.settings_written.append(line)
            self._send("ok")
            return
        super()._respond(line)


def test_save_calibration_readback_mismatch_rolls_back_eeprom_and_profile(
    tmp_path: Path,
) -> None:
    root = _profile_repo(tmp_path)
    limits_path = root / "lib" / "machine" / "cnc3020" / "limits.yaml"
    before = limits_path.read_bytes()
    fake = _IgnoreSettingGrbl("$100=")
    controller = _controller_in(root, tmp_path, fake)
    errors: list[str] = []
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.worker.wait_idle(3.0)
        controller.save_calibration("X", 792.03, 280.0)
        _wait_until(lambda: bool(errors) and not controller.worker.busy)
        assert any("readback mismatch" in error for error in errors)
        assert fake.settings_written == ["$100=792.030", "$100=800.000"]
        assert limits_path.read_bytes() == before
    finally:
        controller.shutdown()


def test_coordinate_actions_wait_for_homing_in_the_current_connection(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller.homed_in_session is False
        gate = controller.control_gate()
        assert gate.ready is True
        assert gate.home is True
        assert gate.coordinates is False
        assert gate.goto_work is False
        before = list(fake.written)
        for action in (
            controller.goto_work,
            controller.probe_z,
            controller.set_work_zero,
            controller.start_job,
            lambda: controller.build_heightmap(2, 2, tmp_path / "map.map"),
        ):
            with pytest.raises(ControllerError, match="не готово"):
                action()
        assert fake.written == before

        controller.home()
        assert controller.worker.wait_idle(3.0)
        assert controller.homed_in_session is True
        assert controller.control_gate().coordinates is True
        assert controller.control_gate().goto_work is True

    finally:
        controller.shutdown()
    next_controller = _controller(tmp_path / "next", FakeGrbl())
    try:
        next_controller.connect("fake")
        _wait_until(lambda: next_controller.connected and not next_controller.worker.busy)
        assert next_controller.homed_in_session is False
        assert next_controller.control_gate().coordinates is False
    finally:
        next_controller.shutdown()


def test_active_probe_allows_homing_and_xy_but_refuses_z_down_and_probe(
    tmp_path: Path,
) -> None:
    fake = FakeGrbl()
    fake.set_pins("P")
    controller = _controller(tmp_path, fake)
    errors: list[str] = []
    controller.on_error = errors.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        controller.home()
        assert controller.worker.wait_idle(3.0)
        assert controller.homed_in_session is True
        assert controller.control_gate().coordinates is True

        controller.jog("X", 1, 1.0)
        _wait_until(lambda: any("$J=G91 X+1.000" in line for line in fake.written))
        assert controller.worker.wait_idle(3.0)

        controller.jog("Z", -1, 1.0)
        _wait_until(lambda: bool(errors) and not controller.worker.busy)
        assert any("probe is active" in error for error in errors)
        assert not any("Z-1.000" in line for line in fake.written)

        errors.clear()
        before = list(fake.written)
        controller.probe_z()
        _wait_until(lambda: bool(errors) and not controller.worker.busy)
        assert not any(
            line.startswith(("$P=1", "G38.2", "G1 Z")) for line in fake.written[len(before) :]
        )
    finally:
        controller.shutdown()


def test_drill_change_job_auto_probes_then_waits_for_second_prompt(
    tmp_path: Path,
) -> None:
    from harness.common.gcode_contract import drill_change_message, drill_probe_ready_message

    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 0.0)
    controller = _controller(tmp_path, fake)
    alerts: list[str] = []
    drills: list[tuple[float, str]] = []
    reports: list[ProbeReport] = []
    finished: list[JobResult] = []

    def on_drill(diameter: float, text: str) -> None:
        drills.append((diameter, text))
        controller.tool_change_ready()

    def on_alert(text: str) -> None:
        alerts.append(text)
        if text == drill_probe_ready_message():
            controller.resume_job()

    controller.on_drill_change = on_drill
    controller.on_alert = on_alert
    controller.on_probe_report = reports.append
    controller.on_job_finished = finished.append
    nc = tmp_path / "drill.nc"
    nc.write_text(
        f"G21 G90\n(MSG, {drill_change_message(0.8)})\nM0\nG0 X5 Y5 Z5\nG1 X6 Y5 F100\nM2\n",
        encoding="utf-8",
    )
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        _mark_homed(controller)
        controller.load_job(nc)
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.start_job()
        _wait_until(lambda: bool(finished))
        assert drills == [(0.8, drill_change_message(0.8))]
        assert alerts == [drill_probe_ready_message()]
        assert reports[-1].ok is True
        assert reports[-1].z_mm == pytest.approx(0.0)
        assert finished[-1].outcome == "completed"
        assert "G92 Z0" in fake.written
        assert any(_wire_has_xy(line) and "X0" in line and "Y0" in line for line in fake.written)
        events = list(read_events(tmp_path / "gui.jsonl"))
        assert sum(1 for event in events if event.type == "realtime_cmd") == 1
        assert sum(1 for event in events if event.type == "job_resume") == 1
        assert not any(event.type == "job_abort" for event in events)
    finally:
        controller.shutdown()
