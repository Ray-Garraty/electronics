"""Manual controls: five macros and the Candle-style jog cross."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.gui.dialogs import ask_confirmation
from tools.cnc_sender.motion import JOG_STEPS

DEFAULT_JOG_SPEED = 200

_CONFIRM = {
    "home": "Запустить процедуру homing?",
    "probe_z": 'Подключите щупы к заготовке и инструменту и нажмите "ОК"',
}
_MACROS = (
    ("home", "Домой"),
    ("goto_work", "К рабочим координатам"),
    ("probe_z", "Проба Z"),
    ("set_work_zero", "Установить рабочие координаты"),
    ("heightmap", "Карта высот"),
)

_SLIDER_STYLE = """
QSlider::groove:horizontal {
    height: 8px;
    background: #d6d6d6;
    border-radius: 4px;
}
QSlider::sub-page:horizontal {
    background: #3d8ec9;
    border-radius: 4px;
}
QSlider::handle:horizontal {
    width: 24px;
    margin: -8px 0;
    border-radius: 12px;
    background: #3d8ec9;
}
"""


class ManualPanel(QWidget):
    macro_requested = Signal(str)
    jog_requested = Signal(str, int, float)
    jog_cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.confirm: Callable[[str], bool] | None = None
        self._connected = False
        self._busy = False
        self._ready = False
        self._home_ready = False
        self._goto_work_ready = False
        self._coordinate_ready = False
        self._macro_buttons: dict[str, QPushButton] = {}
        self.jog_buttons: dict[tuple[str, int], QPushButton] = {}
        self._outer = QVBoxLayout(self)
        self._build_macros()
        self._build_jog()
        self._apply_state()

    def _build_macros(self) -> None:
        group = QGroupBox()
        grid = QGridLayout(group)
        for index, (key, label) in enumerate(_MACROS):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, name=key: self._on_macro(name))
            self._macro_buttons[key] = button
            grid.addWidget(button, index // 2, index % 2)
        self._outer.addWidget(group)

    def _build_jog(self) -> None:
        group = QGroupBox()
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        self._jog_button(grid, "↑", "Y", 1, 0, 1)
        self._jog_button(grid, "←", "X", -1, 1, 0)
        stop = QPushButton("■")
        stop.setFixedSize(48, 48)
        stop.setToolTip("Остановить движение")
        stop.clicked.connect(self.jog_cancel_requested.emit)
        self.stop_button = stop
        grid.addWidget(stop, 1, 1)
        self._jog_button(grid, "→", "X", 1, 1, 2)
        self._jog_button(grid, "↓", "Y", -1, 2, 1)
        self._jog_button(grid, "Z+", "Z", 1, 0, 3)
        self._jog_button(grid, "Z-", "Z", -1, 2, 3)
        self.step_slider = QSlider(Qt.Orientation.Horizontal)
        self.step_slider.setRange(0, len(JOG_STEPS) - 1)
        self.step_slider.setValue(2)
        self.step_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.step_slider.setTickInterval(1)
        self.step_slider.setSingleStep(1)
        self.step_slider.setPageStep(1)
        self.step_slider.setStyleSheet(_SLIDER_STYLE)
        self.step_slider.setMinimumHeight(28)
        self.step_label = QLabel()
        self.step_slider.valueChanged.connect(self._update_step_label)
        self._update_step_label(self.step_slider.value())
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(1, DEFAULT_JOG_SPEED)
        self.speed_slider.setValue(DEFAULT_JOG_SPEED)
        self.speed_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.speed_slider.setTickInterval(10)
        self.speed_slider.setStyleSheet(_SLIDER_STYLE)
        self.speed_slider.setMinimumHeight(28)
        self.speed_label = QLabel()
        self.speed_slider.valueChanged.connect(self._update_speed_label)
        self._update_speed_label(self.speed_slider.value())
        controls = QVBoxLayout()
        self.continuous_checkbox = QCheckBox("К концевику")
        self.continuous_checkbox.setToolTip("Непрерывное движение к концевику с заданной скоростью")
        self.continuous_checkbox.toggled.connect(self.step_slider.setDisabled)
        step_col = QVBoxLayout()
        step_title = QLabel("Шаг, мм")
        step_title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        step_row = QHBoxLayout()
        step_row.addWidget(self.step_slider, 1)
        step_row.addWidget(self.step_label)
        step_col.addWidget(step_title)
        step_col.addLayout(step_row)
        speed_col = QVBoxLayout()
        speed_title = QLabel("Скорость, мм/мин")
        speed_title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        speed_row = QHBoxLayout()
        speed_row.addWidget(self.speed_slider, 1)
        speed_row.addWidget(self.speed_label)
        speed_col.addWidget(speed_title)
        speed_col.addLayout(speed_row)
        controls.addWidget(self.continuous_checkbox)
        controls.addLayout(step_col)
        controls.addLayout(speed_col)
        body = QHBoxLayout()
        body.addLayout(grid)
        body.addSpacing(16)
        body.addLayout(controls, 1)
        outer = QVBoxLayout(group)
        outer.addLayout(body)
        self._outer.addWidget(group)

    def _jog_button(
        self, grid: QGridLayout, text: str, axis: str, direction: int, row: int, column: int
    ) -> None:
        button = QPushButton(text)
        button.setFixedSize(48, 48)
        button.setToolTip(f"{axis}{'+' if direction > 0 else '-'}")
        button.clicked.connect(lambda: self.jog_requested.emit(axis, direction, self.step_value()))
        self.jog_buttons[(axis, direction)] = button
        grid.addWidget(button, row, column)

    @property
    def macro_buttons(self) -> dict[str, QPushButton]:
        return dict(self._macro_buttons)

    def step_value(self) -> float:
        return JOG_STEPS[self.step_slider.value()]

    def continuous_to_limit(self) -> bool:
        return self.continuous_checkbox.isChecked()

    def jog_speed(self) -> float:
        return float(self.speed_slider.value())

    def set_jog_speed_max(self, max_feed: float) -> None:
        maximum = max(1, round(max_feed))
        current = self.speed_slider.value()
        self.speed_slider.setRange(1, maximum)
        self.speed_slider.setValue(min(current, maximum))

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._apply_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._apply_state()

    def set_ready(
        self,
        ready: bool,
        *,
        home_ready: bool | None = None,
        goto_work_ready: bool | None = None,
        coordinate_ready: bool | None = None,
    ) -> None:
        self._ready = ready
        self._home_ready = ready if home_ready is None else home_ready
        self._goto_work_ready = ready if goto_work_ready is None else goto_work_ready
        self._coordinate_ready = ready if coordinate_ready is None else coordinate_ready
        self._apply_state()

    def _apply_state(self) -> None:
        base = self._connected and not self._busy
        enabled = base and self._ready
        for key, button in self._macro_buttons.items():
            allowed = enabled
            if key == "home":
                allowed = enabled and self._home_ready
            elif key == "goto_work":
                allowed = enabled and self._goto_work_ready
            elif key in {"probe_z", "set_work_zero", "heightmap"}:
                allowed = enabled and self._coordinate_ready
            button.setEnabled(allowed)
        for button in self.jog_buttons.values():
            button.setEnabled(enabled)
        self.continuous_checkbox.setEnabled(enabled)
        self.stop_button.setEnabled(self._connected)

    def _update_step_label(self, index: int) -> None:
        self.step_label.setText(f"{JOG_STEPS[index]:g}")

    def _update_speed_label(self, speed: int) -> None:
        self.speed_label.setText(f"{speed}")

    def _on_macro(self, key: str) -> None:
        button = self._macro_buttons.get(key)
        if button is not None and not button.isEnabled():
            return
        question = _CONFIRM.get(key)
        if question is not None and not self._ask(question):
            return
        self.macro_requested.emit(key)

    def _ask(self, question: str) -> bool:
        if self.confirm is not None:
            return self.confirm(question)
        return ask_confirmation(self, question)


__all__ = ["ManualPanel"]
