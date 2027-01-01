from __future__ import annotations

import os
from collections.abc import Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from tools.cnc_sender.gui.log_panel import LogPanel
from tools.cnc_sender.gui.manual_panel import ManualPanel

LABELS = {
    "Домой",
    "К рабочим координатам",
    "Проба Z",
    "Установить рабочие координаты",
}


@pytest.fixture(scope="module")
def app() -> Iterator[QApplication]:
    existing = QApplication.instance()
    application = existing if isinstance(existing, QApplication) else QApplication([])
    yield application


def _panel() -> ManualPanel:
    panel = ManualPanel()
    panel.set_connected(True)
    panel.set_ready(True)
    return panel


def test_the_four_macro_labels_exist(app: QApplication) -> None:
    panel = _panel()
    buttons = panel.macro_buttons
    assert not buttons["home"].icon().isNull()
    assert buttons["home"].toolTip() == "Домой"
    texts = {button.text() for key, button in buttons.items() if key != "home"}
    assert texts == LABELS - {"Домой"}


def test_the_step_slider_rounds_to_whole_millimetres(app: QApplication) -> None:
    panel = _panel()
    panel.step_slider.setValue(panel.step_slider.minimum())
    assert panel.step_value() == 1.0
    panel.step_slider.setValue(panel.step_slider.maximum())
    assert panel.step_value() == 10.0
    panel.step_slider.setValue(347)
    assert panel.step_value() == 3.0
    assert panel.step_field.text() == "3"
    panel.step_slider.setValue(350)
    assert panel.step_value() == 4.0
    assert panel.step_field.text() == "4"


def test_step_speed_and_spindle_fields_are_synchronized_with_their_sliders(
    app: QApplication,
) -> None:
    panel = _panel()
    panel.set_jog_speed_max(500.0)
    panel.set_spindle_rpm_max(12000)
    panel.step_field.setText("5")
    panel.step_field.returnPressed.emit()
    assert panel.step_value() == 5.0
    assert panel.step_slider.value() == 500
    assert panel.step_field.text() == "5"
    panel.speed_field.setText("75")
    panel.speed_field.returnPressed.emit()
    assert panel.jog_speed() == 75.0
    assert panel.speed_slider.value() == 75
    assert panel.speed_field.text() == "75"
    emitted: list[int] = []
    panel.spindle_speed_requested.connect(emitted.append)
    panel.spindle_field.setText("3000")
    panel.spindle_field.returnPressed.emit()
    assert panel.spindle_speed() == 3000
    assert panel.spindle_slider.value() == 30
    assert panel.spindle_field.text() == "3000"
    assert emitted == [3000]
    panel.spindle_slider.setValue(45)
    assert panel.spindle_field.text() == "4500"


def test_the_speed_slider_is_in_mm_per_min(app: QApplication) -> None:
    panel = _panel()
    panel.set_jog_speed_max(200.0)
    assert panel.speed_slider.maximum() == 200
    assert panel.jog_speed() == 200.0
    panel.speed_slider.setValue(75)
    assert panel.jog_speed() == 75.0


def test_the_spindle_button_toggles_blocks_spam_clicks_and_has_a_motor_icon(
    app: QApplication,
) -> None:
    panel = _panel()
    emitted: list[bool] = []
    panel.spindle_toggle_requested.connect(emitted.append)
    assert not panel.spindle_button.icon().isNull()
    assert panel.spindle_button.isCheckable()
    panel.spindle_button.click()
    assert emitted == [True]
    assert not panel.spindle_button.isEnabled()
    assert not panel.spindle_slider.isEnabled()
    assert not panel.spindle_field.isEnabled()
    panel.spindle_button.click()
    assert emitted == [True]
    panel.set_busy(True)
    panel.set_busy(False)
    assert panel.spindle_button.isEnabled()
    assert not panel.spindle_slider.isEnabled()
    assert not panel.spindle_field.isEnabled()
    assert panel._spindle_timer.isActive()
    panel._advance_spindle_icon()
    assert panel.spindle_button._icon_angle == 3.0
    panel.spindle_button.click()
    assert emitted == [True, False]
    panel.set_busy(True)
    panel.set_busy(False)
    assert panel.spindle_button.isEnabled()
    assert panel.spindle_slider.isEnabled()
    assert panel.spindle_field.isEnabled()
    assert not panel._spindle_timer.isActive()
    assert panel.spindle_button._icon_angle == 0.0


def test_the_spindle_slider_emits_hundreds_of_rpm(app: QApplication) -> None:
    panel = _panel()
    panel.set_spindle_rpm_max(12000)
    emitted: list[int] = []
    panel.spindle_speed_requested.connect(emitted.append)
    assert panel.spindle_slider.maximum() == 120
    assert panel.spindle_speed() == 6000
    assert panel.spindle_field.text() == "6000"
    panel.spindle_slider.setValue(30)
    assert panel.spindle_speed() == 3000
    assert panel.spindle_field.text() == "3000"
    assert emitted == [3000]


def test_the_default_speed_is_200_mm_per_min(app: QApplication) -> None:
    panel = ManualPanel()
    assert panel.jog_speed() == 200.0
    panel.set_jog_speed_max(1000.0)
    assert panel.jog_speed() == 200.0
    panel.set_jog_speed_max(150.0)
    assert panel.jog_speed() == 150.0


def test_each_jog_button_emits_axis_direction_and_the_selected_step(app: QApplication) -> None:
    panel = _panel()
    panel.step_slider.setValue(panel.step_slider.maximum() // 2)
    step = panel.step_value()
    emitted: list[tuple[str, int, float]] = []
    panel.jog_requested.connect(
        lambda axis, direction, value: emitted.append((axis, direction, value))
    )
    for button in panel.jog_buttons.values():
        button.click()
    axes = [("X", -1), ("X", 1), ("Y", -1), ("Y", 1), ("Z", -1), ("Z", 1)]
    assert set(emitted) == {(axis, direction, step) for axis, direction in axes}


def test_the_stop_button_emits_the_cancel_request(app: QApplication) -> None:
    panel = _panel()
    calls: list[bool] = []
    panel.jog_cancel_requested.connect(lambda: calls.append(True))
    panel.stop_button.click()
    assert calls == [True]


def test_a_macro_requires_confirmation_where_configured(app: QApplication) -> None:
    panel = _panel()
    emitted: list[str] = []
    panel.macro_requested.connect(emitted.append)
    answers = iter([False, True])
    panel.confirm = lambda _question: next(answers)
    panel.macro_buttons["home"].click()
    assert emitted == []
    panel.macro_buttons["home"].click()
    assert emitted == ["home"]
    panel.macro_buttons["goto_work"].click()
    assert emitted == ["home", "goto_work"]


def test_the_command_field_emits_and_keeps_history(app: QApplication) -> None:
    panel = LogPanel()
    panel.set_connected(True)
    emitted: list[str] = []
    panel.command_requested.connect(emitted.append)
    panel.command_field.setCurrentText("G4 P0")
    panel.command_button.click()
    assert emitted == ["G4 P0"]
    assert panel.command_field.findText("G4 P0") >= 0


def test_busy_disables_controls_but_keeps_stop_available(app: QApplication) -> None:
    panel = _panel()
    panel.set_busy(True)
    assert not panel.macro_buttons["home"].isEnabled()
    assert not panel.jog_buttons[("X", 1)].isEnabled()
    assert panel.stop_button.isEnabled()


def test_motion_controls_require_ready_and_keep_stop_available(app: QApplication) -> None:
    panel = ManualPanel()
    panel.set_connected(True)
    emitted: list[str] = []
    asked: list[str] = []
    panel.macro_requested.connect(emitted.append)
    panel.confirm = lambda question: asked.append(question) or True
    assert not panel.macro_buttons["probe_z"].isEnabled()
    assert not panel.jog_buttons[("X", 1)].isEnabled()
    assert not panel.continuous_checkbox.isEnabled()
    assert panel.stop_button.isEnabled()
    panel._on_macro("home")
    panel.macro_buttons["probe_z"].click()
    panel.jog_buttons[("X", 1)].click()
    assert asked == []
    assert emitted == []

    panel.set_ready(True, home_ready=False, goto_work_ready=False)
    assert not panel.macro_buttons["home"].isEnabled()
    assert not panel.macro_buttons["goto_work"].isEnabled()
    assert panel.macro_buttons["probe_z"].isEnabled()
    assert panel.jog_buttons[("X", 1)].isEnabled()
    assert panel.continuous_checkbox.isEnabled()
    panel._on_macro("home")
    assert asked == []
    panel._on_macro("probe_z")
    assert asked == ["Щупы подключены?"]
    panel.set_busy(True)
    assert not panel.macro_buttons["probe_z"].isEnabled()
    assert not panel.jog_buttons[("X", 1)].isEnabled()
    assert not panel.continuous_checkbox.isEnabled()
    assert panel.stop_button.isEnabled()
    panel.set_busy(False)
    panel.set_connected(False)
    assert not panel.stop_button.isEnabled()


def test_confirmation_policy_only_asks_for_home_and_probe_z(app: QApplication) -> None:
    panel = _panel()
    asked: list[str] = []
    panel.confirm = lambda question: asked.append(question) or False
    emitted: list[str] = []
    panel.macro_requested.connect(emitted.append)
    for key in ("goto_work", "set_work_zero"):
        panel.macro_buttons[key].click()
    assert asked == []
    assert emitted == ["goto_work", "set_work_zero"]
    for key in ("home", "probe_z"):
        panel.macro_buttons[key].click()
    assert len(asked) == 2
    assert emitted == ["goto_work", "set_work_zero"]


def test_multiline_raw_input_is_rejected_without_emitting(app: QApplication) -> None:
    panel = LogPanel()
    panel.set_connected(True)
    emitted: list[str] = []
    panel.command_requested.connect(emitted.append)
    panel.command_field.setCurrentText("G0 X1\nG1 Y2")
    panel.command_button.click()
    assert emitted == []
    assert "ОШИБКА" in panel.text()
    assert panel.command_field.findText("G0 X1\nG1 Y2") == -1


def test_coordinate_macros_require_coordinate_ready(app: QApplication) -> None:
    panel = _panel()
    panel.set_ready(True, home_ready=True, goto_work_ready=False, coordinate_ready=False)
    assert panel.macro_buttons["home"].isEnabled()
    for key in ("goto_work", "probe_z", "set_work_zero"):
        assert not panel.macro_buttons[key].isEnabled()
    assert all(button.isEnabled() for button in panel.jog_buttons.values())
    panel.set_ready(True, home_ready=True, goto_work_ready=True, coordinate_ready=True)
    assert all(button.isEnabled() for button in panel.macro_buttons.values())


def test_the_spindle_display_follows_the_machine_running_state(app: QApplication) -> None:
    panel = _panel()
    panel.set_spindle_rpm_max(12000)
    assert not panel.spindle_button.isChecked()
    panel.set_spindle_rpm(6000)
    assert panel.spindle_button.isChecked()
    assert panel.spindle_slider.value() == 60
    assert panel.spindle_field.text() == "6000"
    assert not panel.spindle_slider.isEnabled()
    assert panel._spindle_timer.isActive()
    panel.set_busy(True)
    assert panel._spindle_timer.isActive()
    panel.set_spindle_rpm(0)
    assert not panel.spindle_button.isChecked()
    assert not panel._spindle_timer.isActive()


def test_pending_spindle_command_reconciles_with_observed_machine_state(
    app: QApplication,
) -> None:
    panel = _panel()
    panel.set_spindle_rpm_max(12000)
    panel.spindle_slider.setValue(30)
    emitted: list[bool] = []
    panel.spindle_toggle_requested.connect(emitted.append)
    panel.spindle_button.click()
    assert emitted == [True]
    panel.set_spindle_rpm(3000)
    assert panel.spindle_button.isChecked()
    panel.set_busy(True)
    panel.set_busy(False)
    assert panel.spindle_button.isChecked()
    assert panel._spindle_timer.isActive()
