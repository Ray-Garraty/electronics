"""Integration tests: every GUI button drives the controller entry point.

The controller is an autospecced ``SenderController`` so each call is recorded
and must match the real method signature; the window wiring is exercised end to
end (button -> panel signal -> MainWindow slot -> controller call). Widgets are
never inspected visually (plan 007 D-11).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import call, create_autospec

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from tools.cnc_sender.calibration import CalibrationReference
from tools.cnc_sender.gui.controller import ControlGate, SenderController
from tools.cnc_sender.gui.window import MainWindow
from tools.cnc_sender.job import JobPlan
from tools.cnc_sender.mapfile import load_map
from tools.cnc_sender.state import JobState, MachineState

REPO_ROOT = Path(__file__).parents[2]
JOBS = Path(__file__).parent / "fixtures" / "jobs"
MAPS = Path(__file__).parent / "fixtures" / "maps"
MAP_FIXTURE = MAPS / "candle_v3_3x2_lf.map"

Gui = tuple[Any, MainWindow]


@pytest.fixture(scope="module")
def app() -> Iterator[QApplication]:
    existing = QApplication.instance()
    application = existing if isinstance(existing, QApplication) else QApplication([])
    yield application


def _settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def gui(app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Gui]:
    from tools.cnc_sender.gui import connection_panel as panel_module

    class _Port:
        def __init__(self, device: str) -> None:
            self.device = device

    monkeypatch.setattr(panel_module.list_ports, "comports", lambda: [_Port("/dev/ttyUSB0")])
    monkeypatch.setattr(panel_module, "detect_port", lambda: "/dev/ttyUSB0")
    controller = create_autospec(SenderController, instance=True)
    controller.connected = False
    controller.homed_in_session = True
    controller.jog_feed_limits.return_value = (200.0, 200.0)
    controller.spindle_rpm_limit.return_value = 12000
    controller.calibration_defaults.return_value = {
        "X": 284.869,
        "Y": 158.406,
        "Z": 39.491,
    }
    controller.control_gate.return_value = ControlGate(
        ready=True, home=True, goto_work=True, coordinates=True
    )
    window = MainWindow(controller, settings=_settings(tmp_path))
    try:
        yield controller, window
    finally:
        window.close()


def _activate(controller: Any, window: MainWindow) -> None:
    controller.connected = True
    window.status_received.emit(MachineState(state="Idle"))
    window.busy_changed.emit(False)
    QApplication.processEvents()


def test_connect_button_passes_the_selected_port(gui: Gui) -> None:
    controller, window = gui
    panel = window.connection_panel
    panel.set_selection("/dev/ttyUSB0")
    panel._toggle.click()
    assert controller.connect.call_args == call("/dev/ttyUSB0")


def test_disconnect_button_calls_the_controller(gui: Gui) -> None:
    controller, window = gui
    _activate(controller, window)
    panel = window.connection_panel
    panel._toggle.click()
    assert controller.disconnect.called


def test_refresh_ports_button_keeps_the_current_selection(
    gui: Gui, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tools.cnc_sender.gui import connection_panel as panel_module

    class _Port:
        def __init__(self, device: str) -> None:
            self.device = device

    monkeypatch.setattr(panel_module.list_ports, "comports", lambda: [_Port("/dev/ttyUSB0")])
    monkeypatch.setattr(panel_module, "detect_port", lambda: "/dev/ttyUSB0")
    _controller, window = gui
    panel = window.connection_panel
    panel.set_selection("/dev/ttyUSB0")
    panel._refresh.click()
    assert panel.selected_port() == "/dev/ttyUSB0"


def test_the_four_plain_macro_buttons_call_their_controller_method(gui: Gui) -> None:
    controller, window = gui
    _activate(controller, window)
    window.manual_panel.confirm = lambda _question: True
    buttons = window.manual_panel.macro_buttons
    buttons["home"].click()
    buttons["goto_work"].click()
    buttons["probe_z"].click()
    buttons["set_work_zero"].click()
    assert controller.home.called
    assert controller.goto_work.called
    assert controller.probe_z.called
    assert controller.set_work_zero.called


def test_heightmap_create_button_requests_a_probe_with_the_panel_grid(
    gui: Gui, tmp_path: Path
) -> None:
    controller, window = gui
    _activate(controller, window)
    plan = JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT)
    window.job_loaded.emit(plan)
    heightmap = window.heightmap_panel
    heightmap.confirm = lambda _question: True
    heightmap.set_grid_points(4, 3)
    save_calls: list[bool] = []
    heightmap.save_dialog = lambda: save_calls.append(True) or str(tmp_path / "surface.map")
    heightmap.probe_button.click()
    assert heightmap.probe_button.text() == "Создать"
    assert save_calls == []
    args, kwargs = controller.build_heightmap.call_args
    assert args[:2] == (4, 3)
    assert args[2].name.startswith("pcb-sender-heightmap-")
    assert args[2].suffix == ".map"
    assert kwargs == {"publish": False, "retract_mm": 2}
    heightmap.retract_mm.setValue(7)
    heightmap.probe_button.click()
    _args, kwargs = controller.build_heightmap.call_args
    assert kwargs == {"publish": False, "retract_mm": 7}


def test_each_jog_arrow_calls_jog_with_axis_direction_and_step(gui: Gui) -> None:
    controller, window = gui
    _activate(controller, window)
    panel = window.manual_panel
    panel.step_slider.setValue(panel.step_slider.maximum() * 3 // 4)
    panel.speed_slider.setValue(75)
    step = panel.step_value()
    feed = 75.0
    for button in panel.jog_buttons.values():
        button.click()
    expected = {
        (axis, direction, step, feed)
        for axis, direction in (("X", -1), ("X", 1), ("Y", -1), ("Y", 1), ("Z", -1), ("Z", 1))
    }
    assert {args for args, _kwargs in controller.jog.call_args_list} == expected


def test_spindle_slider_sends_the_selected_rpm_to_the_controller(gui: Gui) -> None:
    controller, window = gui
    _activate(controller, window)
    panel = window.manual_panel
    assert panel.spindle_slider.maximum() == 120
    panel.spindle_slider.setValue(30)
    assert controller.set_spindle_speed.call_args == call(3000)


def test_spindle_button_starts_with_selected_rpm_and_stops(gui: Gui) -> None:
    controller, window = gui
    _activate(controller, window)
    panel = window.manual_panel
    panel.spindle_slider.setValue(30)
    panel.spindle_button.click()
    assert controller.start_spindle.call_args == call(3000)
    assert not panel.spindle_button.isEnabled()
    window.busy_changed.emit(True)
    window.busy_changed.emit(False)
    assert panel.spindle_button.isEnabled()
    assert not panel.spindle_slider.isEnabled()
    panel.spindle_button.click()
    assert controller.stop_spindle.called
    window.busy_changed.emit(True)
    window.busy_changed.emit(False)
    assert panel.spindle_slider.isEnabled()


def test_z_up_jog_uses_the_slider_speed_without_the_downward_z_cap(gui: Gui) -> None:
    controller, window = gui
    _activate(controller, window)
    controller.jog_feed_limits.return_value = (500.0, 100.0)
    window.manual_panel.set_jog_speed_max(500.0)
    window.manual_panel.speed_slider.setValue(300)
    window._on_jog("Z", 1, 1.0)
    window._on_jog("Z", -1, 1.0)
    window._on_jog("X", 1, 1.0)
    assert controller.jog.call_args_list == [
        call("Z", 1, 1.0, 300.0),
        call("Z", -1, 1.0, 100.0),
        call("X", 1, 1.0, 300.0),
    ]


def test_stop_button_calls_emergency_stop(gui: Gui) -> None:
    controller, window = gui
    _activate(controller, window)
    window.manual_panel.stop_button.click()
    assert controller.emergency_stop.called


def test_command_send_button_calls_send_command(gui: Gui) -> None:
    controller, window = gui
    _activate(controller, window)
    panel = window.log_panel
    panel.command_field.setCurrentText("G0 X5")
    panel.command_button.click()
    assert controller.send_command.call_args == call("G0 X5")


def test_job_load_start_and_run_controls_call_the_controller(gui: Gui, tmp_path: Path) -> None:
    controller, window = gui
    _activate(controller, window)
    panel = window.job_panel
    nc = tmp_path / "boards" / "demo" / "gcode" / "runner.nc"
    nc.parent.mkdir(parents=True)
    (nc.parents[1] / "board.yaml").write_text("machine: test\n", encoding="utf-8")
    nc.write_bytes((JOBS / "runner.nc").read_bytes())
    panel.repo_root = tmp_path
    panel.refresh_sources()
    panel.file_combo.setCurrentIndex(panel.file_combo.findData(str(nc)))
    assert controller.load_job.call_args == call(nc)

    plan = JobPlan.from_path(nc, repo_root=REPO_ROOT)
    window.job_loaded.emit(plan)
    window.map_ready.emit(load_map(MAP_FIXTURE))
    panel.use_map.setChecked(True)
    panel.run_button.click()
    assert controller.start_job.call_args == call(use_map=True)

    panel.update_job(JobState(status="running", line_count=7, lines_sent=2))
    panel.pause_button.click()
    panel.update_job(JobState(status="paused", line_count=7, lines_sent=2))
    panel.pause_button.click()
    panel.update_job(JobState(status="running", line_count=7, lines_sent=4))
    panel.run_button.click()
    assert controller.pause_job.called
    assert controller.resume_job.called
    assert controller.stop_job.called


def test_heightmap_save_probe_and_load_buttons(gui: Gui, tmp_path: Path) -> None:
    controller, window = gui
    _activate(controller, window)
    plan = JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT)
    window.job_loaded.emit(plan)
    panel = window.heightmap_panel

    chosen = tmp_path / "chosen.map"
    panel.save_dialog = lambda: str(chosen)
    panel.choose_path.click()
    assert panel.map_path.text() == str(chosen)

    panel.confirm = lambda _question: True
    panel.set_grid_points(5, 2)
    probe_target = tmp_path / "probe.map"
    panel.map_path.setText("")
    panel.save_dialog = lambda: str(probe_target)
    panel.probe_button.click()
    args, kwargs = controller.build_heightmap.call_args
    assert args[:2] == (5, 2)
    assert args[2] != probe_target
    assert kwargs == {"publish": False, "retract_mm": 2}
    assert not probe_target.exists()

    panel.open_dialog = lambda: str(MAP_FIXTURE)
    panel.load_button.click()
    assert controller.load_map_file.call_args == call(MAP_FIXTURE)


def test_calibration_start_and_save_buttons_call_the_controller(gui: Gui) -> None:
    controller, window = gui
    _activate(controller, window)
    panel = window.calibration_panel
    panel.confirm = lambda _question: True
    panel.axis_buttons["Z"].setChecked(True)
    panel.start_button.click()
    assert controller.calibrate.call_args == call("Z")

    reference = CalibrationReference(axis="Z", commanded_mm=39.491, old_steps_per_mm=800.0)
    window.calibration_ready.emit(reference)
    QApplication.processEvents()
    panel.actual.setValue(40.0)
    QApplication.processEvents()
    panel.save_button.click()
    assert controller.save_calibration.call_args == call(
        "Z", pytest.approx(800.0 * 39.491 / 40.0), 40.0
    )


def test_calibration_controls_are_disabled_in_hold_alarm_and_gap(
    gui: Gui, app: QApplication
) -> None:
    controller, window = gui
    panel = window.calibration_panel
    for state in (
        MachineState(state="Hold"),
        MachineState(state="Alarm"),
        MachineState(state="Idle", gap_pending=True),
    ):
        controller.connected = True
        controller.control_gate.return_value = ControlGate()
        window.status_received.emit(state)
        app.processEvents()
        assert not panel.start_button.isEnabled()
        assert not panel.save_button.isEnabled()
    controller.connected = True
    controller.control_gate.return_value = ControlGate(
        ready=True, home=True, goto_work=True, coordinates=True
    )
    window.status_received.emit(MachineState(state="Idle"))
    app.processEvents()
    assert panel.start_button.isEnabled()
    reference = CalibrationReference(axis="X", commanded_mm=284.869, old_steps_per_mm=800.0)
    window.calibration_ready.emit(reference)
    app.processEvents()
    assert panel.save_button.isEnabled()


def test_running_spindle_from_a_job_is_shown_everywhere(gui: Gui) -> None:
    controller, window = gui
    _activate(controller, window)
    panel = window.manual_panel
    window.status_received.emit(MachineState(state="Run", spindle_rpm=6000.0))
    QApplication.processEvents()
    assert window.status_panel.spindle_text == "6000"
    assert panel.spindle_button.isChecked()
    assert panel._spindle_timer.isActive()
    window.busy_changed.emit(True)
    QApplication.processEvents()
    assert panel._spindle_timer.isActive()
    window.status_received.emit(MachineState(state="Idle", spindle_rpm=0.0))
    QApplication.processEvents()
    assert window.status_panel.spindle_text == "0"
    assert not panel.spindle_button.isChecked()
    assert not panel._spindle_timer.isActive()
