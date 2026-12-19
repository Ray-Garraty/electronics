"""Calibration panel: axis choice, reference run, measurement and save.

Starting a calibration homes every axis and jogs the selected axis to its
negative limit switch. The operator then enters the measured travel; the
corrected steps/mm is only displayed. Writing it to EEPROM and the machine
profile happens solely through the separate save button.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.calibration import (
    STEPS_SETTING_KEYS,
    CalibrationError,
    CalibrationReference,
    compute_steps_per_mm,
)
from tools.cnc_sender.gui.dialogs import ask_confirmation

_AXES = ("X", "Y", "Z")


class CalibrationPanel(QWidget):
    calibrate_requested = Signal(str)
    save_requested = Signal(str, float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.confirm: Callable[[str], bool] | None = None
        self._connected = False
        self._busy = False
        self._ready = False
        self._defaults: dict[str, float | None] = {}
        self._current_steps: dict[str, float | None] = dict.fromkeys(_AXES)
        self._reference: CalibrationReference | None = None
        self._result_steps: float | None = None
        self._axis_group = QButtonGroup(self)
        self.axis_buttons: dict[str, QRadioButton] = {}
        axis_row = QHBoxLayout()
        axis_row.addWidget(QLabel("Ось"))
        for axis in _AXES:
            radio = QRadioButton(axis)
            self._axis_group.addButton(radio)
            self.axis_buttons[axis] = radio
            axis_row.addWidget(radio)
        self.axis_buttons["X"].setChecked(True)
        axis_row.addStretch(1)
        for axis, radio in self.axis_buttons.items():
            radio.toggled.connect(
                lambda checked, name=axis: self._on_axis_changed(name) if checked else None
            )

        self.actual = QDoubleSpinBox()
        self.actual.setDecimals(3)
        self.actual.setRange(0.001, 10000.0)
        self.actual.setSingleStep(0.1)
        self.actual.setSuffix(" мм")
        self.actual.valueChanged.connect(self._recompute)

        self.start_button = QPushButton(
            self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay), "Пуск"
        )
        self.start_button.setToolTip(
            "Homing всех осей, затем ход выбранной оси до отрицательного концевика"
        )
        self.start_button.clicked.connect(self._on_start)
        self.save_button = QPushButton(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DialogSaveButton),
            "Сохранить",
        )
        self.save_button.setToolTip(
            "Записать рассчитанный steps/mm в EEPROM и обновить профиль станка"
        )
        self.save_button.clicked.connect(self._on_save)

        self.current_label = QLabel("—")
        self.commanded_label = QLabel("—")
        self.result_label = QLabel("—")
        self.result_label.setAlignment(Qt.AlignmentFlag.AlignLeft)

        form = QGridLayout()
        form.addWidget(QLabel("Текущий steps/mm"), 0, 0)
        form.addWidget(self.current_label, 0, 1)
        form.addWidget(QLabel("Командное перемещение, мм"), 1, 0)
        form.addWidget(self.commanded_label, 1, 1)
        form.addWidget(QLabel("Фактическое перемещение, мм"), 2, 0)
        form.addWidget(self.actual, 2, 1)
        form.addWidget(QLabel("Новое steps/mm"), 3, 0)
        form.addWidget(self.result_label, 3, 1)

        buttons = QHBoxLayout()
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.save_button)
        buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.addLayout(axis_row)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addStretch(1)
        self._recompute()

    def selected_axis(self) -> str:
        for axis, radio in self.axis_buttons.items():
            if radio.isChecked():
                return axis
        return "X"

    def set_current_steps(self, steps: dict[str, float | None]) -> None:
        self._current_steps = {axis: steps.get(axis) for axis in _AXES}
        self._recompute()

    def set_travel_defaults(self, defaults: dict[str, float | None]) -> None:
        self._defaults = dict(defaults)
        axis = self.selected_axis()
        if self._reference is None or self._reference.axis != axis:
            self._set_actual_default(axis)
            self._recompute()

    def set_reference(self, reference: CalibrationReference) -> None:
        if reference.axis != self.selected_axis():
            target = self.axis_buttons[reference.axis]
            target.blockSignals(True)
            target.setChecked(True)
            target.blockSignals(False)
        self._reference = reference
        default = self._defaults.get(reference.axis)
        value = reference.commanded_mm if default is None else default
        self.actual.blockSignals(True)
        self.actual.setValue(value)
        self.actual.blockSignals(False)
        self._recompute()

    def set_saved_travel(self, axis: str, actual_mm: float) -> None:
        self._defaults[axis] = actual_mm
        if axis == self.selected_axis() and self._reference is None:
            self._set_actual_default(axis)
            self._recompute()

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._apply_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._apply_state()

    def set_ready(self, ready: bool) -> None:
        self._ready = ready
        self._apply_state()

    def _set_actual_default(self, axis: str) -> None:
        default = self._defaults.get(axis)
        if default is None:
            return
        self.actual.blockSignals(True)
        self.actual.setValue(default)
        self.actual.blockSignals(False)

    def _on_axis_changed(self, axis: str) -> None:
        self._reference = None
        self._result_steps = None
        self._set_actual_default(axis)
        self._recompute()

    def _recompute(self, *_args: object) -> None:
        reference = self._reference
        axis = reference.axis if reference is not None else self.selected_axis()
        current = self._current_steps.get(axis)
        if current is None and reference is not None:
            current = reference.old_steps_per_mm
        self.current_label.setText("—" if current is None else f"{current:.3f}")
        if reference is None:
            self.commanded_label.setText("—")
            self.result_label.setText("—")
            self._result_steps = None
        else:
            self.commanded_label.setText(f"{reference.commanded_mm:.3f}")
            try:
                steps = compute_steps_per_mm(
                    reference.old_steps_per_mm,
                    reference.commanded_mm,
                    self.actual.value(),
                )
            except CalibrationError:
                self._result_steps = None
                self.result_label.setText("—")
            else:
                self._result_steps = steps
                self.result_label.setText(f"{steps:.3f}")
        self._apply_state()

    def _apply_state(self) -> None:
        enabled = self._connected and not self._busy
        self.start_button.setEnabled(enabled and self._ready)
        self.actual.setEnabled(enabled)
        for radio in self.axis_buttons.values():
            radio.setEnabled(not self._busy)
        self.save_button.setEnabled(
            enabled
            and self._ready
            and self._reference is not None
            and self._result_steps is not None
        )

    def _on_start(self) -> None:
        if not self.start_button.isEnabled():
            return
        axis = self.selected_axis()
        question = f"Выполнить homing всех осей, затем ход оси {axis} до отрицательного концевика?"
        if not self._ask(question):
            return
        self._reference = None
        self._result_steps = None
        self._set_actual_default(axis)
        self._recompute()
        self.calibrate_requested.emit(axis)

    def _on_save(self) -> None:
        if not self.save_button.isEnabled():
            return
        reference = self._reference
        steps = self._result_steps
        if reference is None or steps is None:
            return
        axis = reference.axis
        actual = self.actual.value()
        question = (
            f"Записать ${STEPS_SETTING_KEYS[axis]}={steps:.3f} в EEPROM и "
            f"travel_{axis.lower()}_mm={actual:.3f} в профиль станка?"
        )
        if not self._ask(question):
            return
        self.save_requested.emit(axis, steps, actual)

    def _ask(self, question: str) -> bool:
        if self.confirm is not None:
            return self.confirm(question)
        return ask_confirmation(self, question)


__all__ = ["CalibrationPanel"]
