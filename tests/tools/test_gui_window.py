from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QProgressBar, QPushButton

from tools.cnc_sender.calibration import CalibrationReference
from tools.cnc_sender.events import Event, EventLog, SessionEvent
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.gui.controller import (
    JOB_LABEL,
    ControlGate,
    ControllerError,
    HeightmapReport,
    ProbeReport,
    SenderController,
)
from tools.cnc_sender.gui.window import MainWindow
from tools.cnc_sender.job import JobPlan, JobResult
from tools.cnc_sender.mapfile import load_map
from tools.cnc_sender.probe import Border
from tools.cnc_sender.protocol import GrblSettings
from tools.cnc_sender.session import Session
from tools.cnc_sender.state import (
    Alert,
    MachineState,
    MapState,
    MotionLimit,
    MotionState,
)

REPO_ROOT = Path(__file__).parents[2]
FIXED_TS = "2026-12-14T00:00:00+00:00"
JOBS = Path(__file__).parent / "fixtures" / "jobs"
MAPS = Path(__file__).parent / "fixtures" / "maps"


@pytest.fixture(scope="module")
def app() -> Iterator[QApplication]:
    existing = QApplication.instance()
    application = existing if isinstance(existing, QApplication) else QApplication([])
    yield application


class FakeController:
    def __init__(self) -> None:
        self.connected = False
        self.homed_in_session = True
        self.refresh_calls = 0
        self.calls: list[str] = []

    def refresh(self) -> None:
        self.refresh_calls += 1

    def shutdown(self) -> None:
        self.calls.append("shutdown")

    def connect(self, port: str) -> None:
        self.calls.append("connect")

    def disconnect(self) -> None:
        self.calls.append("disconnect")

    def preflight(self) -> None:
        self.calls.append("preflight")

    def home(self) -> None:
        self.calls.append("home")

    def goto_work(self, feed: float | None = None) -> None:
        self.calls.append("goto_work" if feed is None else f"goto_work:{feed:g}")

    def probe_z(self) -> None:
        self.calls.append("probe_z")

    def set_work_zero(self) -> None:
        self.calls.append("set_work_zero")

    def raise_z(self) -> None:
        self.calls.append("raise_z")

    def jog(self, axis: str, direction: int, step: float, feed: float | None = None) -> None:
        self.calls.append(f"jog:{axis}:{direction}:{step}:{feed}")

    def jog_feed_limits(self) -> tuple[float, float]:
        return (200.0, 200.0)

    def spindle_rpm_limit(self) -> int:
        return 12000

    def set_spindle_speed(self, rpm: int) -> None:
        self.calls.append(f"spindle:{rpm}")

    def start_spindle(self, rpm: int) -> None:
        self.calls.append(f"spindle_start:{rpm}")

    def stop_spindle(self) -> None:
        self.calls.append("spindle_stop")

    def emergency_stop(self) -> None:
        self.calls.append("emergency_stop")

    def cancel_jog(self) -> None:
        self.calls.append("cancel_jog")

    def send_command(self, text: str) -> None:
        self.calls.append(f"command:{text}")

    def load_job(self, path: Path) -> None:
        self.calls.append(f"load:{path}")

    def start_job(self, *, check_mode: bool = False, use_map: bool = False) -> None:
        self.calls.append("start")

    def pause_job(self) -> None:
        self.calls.append("pause")

    def resume_job(self) -> None:
        self.calls.append("resume")

    def stop_job(self) -> None:
        self.calls.append("stop")

    def build_heightmap(
        self,
        grid_x: int,
        grid_y: int,
        map_path: Path,
        *,
        publish: bool = True,
        retract_mm: int | None = None,
    ) -> None:
        self.calls.append("heightmap")
        self.heightmap_call = (grid_x, grid_y, Path(map_path), publish, retract_mm)

    def load_map_file(self, path: Path) -> None:
        self.calls.append(f"map:{path}")

    def calibrate(self, axis: str) -> None:
        self.calls.append(f"calibrate:{axis}")

    def save_calibration(self, axis: str, steps_per_mm: float, actual_mm: float) -> None:
        self.calls.append(f"save_calibration:{axis}:{steps_per_mm:.3f}:{actual_mm:.3f}")

    def calibration_defaults(self) -> dict[str, float | None]:
        return {"X": 284.869, "Y": 158.406, "Z": 39.491}

    def control_gate(self) -> ControlGate:
        return ControlGate(ready=True, home=True, goto_work=True, coordinates=True)


def _settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


def _wait_until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition was not reached before the timeout")


def _process_until(app: QApplication, predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    def polled() -> bool:
        app.processEvents()
        return predicate()

    _wait_until(polled, timeout)


def _connect_controller(app: QApplication, controller: SenderController) -> None:
    controller.connect("fake")
    _process_until(app, lambda: controller.connected and not controller.worker.busy)
    app.processEvents()


class _BlockedProbeGrbl(FakeGrbl):
    def __init__(self) -> None:
        super().__init__()
        self.armed = threading.Event()

    def write(self, data: bytes) -> None:
        super().write(data)
        if b"G38.2" in data:
            self.armed.set()

    def read(self, timeout: float | None = None) -> bytes:
        if self.armed.is_set():
            time.sleep(0.02 if timeout is None else min(timeout, 0.02))
            return b""
        return super().read(timeout)


class _DuplicateLimitGrbl(FakeGrbl):
    def _send(self, line: str) -> None:
        super()._send(line)
        if "LIMIT_EVENT" in line:
            super()._send(line)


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

    return SenderController(REPO_ROOT, tmp_path / "window.jsonl", session_factory=factory)


def test_window_builds_with_connection_and_status_panels(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    window = MainWindow(controller)
    try:
        assert "pcb-sender" in window.windowTitle()
        buttons = {button.text() for button in window.connection_panel.findChildren(QPushButton)}
        assert "Подключить" in buttons
        assert "Preflight" not in buttons
        assert window.status_panel.state_text == "—"
    finally:
        window.close()


def test_status_signal_updates_the_projection_label(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    window = MainWindow(controller)
    try:
        window.status_received.emit(MachineState(state="Idle"))
        app.processEvents()
        assert window.status_panel.state_text == "Idle"
        window.busy_changed.emit(True)
        app.processEvents()
    finally:
        window.close()


def test_position_is_hidden_until_homing_references_the_machine(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.connected = True
    controller.homed_in_session = False
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.status_received.emit(MachineState(state="Idle", position=(0.0, 0.0, 0.0)))
        app.processEvents()
        assert window.status_panel.position_text == "—"
        controller.homed_in_session = True
        window.status_received.emit(MachineState(state="Idle", position=(1.5, 2.25, -3.0)))
        app.processEvents()
        assert window.status_panel.position_text == "1.500, 2.250, -3.000"
    finally:
        window.close()


def test_work_coordinates_show_xy_without_z(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.status_received.emit(
            MachineState(
                state="Idle",
                baseline={"$#": ("[G54:1.000,2.000,3.000]",)},
            )
        )
        app.processEvents()
        assert window.status_panel.work_coords_text == "1.000, 2.000"
    finally:
        window.close()


def test_status_map_path_elides_instead_of_stretching_the_window(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    map_path = "/home/vlabe/Downloads/" + "very-long-directory-" * 25 + "surface.map"
    try:
        window.resize(800, 600)
        window.show()
        window.status_received.emit(
            MachineState(state="Idle", map=MapState(path=map_path, grid_x=3, grid_y=2))
        )
        app.processEvents()
        full = f"{map_path} · 3x2"
        assert window.status_panel.map_text == full
        assert window.status_panel.map_tooltip == full
        label = window.status_panel._map
        assert label.text() != full
        assert label.text().startswith("/home/")
        assert label.text().endswith("3x2")
        assert window.minimumSizeHint().width() < 800
    finally:
        window._skip_close_confirmation = True
        window.close()


def test_status_panel_has_no_duplicate_map_progress_bar(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        panel = window.status_panel
        assert len(panel.findChildren(QProgressBar)) == 0
        window.progress_received.emit("map", 2, 6)
        app.processEvents()
        assert panel.map_text == "проба · 2/6"
    finally:
        window.close()


def test_status_panel_shows_current_axis_feed(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        panel = window.status_panel
        now = [10.0]
        panel._clock = lambda: now[0]
        panel.update_state(MachineState(state="Run", position=(0.0, 0.0, 0.0)), homed=True)
        assert panel.feed_text == "X: —, Y: —, Z: —"
        now[0] = 10.5
        panel.update_state(MachineState(state="Run", position=(1.0, 0.0, -0.05)), homed=True)
        assert panel.feed_text == "X: 120.0, Y: 0.0, Z: 6.0"
        now[0] = 11.0
        panel.update_state(MachineState(state="Idle", position=(1.0, 0.0, -0.05)), homed=False)
        assert panel.feed_text == "—"
    finally:
        window.close()


def test_goto_work_macro_passes_the_speed_slider_feed(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.manual_panel.speed_slider.setValue(75)
        window._on_macro("goto_work")
        assert "goto_work:75" in controller.calls
    finally:
        window.close()


def test_panels_update_from_the_controller_signals(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        plan = JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT)
        window.job_loaded.emit(plan)
        app.processEvents()
        assert str(plan.line_count) in window.job_panel.lines_label.text()
        window.status_received.emit(MachineState(state="Idle"))
        app.processEvents()
        assert window.manual_panel.macro_buttons["home"].isEnabled()
        window.progress_received.emit("job", 3, 10)
        window.progress_received.emit("map", 4, 6)
        app.processEvents()
        assert window.job_panel.progress.value() == 3
        assert window.heightmap_panel.progress.value() == 4
        window.map_start_received.emit(3, 2, Border(x=0.0, y=0.0, width=20.0, height=10.0))
        window.map_point_received.emit(1, 2, 0.012)
        app.processEvents()
        assert window.heightmap_panel.table.item(0, 2).text() == "0.012"
        assert window.heightmap_panel.table.item(1, 0).text() == "—"
        window.map_ready.emit(load_map(MAPS / "candle_v3_3x2_lf.map"))
        app.processEvents()
        assert window.heightmap_panel.table.rowCount() == 2
        assert window.job_panel.use_map.isEnabled()
        window.busy_changed.emit(True)
        app.processEvents()
        assert not window.manual_panel.macro_buttons["home"].isEnabled()
    finally:
        window.close()


def test_settings_persist_port_and_grid_points(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools.cnc_sender.gui import connection_panel as panel_module

    class _Port:
        def __init__(self, device: str) -> None:
            self.device = device

    monkeypatch.setattr(panel_module.list_ports, "comports", lambda: [_Port("/dev/ttyUSB9")])
    monkeypatch.setattr(panel_module, "detect_port", lambda: None)
    first = MainWindow(FakeController(), settings=_settings(tmp_path))
    first.connection_panel.set_selection("/dev/ttyUSB9")
    first.heightmap_panel.set_grid_points(4, 5)
    first.close()
    second = MainWindow(FakeController(), settings=_settings(tmp_path))
    try:
        assert second.connection_panel.selected_port() == "/dev/ttyUSB9"
        assert second.heightmap_panel.grid_points() == (4, 5)
    finally:
        second.close()


def test_controller_errors_are_logged_and_sent_to_the_dialog(
    app: QApplication, tmp_path: Path
) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    errors: list[str] = []
    window.error_dialog = errors.append
    try:
        window.error_received.emit("boom")
        app.processEvents()
        assert errors == ["boom"]
        assert "ОШИБКА: boom" in window.log_panel.text()
    finally:
        window.close()


def test_the_status_refresh_is_gated_by_connection(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window._refresh_status()
        assert controller.refresh_calls == 0
        controller.connected = True
        window._refresh_status()
        assert controller.refresh_calls == 1
    finally:
        window.close()


def _limit_state(seq: int = 5, hits: int = 1) -> MachineState:
    alert = Alert(
        text="LIMIT_EVENT axis=X dir=+1 state=cancelled",
        source="firmware",
        line_no=None,
        seq=seq,
    )
    limit = MotionLimit(axis="X", direction=1, state="cancelled")
    return MachineState(
        state="Idle",
        alerts=(alert,),
        motion=MotionState(limit_hits=hits, limit=limit),
    )


def test_limit_hit_opens_one_modal_and_shows_the_alert(app: QApplication, tmp_path: Path) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    messages: list[str] = []
    window.alert_prompt = messages.append
    limit_payload = {
        "axis": "X",
        "direction": 1,
        "state": "cancelled",
        "code": None,
        "position": [0.0, 0.0, 0.0],
        "pins": [],
        "source": "firmware",
    }
    alert_payload = {"text": "LIMIT_EVENT axis=X dir=+1 state=cancelled", "source": "firmware"}
    try:
        window.controller.on_session_event(_session_event("limit_hit", limit_payload, seq=10))
        window.controller.on_session_event(_session_event("alert", alert_payload, seq=11))
        app.processEvents()
        assert window.limit_modal_count == 1
        assert window.limit_dialog is not None
        assert window.limit_dialog.isVisible()
        assert window.alert_modal_count == 1
        assert messages == ["LIMIT_EVENT axis=X dir=+1 state=cancelled"]
        assert "LIMIT_EVENT axis=X dir=+1 state=cancelled" in window.log_panel.text()
        first = window.limit_dialog
        window.controller.on_session_event(_session_event("limit_hit", limit_payload, seq=12))
        window.controller.on_session_event(_session_event("alert", alert_payload, seq=13))
        app.processEvents()
        assert window.limit_modal_count == 1
        assert window.limit_dialog is first
        assert window.alert_modal_count == 2
    finally:
        if window.limit_dialog is not None:
            window.limit_dialog.close()
        window.close()


def test_a_non_limit_alert_opens_its_own_modal(app: QApplication, tmp_path: Path) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    try:
        window.status_received.emit(MachineState(state="Idle"))
        app.processEvents()
        window.alert_received.emit("hello")
        app.processEvents()
        assert window.limit_modal_count == 0
        assert "ALERT: hello" in window.log_panel.text()
        assert window.alert_modal_count == 1
        dialog = window.alert_dialog
        assert dialog is not None
        assert dialog.isVisible()
        assert dialog.isModal()
        assert dialog.text() == "hello"
        dialog.accept()
        app.processEvents()
        assert window.alert_dialog is None
    finally:
        window.close()


def test_alert_ok_resumes_a_running_job(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.operation_changed.emit(JOB_LABEL)
        app.processEvents()
        window.alert_received.emit("Change tool bit to V-bit 0.1 мм, 25°")
        app.processEvents()
        dialog = window.alert_dialog
        assert dialog is not None
        dialog.accept()
        app.processEvents()
        assert controller.calls == ["resume"]
        assert window.alert_dialog is None
    finally:
        window.close()


def test_alert_ok_does_not_resume_without_a_running_job(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.alert_received.emit("hello")
        app.processEvents()
        dialog = window.alert_dialog
        assert dialog is not None
        dialog.accept()
        app.processEvents()
        assert "resume" not in controller.calls
    finally:
        window.close()


def test_alert_messages_are_merged_into_one_modal(app: QApplication, tmp_path: Path) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    try:
        window.alert_received.emit("first")
        window.alert_received.emit("second")
        app.processEvents()
        assert window.alert_modal_count == 2
        dialog = window.alert_dialog
        assert dialog is not None
        assert dialog.isVisible()
        assert dialog.isModal()
        assert dialog.text() == "first\n\nsecond"
        dialog.accept()
        app.processEvents()
        assert window.alert_dialog is None
    finally:
        window.close()


def test_pass_complete_shows_a_brief_success_modal(app: QApplication, tmp_path: Path) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    try:
        result = JobResult("completed", "pass_complete", "sha", 10, 5, 0, 5, False)
        window.job_finished.emit(result)
        app.processEvents()
        dialog = window.alert_dialog
        assert dialog is not None
        assert dialog.text() == "Проход завершён успешно. Задание остановлено."
        dialog.accept()
        app.processEvents()
        assert window.alert_dialog is None
    finally:
        window.close()


def test_job_finished_is_shown_in_a_modal(app: QApplication, tmp_path: Path) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    try:
        result = JobResult("completed", "", "sha", 10, 10, 0, 10, False)
        window.job_finished.emit(result)
        app.processEvents()
        assert window.alert_modal_count == 1
        dialog = window.alert_dialog
        assert dialog is not None
        assert dialog.isVisible()
        assert dialog.isModal()
        assert dialog.text() == "Задание завершено успешно."
        dialog.accept()
        app.processEvents()
        assert window.alert_dialog is None
    finally:
        window.close()


def test_connection_lost_shows_one_dialog_and_stays_closed_until_reconnect(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.connection_lost_received.emit("Input/output error")
        app.processEvents()
        assert window.connection_lost_modal_count == 1
        dialog = window.connection_lost_dialog
        assert dialog is not None
        assert dialog.isVisible()
        assert dialog.windowTitle() == "Связь потеряна"
        assert dialog.text() == "Связь потеряна: Input/output error"
        assert dialog.informativeText() == ""
        window.connection_lost_received.emit("Input/output error")
        app.processEvents()
        assert window.connection_lost_modal_count == 1
        assert window.connection_lost_dialog is dialog
        dialog.close()
        app.processEvents()
        assert window.connection_lost_dialog is None
        window.connection_lost_received.emit("Input/output error")
        app.processEvents()
        assert window.connection_lost_modal_count == 1
        assert window.connection_lost_dialog is None
        window.connected_received.emit()
        app.processEvents()
        window.connection_lost_received.emit("again")
        app.processEvents()
        assert window.connection_lost_modal_count == 2
        assert window.connection_lost_dialog is not None
    finally:
        if window.connection_lost_dialog is not None:
            window.connection_lost_dialog.close()
        window.close()


def test_reconnect_closes_an_open_connection_lost_dialog(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.connection_lost_received.emit("Input/output error")
        app.processEvents()
        dialog = window.connection_lost_dialog
        assert dialog is not None
        assert dialog.isVisible()
        window.connected_received.emit()
        app.processEvents()
        assert window.connection_lost_dialog is None
        assert not dialog.isVisible()
        window.connection_lost_received.emit("dropped again")
        app.processEvents()
        assert window.connection_lost_modal_count == 2
        assert window.connection_lost_dialog is not None
    finally:
        if window.connection_lost_dialog is not None:
            window.connection_lost_dialog.close()
        window.close()


def test_connection_panel_defaults_to_detected_usb_port(
    app: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools.cnc_sender.gui import connection_panel as panel_module

    class _Port:
        def __init__(self, device: str) -> None:
            self.device = device

    monkeypatch.setattr(
        panel_module.list_ports,
        "comports",
        lambda: [_Port("/dev/ttyS0"), _Port("/dev/ttyUSB0")],
    )
    monkeypatch.setattr(panel_module, "detect_port", lambda: "/dev/ttyUSB0")
    panel = panel_module.ConnectionPanel()
    assert panel.selected_port() == "/dev/ttyUSB0"


def test_connection_panel_keeps_a_connected_usb_selection(
    app: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools.cnc_sender.gui import connection_panel as panel_module

    class _Port:
        def __init__(self, device: str) -> None:
            self.device = device

    monkeypatch.setattr(
        panel_module.list_ports,
        "comports",
        lambda: [_Port("/dev/ttyS0"), _Port("/dev/ttyUSB0")],
    )
    monkeypatch.setattr(panel_module, "detect_port", lambda: "/dev/ttyUSB0")
    panel = panel_module.ConnectionPanel()
    panel.set_selection("/dev/ttyUSB0")
    panel.refresh_ports()
    assert panel.selected_port() == "/dev/ttyUSB0"
    items = {panel._port.itemText(index) for index in range(panel._port.count())}
    assert items == {"/dev/ttyUSB0"}


def test_connection_panel_shows_an_empty_field_when_no_usb_port(
    app: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools.cnc_sender.gui import connection_panel as panel_module

    class _Port:
        def __init__(self, device: str) -> None:
            self.device = device

    monkeypatch.setattr(panel_module.list_ports, "comports", lambda: [_Port("/dev/ttyS0")])
    monkeypatch.setattr(panel_module, "detect_port", lambda: None)
    panel = panel_module.ConnectionPanel()
    assert panel.selected_port() == ""
    assert panel._port.count() == 0


def test_startup_auto_connect_makes_one_attempt_when_the_port_node_exists(
    app: QApplication, tmp_path: Path
) -> None:
    from tools.cnc_sender.gui import __main__ as gui_main

    class _Recorder(FakeController):
        def __init__(self) -> None:
            super().__init__()
            self.ports: list[str] = []

        def connect(self, port: str) -> None:
            self.ports.append(port)

    port = tmp_path / "ttyUSB0"
    port.touch()
    controller = _Recorder()
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        assert gui_main.auto_connect_once(window, str(port)) is True
        assert controller.ports == [str(port)]
    finally:
        window.close()


def test_startup_auto_connect_is_skipped_when_the_port_node_is_absent(
    app: QApplication, tmp_path: Path
) -> None:
    from tools.cnc_sender.gui import __main__ as gui_main

    controller = FakeController()
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        assert gui_main.auto_connect_once(window, str(tmp_path / "ttyUSB0")) is False
        assert controller.calls == []
    finally:
        window.close()


def test_calibration_tab_routes_defaults_actions_and_save(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.status_received.emit(
            MachineState(
                state="Idle",
                settings=GrblSettings.from_lines(("$100=800.000", "$101=790.000", "$102=780.000")),
            )
        )
        app.processEvents()
        panel = window.calibration_panel
        assert panel.selected_axis() == "X"
        assert panel.current_label.text() == "800.000"
        assert panel.actual.value() == pytest.approx(284.869)
        panel.axis_buttons["Y"].setChecked(True)
        assert panel.current_label.text() == "790.000"
        assert panel.actual.value() == pytest.approx(158.406)
        panel.confirm = lambda _question: True
        panel.start_button.click()
        assert controller.calls[-1] == "calibrate:Y"
        reference = CalibrationReference(axis="Y", commanded_mm=158.406, old_steps_per_mm=800.0)
        window.calibration_ready.emit(reference)
        app.processEvents()
        panel.actual.setValue(160.0)
        app.processEvents()
        assert panel.result_label.text() == "792.030"
        panel.save_button.click()
        assert controller.calls[-1] == "save_calibration:Y:792.030:160.000"
    finally:
        window.close()


def test_modal_dialog_buttons_use_russian_labels(
    app: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QDialog

    from tools.cnc_sender.gui import dialogs

    seen: list[list[str]] = []

    def fake_exec(self: QDialog) -> int:
        seen.append([button.text() for button in self.findChildren(QPushButton)])
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    assert dialogs.ask_confirmation(None, "Вопрос?") is True
    dialogs.show_error(None, "Ошибка")
    assert seen == [["ОК", "Отмена"], ["ОК"]]


def test_modal_dialog_text_is_selectable(app: QApplication) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel

    from tools.cnc_sender.gui import dialogs

    dialog = dialogs.notice_dialog(None, "Ошибка", "Текст ошибки", detail="Подробности")
    body = "Текст ошибки\n\nПодробности"
    labels = [label for label in dialog.findChildren(QLabel) if label.text() == body]
    assert len(labels) == 1
    flags = labels[0].textInteractionFlags()
    assert flags & Qt.TextInteractionFlag.TextSelectableByMouse
    assert flags & Qt.TextInteractionFlag.TextSelectableByKeyboard


def test_a_rejected_macro_is_reported_instead_of_disappearing(
    app: QApplication, tmp_path: Path
) -> None:
    class _RefusingController(FakeController):
        def home(self) -> None:
            raise ControllerError("homing: контроллер занят")

    controller = _RefusingController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    errors: list[str] = []
    window.error_dialog = errors.append
    try:
        window.status_received.emit(MachineState(state="Idle"))
        app.processEvents()
        window.manual_panel.confirm = lambda _question: True
        window.manual_panel.macro_buttons["home"].click()
        assert errors == ["homing: контроллер занят"]
    finally:
        window.close()


def test_preflight_clears_alarm_and_unlocks_the_macro_buttons(
    app: QApplication, tmp_path: Path
) -> None:
    fake = FakeGrbl()
    fake.set_state("Alarm")
    controller = _controller(tmp_path, fake)
    window = MainWindow(controller)
    window.homing_prompt = lambda: False
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)

        def home_enabled() -> bool:
            app.processEvents()
            return window.manual_panel.macro_buttons["home"].isEnabled()

        _wait_until(home_enabled)
        assert fake.state == "Idle"
        assert "$X" in fake.written
        assert window.manual_panel.macro_buttons["home"].isEnabled()
        assert not window.manual_panel.macro_buttons["probe_z"].isEnabled()
        assert not window.manual_panel.macro_buttons["goto_work"].isEnabled()
        controller.home()
        _wait_until(lambda: controller.homed_in_session and not controller.worker.busy)

        def probe_enabled() -> bool:
            app.processEvents()
            return window.manual_panel.macro_buttons["probe_z"].isEnabled()

        _wait_until(probe_enabled)
    finally:
        window.close()


def test_window_close_cancels_blocked_probe_worker(app: QApplication, tmp_path: Path) -> None:
    fake = _BlockedProbeGrbl()
    controller = _controller(tmp_path, fake)
    window = MainWindow(controller)
    map_path = tmp_path / "blocked.map"
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        assert controller._session is not None
        controller._session.mark_position_homed()
        controller.load_job(JOBS / "heightmap_linear.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        controller.build_heightmap(2, 2, map_path)
        assert fake.armed.wait(3.0)
        _wait_until(lambda: controller.worker.busy)
        started = time.monotonic()
        window.close()
        elapsed = time.monotonic() - started
        assert elapsed < 2.0
        assert not controller.worker.alive
        assert not controller.worker.busy
        assert controller.connected is False
        assert controller.current_plan is None
        assert fake.closed
        assert not map_path.exists()
        assert window.status_panel.state_text == "—"
        assert not window.manual_panel.macro_buttons["home"].isEnabled()
        assert not window.job_panel.run_button.isEnabled()
        written = list(fake.written)
        time.sleep(0.05)
        assert fake.written == written
    finally:
        window.close()
        controller.shutdown()


def test_window_rejects_multiline_raw_commands_before_the_controller(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    errors: list[str] = []
    window.error_dialog = errors.append
    try:
        window.log_panel.command_requested.emit("G0 X1\nG1 Y2")
        app.processEvents()
        assert controller.calls == []
        assert errors
        assert "ОШИБКА:" in window.log_panel.text()
        window.log_panel.command_requested.emit("G0 X")
        app.processEvents()
        assert controller.calls == []
        assert len(errors) == 2
    finally:
        window.close()


def test_window_forwards_a_valid_single_raw_command(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        panel = window.log_panel
        panel.set_connected(True)
        panel.command_field.setCurrentText("G4 P0")
        panel.command_button.click()
        app.processEvents()
        assert controller.calls == ["command:G4 P0"]
    finally:
        window.close()


def test_window_surfaces_a_rejected_raw_command_without_a_traceback(
    app: QApplication, tmp_path: Path
) -> None:
    class _BusyController(FakeController):
        def send_command(self, text: str) -> None:
            raise ControllerError("команда: контроллер занят")

    controller = _BusyController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    errors: list[str] = []
    window.error_dialog = errors.append
    try:
        window.log_panel.command_requested.emit("G4 P0")
        app.processEvents()
        assert errors == ["команда: контроллер занят"]
        assert "ОШИБКА: команда: контроллер занят" in window.log_panel.text()
    finally:
        window.close()


def test_first_live_firmware_alert_is_shown_once(app: QApplication, tmp_path: Path) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    alert = Alert(
        text="PROBE_EVENT axis=Z dir=-1 state=blocked",
        source="firmware",
        line_no=None,
        seq=1,
    )
    messages: list[str] = []
    window.alert_prompt = messages.append
    try:
        window.controller.on_session_event(
            _session_event("alert", {"text": alert.text, "source": "firmware"}, seq=1)
        )
        app.processEvents()
        assert f"ALERT: {alert.text}" in window.log_panel.text()
        assert window.alert_modal_count == 1
        assert messages == [alert.text]
        state = MachineState(state="Idle", alerts=(alert,))
        window.status_received.emit(state)
        app.processEvents()
        assert window.alert_modal_count == 1
        assert messages.count(alert.text) == 1
    finally:
        window.close()


def test_error_is_merged_into_the_open_alert_modal(app: QApplication, tmp_path: Path) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    errors: list[str] = []
    window.error_dialog = errors.append
    try:
        window.alert_received.emit("PROBE_EVENT axis=Z dir=-1 state=stopped")
        app.processEvents()
        assert window.alert_modal_count == 1
        dialog = window.alert_dialog
        assert dialog is not None
        window.error_received.emit(
            "jog: probe guard stopped: PROBE_EVENT axis=Z dir=-1 state=stopped"
        )
        app.processEvents()
        assert errors == []
        assert window.alert_modal_count == 1
        assert window.alert_dialog is dialog
        assert "jog: probe guard stopped" in dialog.text()
    finally:
        if window.alert_dialog is not None:
            window.alert_dialog.close()
        window.close()


def test_alert_is_merged_into_the_open_error_modal(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools.cnc_sender.gui import window as window_module

    blocked: list[str] = []
    monkeypatch.setattr(
        window_module,
        "show_error",
        lambda _parent, text: blocked.append(text),
        raising=False,
    )
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    try:
        window.error_received.emit(
            "jog: probe guard stopped: PROBE_EVENT axis=Z dir=-1 state=stopped"
        )
        app.processEvents()
        assert blocked == []
        assert window.error_modal_count == 1
        dialog = window.error_dialog_box
        assert dialog is not None
        window.alert_received.emit("PROBE_EVENT axis=Z dir=-1 state=stopped")
        app.processEvents()
        assert window.alert_modal_count == 0
        assert window.error_modal_count == 1
        assert window.error_dialog_box is dialog
        assert "PROBE_EVENT axis=Z dir=-1 state=stopped" in dialog.text()
    finally:
        if window.error_dialog_box is not None:
            window.error_dialog_box.close()
        window.close()


def test_duplicate_limit_hits_do_not_stack_a_second_modal(
    app: QApplication, tmp_path: Path
) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    payload = {
        "axis": "X",
        "direction": 1,
        "state": "cancelled",
        "code": None,
        "position": [0.0, 0.0, 0.0],
        "pins": [],
        "source": "firmware",
    }
    try:
        window.controller.on_session_event(_session_event("limit_hit", payload, seq=10))
        app.processEvents()
        assert window.limit_modal_count == 1
        first = window.limit_dialog
        assert first is not None
        window.controller.on_session_event(_session_event("limit_hit", payload, seq=11))
        app.processEvents()
        assert window.limit_modal_count == 1
        assert window.limit_dialog is first
    finally:
        if window.limit_dialog is not None:
            window.limit_dialog.close()
        window.close()


def _session_event(
    event_type: str,
    payload: dict[str, object],
    *,
    seq: int = 10,
    generation: int = 1,
) -> SessionEvent:
    return SessionEvent(
        generation=generation,
        event=Event(
            seq=seq,
            ts=FIXED_TS,
            actor="sender",
            type=event_type,
            subsystem="session",
            payload=payload,
        ),
    )


def _seed_historical_journal(journal: Path) -> None:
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


def test_historical_status_alerts_and_limit_hits_show_nothing(
    app: QApplication, tmp_path: Path
) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    try:
        window.status_received.emit(MachineState(state="Idle"))
        app.processEvents()
        window.status_received.emit(_limit_state(seq=5, hits=1))
        app.processEvents()
        assert window.alert_modal_count == 0
        assert window.limit_modal_count == 0
        assert "ALERT:" not in window.log_panel.text()
    finally:
        if window.limit_dialog is not None:
            window.limit_dialog.close()
        window.close()


def test_live_firmware_alert_event_shows_one_modal(app: QApplication, tmp_path: Path) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    messages: list[str] = []
    window.alert_prompt = messages.append
    event = _session_event(
        "alert",
        {"text": "PROBE_EVENT axis=Z dir=-1 state=stopped", "source": "firmware"},
        seq=10,
    )
    try:
        window.controller.on_session_event(event)
        app.processEvents()
        assert window.alert_modal_count == 1
        assert messages == ["PROBE_EVENT axis=Z dir=-1 state=stopped"]
        assert "ALERT: PROBE_EVENT axis=Z dir=-1 state=stopped" in window.log_panel.text()
    finally:
        window.close()


def test_duplicate_live_firmware_alerts_merge_in_open_modal(
    app: QApplication, tmp_path: Path
) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    event = _session_event(
        "alert",
        {"text": "PROBE_EVENT axis=Z dir=-1 state=stopped", "source": "firmware"},
        seq=10,
    )
    try:
        window.controller.on_session_event(event)
        app.processEvents()
        first = window.alert_dialog
        assert first is not None
        window.controller.on_session_event(event)
        app.processEvents()
        assert window.alert_dialog is first
        assert first.text() == (
            "PROBE_EVENT axis=Z dir=-1 state=stopped\n\nPROBE_EVENT axis=Z dir=-1 state=stopped"
        )
    finally:
        window.close()


def test_live_limit_and_firmware_alert_show_one_limit_modal_with_alert(
    app: QApplication, tmp_path: Path
) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    messages: list[str] = []
    window.alert_prompt = messages.append
    limit_event = _session_event(
        "limit_hit",
        {
            "axis": "X",
            "direction": 1,
            "state": "cancelled",
            "code": None,
            "position": [0.0, 0.0, 0.0],
            "pins": [],
            "source": "firmware",
        },
        seq=10,
    )
    alert_event = _session_event(
        "alert",
        {"text": "LIMIT_EVENT axis=X dir=+1 state=cancelled", "source": "firmware"},
        seq=11,
    )
    try:
        window.controller.on_session_event(limit_event)
        window.controller.on_session_event(alert_event)
        app.processEvents()
        assert window.limit_modal_count == 1
        assert window.limit_dialog is not None
        assert window.limit_dialog.isVisible()
        assert messages == ["LIMIT_EVENT axis=X dir=+1 state=cancelled"]
        assert window.alert_modal_count == 1
        assert "ALERT: LIMIT_EVENT axis=X dir=+1 state=cancelled" in window.log_panel.text()
    finally:
        if window.limit_dialog is not None:
            window.limit_dialog.close()
        window.close()


def test_live_file_alert_event_is_not_shown_by_the_window(
    app: QApplication, tmp_path: Path
) -> None:
    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    event = _session_event(
        "alert",
        {"text": "file alert", "source": "file"},
        seq=10,
    )
    try:
        window.controller.on_session_event(event)
        app.processEvents()
        assert window.alert_modal_count == 0
        assert "ALERT:" not in window.log_panel.text()
    finally:
        window.close()


def test_real_chain_with_historical_journal_shows_no_modal(
    app: QApplication, tmp_path: Path
) -> None:
    _seed_historical_journal(tmp_path / "window.jsonl")
    controller = _controller(tmp_path, FakeGrbl())
    window = MainWindow(controller, settings=_settings(tmp_path))
    window.homing_prompt = lambda: False
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        app.processEvents()
        assert window.alert_modal_count == 0
        assert window.limit_modal_count == 0
        assert "ALERT:" not in window.log_panel.text()
    finally:
        window.close()


def test_matrix_historical_journal_and_repeated_status_polls_show_no_notifications(
    app: QApplication, tmp_path: Path
) -> None:
    _seed_historical_journal(tmp_path / "window.jsonl")
    controller = _controller(tmp_path, FakeGrbl())
    window = MainWindow(controller, settings=_settings(tmp_path))
    window.homing_prompt = lambda: False
    try:
        _connect_controller(app, controller)
        for _ in range(3):
            controller.refresh()
            _process_until(app, lambda: not controller.worker.busy)
        app.processEvents()
        assert window.alert_modal_count == 0
        assert window.limit_modal_count == 0
        assert "ALERT:" not in window.log_panel.text()
    finally:
        window.close()


def test_matrix_live_probe_guard_jog_shows_one_alert_and_polls_add_none(
    app: QApplication, tmp_path: Path
) -> None:
    fake = FakeGrbl()
    controller = _controller(tmp_path, fake)
    window = MainWindow(controller, settings=_settings(tmp_path))
    window.homing_prompt = lambda: False
    messages: list[str] = []
    errors: list[str] = []
    window.alert_prompt = messages.append
    window.error_dialog = errors.append
    try:
        _connect_controller(app, controller)
        fake.emit_probe_guard_next("stopped", on="$J=G91 Z-")
        controller.jog("Z", -1, 1.0, 100.0)
        _process_until(
            app,
            lambda: (
                not controller.worker.busy
                and window.alert_modal_count == 1
                and "ALERT:" in window.log_panel.text()
            ),
        )
        assert messages == ["PROBE_EVENT axis=Z dir=-1 state=stopped"]
        assert window.log_panel.text().count("ALERT:") == 1
        for _ in range(3):
            controller.refresh()
            _process_until(app, lambda: not controller.worker.busy)
        app.processEvents()
        assert window.alert_modal_count == 1
        assert messages == ["PROBE_EVENT axis=Z dir=-1 state=stopped"]
        assert window.log_panel.text().count("ALERT:") == 1
    finally:
        window.close()


def test_matrix_duplicate_live_limit_frames_keep_one_limit_modal_and_show_alert(
    app: QApplication, tmp_path: Path
) -> None:
    fake = _DuplicateLimitGrbl()
    controller = _controller(tmp_path, fake)
    window = MainWindow(controller, settings=_settings(tmp_path))
    window.homing_prompt = lambda: False
    messages: list[str] = []
    errors: list[str] = []
    window.alert_prompt = messages.append
    window.error_dialog = errors.append
    try:
        _connect_controller(app, controller)
        fake.limit_event_next("X", 1, "cancelled")
        controller.jog("X", 1, 1.0, 100.0)
        _process_until(
            app,
            lambda: not controller.worker.busy and window.limit_modal_count == 1 and bool(messages),
        )
        assert window.limit_modal_count == 1
        assert window.limit_dialog is not None
        assert window.limit_dialog.isVisible()
        first = window.limit_dialog
        expected = "LIMIT_EVENT axis=X dir=+1 state=cancelled"
        assert set(messages) == {expected}
        assert f"ALERT: {expected}" in window.log_panel.text()
        for _ in range(2):
            controller.refresh()
            _process_until(app, lambda: not controller.worker.busy)
        app.processEvents()
        assert window.limit_modal_count == 1
        assert window.limit_dialog is first
    finally:
        if window.limit_dialog is not None:
            window.limit_dialog.close()
        window.close()


def test_matrix_disconnect_and_reconnect_same_journal_replays_no_alerts(
    app: QApplication, tmp_path: Path
) -> None:
    fakes: list[FakeGrbl] = []

    def factory(journal: Path) -> Session:
        transport = FakeGrbl()
        transport.set_wco((0.0, 0.0, 0.0))
        fakes.append(transport)
        return Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: transport,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        )

    controller = SenderController(REPO_ROOT, tmp_path / "window.jsonl", session_factory=factory)
    window = MainWindow(controller, settings=_settings(tmp_path))
    window.homing_prompt = lambda: False
    messages: list[str] = []
    errors: list[str] = []
    window.alert_prompt = messages.append
    window.error_dialog = errors.append
    try:
        _connect_controller(app, controller)
        first_fake = fakes[0]
        first_fake.emit_probe_guard_next("stopped", on="$J=G91 Z-")
        controller.jog("Z", -1, 1.0, 100.0)
        _process_until(
            app,
            lambda: (
                not controller.worker.busy and window.alert_modal_count == 1 and len(messages) == 1
            ),
        )
        assert messages == ["PROBE_EVENT axis=Z dir=-1 state=stopped"]

        controller.disconnect()
        _process_until(app, lambda: not controller.connected and not controller.worker.busy)
        _connect_controller(app, controller)
        for _ in range(2):
            controller.refresh()
            _process_until(app, lambda: not controller.worker.busy)
        app.processEvents()
        assert window.alert_modal_count == 1
        assert messages == ["PROBE_EVENT axis=Z dir=-1 state=stopped"]
        assert window.log_panel.text().count("ALERT:") == 1

        second_fake = fakes[1]
        second_fake.emit_probe_guard_next("stopped", on="$J=G91 Z-")
        controller.jog("Z", -1, 1.0, 100.0)
        _process_until(app, lambda: not controller.worker.busy and len(messages) == 2)
        assert messages == [
            "PROBE_EVENT axis=Z dir=-1 state=stopped",
            "PROBE_EVENT axis=Z dir=-1 state=stopped",
        ]
        assert window.alert_modal_count == 2
        assert window.log_panel.text().count("ALERT:") == 2
    finally:
        window.close()


def test_matrix_second_fresh_window_on_same_journal_shows_no_history(
    app: QApplication, tmp_path: Path
) -> None:
    first_fake = FakeGrbl()
    first_controller = _controller(tmp_path, first_fake)
    first_window = MainWindow(first_controller, settings=_settings(tmp_path))
    first_window.homing_prompt = lambda: False
    first_messages: list[str] = []
    first_errors: list[str] = []
    first_window.alert_prompt = first_messages.append
    first_window.error_dialog = first_errors.append
    try:
        _connect_controller(app, first_controller)
        first_fake.emit_probe_guard_next("stopped", on="$J=G91 Z-")
        first_controller.jog("Z", -1, 1.0, 100.0)
        _process_until(
            app,
            lambda: not first_controller.worker.busy and len(first_messages) == 1,
        )
    finally:
        first_window.close()

    second_controller = _controller(tmp_path, FakeGrbl())
    second_window = MainWindow(second_controller, settings=_settings(tmp_path))
    second_window.homing_prompt = lambda: False
    second_messages: list[str] = []
    second_errors: list[str] = []
    second_window.alert_prompt = second_messages.append
    second_window.error_dialog = second_errors.append
    try:
        _connect_controller(app, second_controller)
        for _ in range(3):
            second_controller.refresh()
            _process_until(app, lambda: not second_controller.worker.busy)
        app.processEvents()
        assert second_window.alert_modal_count == 0
        assert second_window.limit_modal_count == 0
        assert second_messages == []
        assert "ALERT:" not in second_window.log_panel.text()
    finally:
        second_window.close()


def test_disconnect_clears_loaded_job_map_and_use_map_from_the_window(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.status_received.emit(MachineState(state="Idle"))
        plan = JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT)
        window.job_loaded.emit(plan)
        window.map_ready.emit(load_map(MAPS / "candle_v3_3x2_lf.map"))
        app.processEvents()
        job_panel = window.job_panel
        assert job_panel.run_button.isEnabled()
        assert job_panel.use_map.isEnabled()
        job_panel.use_map.setChecked(True)
        assert job_panel.use_map.isChecked()

        controller.connected = False
        window.status_received.emit(MachineState())
        app.processEvents()
        assert not job_panel.run_button.isEnabled()
        assert not job_panel.use_map.isEnabled()
        assert not job_panel.use_map.isChecked()
        assert job_panel.lines_label.isHidden()
        assert not window.heightmap_panel.probe_button.isEnabled()

        controller.connected = True
        window.status_received.emit(MachineState(state="Idle"))
        app.processEvents()
        assert not job_panel.run_button.isEnabled()
        assert not job_panel.use_map.isChecked()
        assert not window.heightmap_panel.probe_button.isEnabled()
        window.job_loaded.emit(plan)
        app.processEvents()
        assert job_panel.run_button.isEnabled()
        assert not job_panel.use_map.isEnabled()
        window.map_ready.emit(load_map(MAPS / "candle_v3_3x2_lf.map"))
        app.processEvents()
        assert job_panel.use_map.isEnabled()
        assert job_panel.use_map.isChecked()
    finally:
        window.close()


def test_confirmations_occur_once_per_required_action(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    manual_questions: list[str] = []
    heightmap_questions: list[str] = []
    window.manual_panel.confirm = lambda question: manual_questions.append(question) or True
    window.heightmap_panel.confirm = lambda question: heightmap_questions.append(question) or True
    try:
        plan = JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT)
        window.status_received.emit(MachineState(state="Idle"))
        window.job_loaded.emit(plan)
        window.heightmap_panel.save_dialog = lambda: str(tmp_path / "surface.map")
        app.processEvents()

        window.manual_panel.macro_buttons["home"].click()
        assert len(manual_questions) == 1
        window.manual_panel.macro_buttons["probe_z"].click()
        assert len(manual_questions) == 2

        window.heightmap_panel.probe_button.click()
        assert len(heightmap_questions) == 1
        assert controller.calls.count("heightmap") == 1
    finally:
        window.close()


def test_heightmap_success_modal_offers_to_save_the_map(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QDialog

    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    bodies: list[tuple[str, str]] = []
    titles: list[str] = []

    def fake_exec(self: QDialog) -> int:
        bodies.append((self.text(), self.informativeText()))
        titles.append(self.windowTitle())
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    staging = tmp_path / "staged.map"
    staging.write_bytes(b"staging")
    target = tmp_path / "saved.map"
    window._pending_probe_path = staging
    window.heightmap_panel.save_dialog = lambda: str(target)
    heightmap = load_map(MAPS / "candle_v3_3x2_lf.map")
    try:
        window.heightmap_report_received.emit(
            HeightmapReport(ok=True, heightmap=heightmap, points_done=6, points_total=6)
        )
        app.processEvents()
        assert window.heightmap_report_modal_count == 1
        assert titles == ["Карта высот"]
        assert bodies == [("Карта высот построена успешно.", "Сохранить карту высот в файл?")]
        assert target.is_file()
        assert not staging.exists()
        assert controller.calls.count(f"map:{target}") == 1
    finally:
        window.close()


def test_heightmap_failure_modal_offers_a_retry_and_suppresses_the_error_dialog(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QDialog

    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    from PySide6.QtWidgets import QStyle

    errors: list[str] = []
    window.error_dialog = errors.append
    bodies: list[tuple[str, str]] = []
    icons: list[QStyle.StandardPixmap] = []

    def fake_exec(self: QDialog) -> int:
        bodies.append((self.text(), self.informativeText()))
        icons.append(self.icon())
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    try:
        plan = JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT)
        window.status_received.emit(MachineState(state="Idle"))
        window.job_loaded.emit(plan)
        app.processEvents()
        window.heightmap_panel.confirm = lambda _question: True
        window.heightmap_panel.save_dialog = lambda: str(tmp_path / "surface.map")
        window.heightmap_panel.probe_button.click()
        assert controller.calls.count("heightmap") == 1
        grid_x, grid_y = window.heightmap_panel.grid_points()
        window.heightmap_report_received.emit(HeightmapReport(ok=False, reason="guard blocked"))
        window.error_received.emit("карта высот: guard blocked")
        app.processEvents()
        assert window.heightmap_report_modal_count == 1
        assert bodies == [("Карта высот не построена.", "Причина: guard blocked")]
        assert icons == [QStyle.StandardPixmap.SP_MessageBoxCritical]
        assert controller.calls.count("heightmap") == 2
        assert controller.heightmap_call[:2] == (grid_x, grid_y)
        assert errors == []
        assert "ОШИБКА: карта высот: guard blocked" in window.log_panel.text()
    finally:
        window.close()


def test_connected_offers_homing_modal_and_homes_when_accepted(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.connected = True
    controller.homed_in_session = False
    window = MainWindow(controller, settings=_settings(tmp_path))
    prompts: list[str] = []
    window.homing_prompt = lambda: prompts.append("prompt") or True
    try:
        window.connected_received.emit()

        def prompted() -> bool:
            app.processEvents()
            return bool(prompts)

        _wait_until(prompted)
        assert controller.calls.count("home") == 1
    finally:
        window.close()


def test_homing_offer_refusal_leaves_coordinate_controls_locked(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.connected = True
    controller.homed_in_session = False
    controller.control_gate = lambda: ControlGate(
        ready=True, home=True, goto_work=False, coordinates=False
    )
    window = MainWindow(controller, settings=_settings(tmp_path))
    prompts: list[str] = []
    window.homing_prompt = lambda: prompts.append("prompt") or False
    try:
        window.connected_received.emit()

        def prompted() -> bool:
            app.processEvents()
            return bool(prompts)

        _wait_until(prompted)
        assert "home" not in controller.calls
        window.status_received.emit(MachineState(state="Idle"))
        app.processEvents()
        assert not window.manual_panel.macro_buttons["goto_work"].isEnabled()
        assert not window.manual_panel.macro_buttons["probe_z"].isEnabled()
        assert window.manual_panel.macro_buttons["home"].isEnabled()
    finally:
        window.close()


def test_connected_does_not_offer_homing_after_it_is_already_performed(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.connected = True
    window = MainWindow(controller, settings=_settings(tmp_path))
    prompts: list[str] = []
    window.homing_prompt = lambda: prompts.append("prompt") or False
    try:
        window.connected_received.emit()
        app.processEvents()
        assert prompts == []
    finally:
        window.close()


def test_homing_modal_has_russian_buttons_and_calls_home_when_accepted(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QDialog

    controller = FakeController()
    controller.connected = True
    controller.homed_in_session = False
    window = MainWindow(controller, settings=_settings(tmp_path))
    seen: list[list[str]] = []
    texts: list[str] = []
    bodies: list[tuple[str, str]] = []

    def fake_exec(self: QDialog) -> int:
        seen.append([button.text() for button in self.findChildren(QPushButton)])
        texts.append(self.windowTitle())
        bodies.append((self.text(), self.informativeText()))
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    try:
        window._offer_homing()
        assert controller.calls.count("home") == 1
        assert seen == [["ОК", "Отмена"]]
        assert texts == ["Homing не выполнен"]
        assert bodies == [("Выполнить homing?", "")]
        assert window.homing_modal_count == 1
    finally:
        window.close()


def test_machine_reset_signal_opens_modal_notice(app: QApplication, tmp_path: Path) -> None:
    controller = FakeController()
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        seen: list[str] = []
        window.machine_reset_prompt = seen.append
        window.machine_reset_received.emit("machine reset observed")
        app.processEvents()
        assert seen == ["machine reset observed"]
        assert window.machine_reset_modal_count == 1
    finally:
        window.close()


def test_probe_z_success_modal_reports_the_workpiece_z(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QDialog

    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    bodies: list[tuple[str, str]] = []
    titles: list[str] = []

    def fake_exec(self: QDialog) -> int:
        bodies.append((self.text(), self.informativeText()))
        titles.append(self.windowTitle())
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    try:
        window.probe_report_received.emit(ProbeReport(ok=True, z_mm=-1.234))
        app.processEvents()
        assert window.probe_report_modal_count == 1
        assert titles == ["Проба Z"]
        assert bodies == [("Проба Z выполнена успешно.", "Z заготовки: -1.234 мм")]
    finally:
        window.close()


def test_probe_z_failure_modal_replaces_the_generic_error_modal(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QDialog, QStyle

    window = MainWindow(FakeController(), settings=_settings(tmp_path))
    errors: list[str] = []
    window.error_dialog = errors.append
    bodies: list[tuple[str, str]] = []
    icons: list[QStyle.StandardPixmap] = []

    def fake_exec(self: QDialog) -> int:
        bodies.append((self.text(), self.informativeText()))
        icons.append(self.icon())
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(QDialog, "exec", fake_exec)
    try:
        window.probe_report_received.emit(ProbeReport(ok=False, z_mm=None, reason="guard blocked"))
        window.error_received.emit("проба Z: guard blocked")
        app.processEvents()
        assert window.probe_report_modal_count == 1
        assert bodies == [("Проба Z не выполнена.", "Причина: guard blocked")]
        assert icons == [QStyle.StandardPixmap.SP_MessageBoxCritical]
        assert errors == []
        assert "ОШИБКА: проба Z: guard blocked" in window.log_panel.text()
    finally:
        window.close()


def test_drill_change_modal_confirms_tool_change_before_probe(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.tool_change_ready = lambda: controller.calls.append("tool_change_ready")
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.operation_changed.emit(JOB_LABEL)
        app.processEvents()
        text = "Установите сверло Ø0.8 мм и подключите Z-щуп"
        window.drill_change_received.emit(0.8, text)
        app.processEvents()
        assert window.drill_change_modal_count == 1
        dialog = window.drill_change_dialog
        assert dialog is not None
        assert dialog.isVisible()
        assert dialog.isModal()
        assert dialog.text() == text
        assert controller.calls == []
        dialog.accept()
        app.processEvents()
        assert controller.calls == ["tool_change_ready"]
        assert window.drill_change_dialog is None
    finally:
        window.close()


def test_two_stage_drill_prompts_confirm_tool_then_resume_after_probe(
    app: QApplication, tmp_path: Path
) -> None:
    controller = FakeController()
    controller.tool_change_ready = lambda: controller.calls.append("tool_change_ready")
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        window.operation_changed.emit(JOB_LABEL)
        app.processEvents()
        window.drill_change_received.emit(0.8, "Установите сверло Ø0.8 мм и подключите Z-щуп")
        app.processEvents()
        first = window.drill_change_dialog
        assert first is not None
        first.accept()
        app.processEvents()
        window.alert_received.emit("Снимите Z-щуп и нажмите ОК")
        app.processEvents()
        second = window.alert_dialog
        assert second is not None
        second.accept()
        app.processEvents()
        assert controller.calls == ["tool_change_ready", "resume"]
        assert window.drill_change_dialog is None
        assert window.alert_dialog is None
    finally:
        window.close()
