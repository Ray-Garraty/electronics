from __future__ import annotations

import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.gui.controller import SenderController
from tools.cnc_sender.gui.tasks import SerialWorker
from tools.cnc_sender.job import JobResult
from tools.cnc_sender.limits_config import load_limits_config
from tools.cnc_sender.mapfile import CandleMap
from tools.cnc_sender.session import Session
from tools.cnc_sender.state import MachineState

REPO_ROOT = Path(__file__).parents[2]
JOBS = Path(__file__).parent / "fixtures" / "jobs"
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
        _wait_until(lambda: bool(statuses) and statuses[-1].state == "Idle")
        assert controller.connected
        assert any(state.state == "Idle" for state in statuses)
        controller.disconnect()
        _wait_until(lambda: not controller.connected)
        assert statuses[-1].state == "Unknown"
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
        _wait_until(lambda: controller.connected)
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
        _wait_until(lambda: controller.connected)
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
        _wait_until(lambda: controller.connected)
        controller.jog("X", 1, 1.0)
        _wait_until(lambda: "$J=G91 X+1.000 F200" in fake.written)
        _wait_until(lambda: bool(statuses))
        assert statuses[-1].state == "Idle"
    finally:
        controller.shutdown()


def test_jog_publishes_the_sent_command_and_machine_response_to_the_log(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    logs: list[str] = []
    controller.on_log = logs.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected)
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
        _wait_until(lambda: controller.connected)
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
        _wait_until(lambda: controller.connected)
        controller.send_command("G4 P0")
        _wait_until(lambda: "G4 P0" in fake.written)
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
        _wait_until(lambda: controller.connected)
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
    controller.on_progress = lambda kind, done, total: progress.append((kind, done, total))
    controller.on_map_ready = maps.append
    map_path = tmp_path / "surface.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected)
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None)
        controller.build_heightmap(3, 2, map_path)
        _wait_until(lambda: bool(maps))
        assert map_path.is_file()
        assert (maps[-1].grid_x, maps[-1].grid_y) == (3, 2)
        assert progress[-1] == ("map", 7, 7)
        assert controller.current_map is maps[-1]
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
        _wait_until(lambda: controller.connected)
        _wait_until(lambda: bool(reports))
        report = reports[-1]
        assert report.ok is True
        names = {check.name for check in report.checks}
        assert "connection" in names
    finally:
        controller.shutdown()


def test_status_refresh_does_not_toggle_the_busy_indicator(tmp_path: Path) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    busy: list[bool] = []
    controller.on_busy = busy.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected)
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
        _wait_until(lambda: controller.connected)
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
        _wait_until(lambda: controller.connected)
        controller.save_calibration("X", 792.03, 280.0)
        _wait_until(lambda: "$100=792.030" in fake.written)
        controller.worker.wait_idle(3.0)
        profile = load_limits_config(limits_path)
        assert profile.travel_x_mm == pytest.approx(280.0)
        assert profile.travel_y_mm == before.travel_y_mm
        assert controller.calibration_defaults()["X"] == pytest.approx(280.0)
    finally:
        controller.shutdown()
