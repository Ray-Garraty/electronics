from __future__ import annotations

import os
from collections.abc import Iterator

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from tools.cnc_sender.gui.log_panel import LogPanel
from tools.cnc_sender.gui.manual_panel import ManualPanel
from tools.cnc_sender.motion import JOG_STEPS

LABELS = {
    "Домой",
    "К рабочим координатам",
    "Проба Z",
    "Установить рабочие координаты",
    "Карта высот",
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


def test_the_five_macro_labels_exist(app: QApplication) -> None:
    panel = _panel()
    texts = {button.text() for button in panel.macro_buttons.values()}
    assert texts == LABELS


def test_the_slider_exposes_exactly_the_four_jog_steps(app: QApplication) -> None:
    panel = _panel()
    seen = []
    for index in range(len(JOG_STEPS)):
        panel.step_slider.setValue(index)
        seen.append(panel.step_value())
    assert tuple(seen) == JOG_STEPS


def test_the_speed_slider_is_in_mm_per_min(app: QApplication) -> None:
    panel = _panel()
    panel.set_jog_speed_max(200.0)
    assert panel.speed_slider.maximum() == 200
    assert panel.jog_speed() == 200.0
    panel.speed_slider.setValue(75)
    assert panel.jog_speed() == 75.0


def test_the_default_speed_is_200_mm_per_min(app: QApplication) -> None:
    panel = ManualPanel()
    assert panel.jog_speed() == 200.0
    panel.set_jog_speed_max(1000.0)
    assert panel.jog_speed() == 200.0
    panel.set_jog_speed_max(150.0)
    assert panel.jog_speed() == 150.0


def test_each_jog_button_emits_axis_direction_and_the_selected_step(app: QApplication) -> None:
    panel = _panel()
    panel.step_slider.setValue(2)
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
    assert asked == ['Подключите щупы к заготовке и инструменту и нажмите "ОК"']
    panel.set_busy(True)
    assert not panel.macro_buttons["probe_z"].isEnabled()
    assert not panel.jog_buttons[("X", 1)].isEnabled()
    assert not panel.continuous_checkbox.isEnabled()
    assert panel.stop_button.isEnabled()
    panel.set_busy(False)
    panel.set_connected(False)
    assert not panel.stop_button.isEnabled()


def test_confirmation_policy_asks_once_and_leaves_heightmap_to_its_panel(
    app: QApplication,
) -> None:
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
    panel.macro_buttons["heightmap"].click()
    assert len(asked) == 2
    assert emitted == ["goto_work", "set_work_zero", "heightmap"]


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
    for key in ("goto_work", "probe_z", "set_work_zero", "heightmap"):
        assert not panel.macro_buttons[key].isEnabled()
    assert all(button.isEnabled() for button in panel.jog_buttons.values())
    panel.set_ready(True, home_ready=True, goto_work_ready=True, coordinate_ready=True)
    assert all(button.isEnabled() for button in panel.macro_buttons.values())
