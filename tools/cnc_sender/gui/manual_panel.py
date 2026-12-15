"""Manual controls: six macros, the Candle-style jog cross and a command field."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.motion import JOG_STEPS

_CONFIRM = {
    "home": "Запустить процедуру homing?",
    "probe_z": "Опустить инструмент до касания поверхности и установить Z0?",
    "heightmap": "Запустить построение карты высот по загруженному NC-файлу?",
}
_MACROS = (
    ("home", "Домой"),
    ("goto_work", "К рабочим координатам"),
    ("probe_z", "Проба Z"),
    ("set_work_zero", "Установить рабочие координаты"),
    ("raise_z", "Поднять Z"),
    ("heightmap", "Карта высот"),
)


class ManualPanel(QWidget):
    macro_requested = Signal(str)
    jog_requested = Signal(str, int, float)
    jog_cancel_requested = Signal()
    command_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.confirm: Callable[[str], bool] | None = None
        self._connected = False
        self._busy = False
        self._macro_buttons: dict[str, QPushButton] = {}
        self.jog_buttons: dict[tuple[str, int], QPushButton] = {}
        self._outer = QVBoxLayout(self)
        self._build_macros()
        self._build_jog()
        self._build_command()
        self._apply_state()

    def _build_macros(self) -> None:
        group = QGroupBox("Макросы")
        grid = QGridLayout(group)
        for index, (key, label) in enumerate(_MACROS):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, name=key: self._on_macro(name))
            self._macro_buttons[key] = button
            grid.addWidget(button, index // 2, index % 2)
        self._outer.addWidget(group)

    def _build_jog(self) -> None:
        group = QGroupBox("Jog")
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
        self._jog_button(grid, "Z-", "Z", -1, 1, 3)
        self.step_slider = QSlider(Qt.Orientation.Horizontal)
        self.step_slider.setRange(0, len(JOG_STEPS) - 1)
        self.step_slider.setValue(2)
        self.step_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.step_slider.setTickInterval(1)
        self.step_label = QLabel()
        self.step_slider.valueChanged.connect(self._update_step_label)
        self._update_step_label(self.step_slider.value())
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(1, 1)
        self.speed_slider.setValue(1)
        self.speed_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.speed_slider.setTickInterval(10)
        self.speed_label = QLabel()
        self.speed_slider.valueChanged.connect(self._update_speed_label)
        self._update_speed_label(self.speed_slider.value())
        controls = QVBoxLayout()
        step_row = QHBoxLayout()
        step_row.addWidget(QLabel("Шаг"))
        step_row.addWidget(self.step_slider, 1)
        step_row.addWidget(self.step_label)
        speed_row = QHBoxLayout()
        speed_row.addWidget(QLabel("Скорость"))
        speed_row.addWidget(self.speed_slider, 1)
        speed_row.addWidget(self.speed_label)
        controls.addLayout(step_row)
        controls.addLayout(speed_row)
        grid.setColumnStretch(4, 1)
        outer = QVBoxLayout(group)
        outer.addLayout(grid)
        outer.addLayout(controls)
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

    def _build_command(self) -> None:
        group = QGroupBox("Команда G-code")
        group.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        group.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(group)
        layout.setContentsMargins(6, 2, 6, 2)
        self.command_field = QComboBox()
        self.command_field.setEditable(True)
        self.command_field.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.command_field.lineEdit().returnPressed.connect(self._send_command)
        send = QPushButton("Отправить")
        send.clicked.connect(self._send_command)
        self.command_button = send
        layout.addWidget(self.command_field, 1)
        layout.addWidget(send)
        self._outer.addWidget(group)

    @property
    def macro_buttons(self) -> dict[str, QPushButton]:
        return dict(self._macro_buttons)

    def step_value(self) -> float:
        return JOG_STEPS[self.step_slider.value()]

    def jog_speed(self) -> float:
        return float(self.speed_slider.value())

    def set_jog_speed_max(self, max_feed: float) -> None:
        maximum = max(1, round(max_feed))
        current = self.speed_slider.value()
        self.speed_slider.setRange(1, maximum)
        self.speed_slider.setValue(maximum if current <= 1 else min(current, maximum))

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._apply_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._apply_state()

    def _apply_state(self) -> None:
        enabled = self._connected and not self._busy
        for button in self._macro_buttons.values():
            button.setEnabled(enabled)
        for button in self.jog_buttons.values():
            button.setEnabled(enabled)
        self.command_button.setEnabled(enabled)
        self.command_field.setEnabled(enabled)
        self.stop_button.setEnabled(self._connected)

    def _update_step_label(self, index: int) -> None:
        self.step_label.setText(f"{JOG_STEPS[index]:g} мм")

    def _update_speed_label(self, speed: int) -> None:
        self.speed_label.setText(f"{speed} мм/мин")

    def _on_macro(self, key: str) -> None:
        question = _CONFIRM.get(key)
        if question is not None and not self._ask(question):
            return
        self.macro_requested.emit(key)

    def _ask(self, question: str) -> bool:
        if self.confirm is not None:
            return self.confirm(question)
        answer = QMessageBox.question(self, "Подтверждение", question)
        return answer == QMessageBox.StandardButton.Yes

    def _send_command(self) -> None:
        text = self.command_field.currentText().strip()
        if not text:
            return
        if self.command_field.findText(text) == -1:
            self.command_field.insertItem(0, text)
        self.command_field.setCurrentText(text)
        self.command_requested.emit(text)


__all__ = ["ManualPanel"]
