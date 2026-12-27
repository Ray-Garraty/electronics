"""Manual controls: five macros and the Candle-style jog cross."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRect, QRectF, QRegularExpression, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QIcon,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPixmap,
    QRegularExpressionValidator,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionButton,
    QStyleOptionSlider,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.gui.dialogs import ask_confirmation
from tools.cnc_sender.gui.icons import svg_icon
from tools.cnc_sender.motion import JOG_MAX_STEP_MM

DEFAULT_JOG_SPEED = 200
DEFAULT_JOG_STEP = 1.0
_STEP_SLIDER_UNITS_PER_MM = 100
_STEP_SLIDER_MIN_MM = 1.0
_SPINDLE_RPM_STEP = 100
DEFAULT_SPINDLE_RPM = 6000

_CONFIRM = {
    "home": "Выполнить homing?",
    "probe_z": "Щупы подключены?",
}
_MACROS = (
    ("home", "Домой", 0, 0),
    ("goto_work", "К рабочим координатам", 2, 0),
    ("probe_z", "Проба Z", 0, 2),
    ("set_work_zero", "Установить рабочие координаты", 1, 0),
)
_SPINDLE_CELL = (0, 1)

_MOTOR_SVG = """\
<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24"
     fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round"
     stroke-linejoin="round"
     class="icon icon-tabler icons-tabler-outline icon-tabler-rotate-clockwise-2">
  <path stroke="none" d="M0 0h24v24H0z" fill="none" />
  <path d="M9 4.55a8 8 0 0 1 6 14.9m0 -4.45v5h5" />
  <path d="M5.63 7.16l0 .01" />
  <path d="M4.06 11l0 .01" />
  <path d="M4.63 15.1l0 .01" />
  <path d="M7.16 18.37l0 .01" />
  <path d="M11 19.94l0 .01" />
</svg>
"""

_HOME_SVG = """\
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
<g fill="none" stroke="{color}" stroke-width="1.8" stroke-linejoin="round"
   stroke-linecap="round">
<path d="M3 11 L12 3 L21 11"/>
<path d="M5.5 9.5 V20 H18.5 V9.5"/>
<path d="M10 20 V14 H14 V20"/>
</g>
</svg>
"""

_HOME_ICON_SIZE = 32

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


class _WrappedButton(QPushButton):
    _WRAP_WIDTH = 160

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._spin_icon = False
        self._icon_angle = 0.0

    def set_spin_icon(self, enabled: bool) -> None:
        self._spin_icon = enabled
        self.update()

    def set_icon_angle(self, angle: float) -> None:
        self._icon_angle = angle
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        metrics = self.fontMetrics()
        text_rect = metrics.boundingRect(
            QRect(0, 0, self._WRAP_WIDTH, 1000),
            Qt.TextFlag.TextWordWrap,
            self.text(),
        )
        margin = self.style().pixelMetric(QStyle.PixelMetric.PM_ButtonMargin) * 2
        return QSize(text_rect.width() + margin, text_rect.height() + margin)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802 - Qt override
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        text = option.text
        option.text = ""
        pixmap = self.icon().pixmap(self.iconSize()) if self._spin_icon else QPixmap()
        if self._spin_icon:
            option.icon = QIcon()
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)
        if self._spin_icon and not pixmap.isNull():
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if not self.isEnabled():
                painter.setOpacity(0.4)
            painter.translate(self.rect().center())
            painter.rotate(self._icon_angle)
            width = float(self.iconSize().width())
            height = float(self.iconSize().height())
            painter.drawPixmap(
                QRectF(-width / 2, -height / 2, width, height),
                pixmap,
                QRectF(pixmap.rect()),
            )
            painter.restore()
        group = QPalette.ColorGroup.Disabled if not self.isEnabled() else QPalette.ColorGroup.Active
        painter.setPen(option.palette.color(group, QPalette.ColorRole.ButtonText))
        painter.drawText(
            self.rect().adjusted(6, 4, -6, -4),
            Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
            text,
        )


class _SmoothSlider(QSlider):
    """Slider whose handle tracks the cursor from anywhere on the groove, not only on the handle."""

    def __init__(self, orientation: Qt.Orientation, parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self._drag_offset = 0

    def _sub_control(self, control: QStyle.SubControl) -> QRect:
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        return self.style().subControlRect(QStyle.ComplexControl.CC_Slider, option, control, self)

    def _value_at(self, x: int) -> int:
        groove = self._sub_control(QStyle.SubControl.SC_SliderGroove)
        handle = self._sub_control(QStyle.SubControl.SC_SliderHandle)
        span = groove.width() - handle.width()
        if span <= 0:
            return self.minimum()
        position = x - self._drag_offset - groove.x() - handle.width() // 2
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), position, span, False)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        handle = self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider,
            option,
            QStyle.SubControl.SC_SliderHandle,
            self,
        )
        x = int(event.position().x())
        on_handle = handle.x() <= x <= handle.x() + handle.width()
        self._drag_offset = x - (handle.x() + handle.width() // 2) if on_handle else 0
        self.setSliderDown(True)
        self.setSliderPosition(self._value_at(x))
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if self.isSliderDown():
            self.setSliderPosition(self._value_at(int(event.position().x())))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.setSliderPosition(self._value_at(int(event.position().x())))
            self.setSliderDown(False)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _NumberField(QLineEdit):
    """Digits-only numeric field with a fixed width shared by every slider row."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}"), self))
        self.setFixedWidth(self.fontMetrics().horizontalAdvance("000000") + 16)


class ManualPanel(QWidget):
    macro_requested = Signal(str)
    jog_requested = Signal(str, int, float)
    jog_cancel_requested = Signal()
    spindle_speed_requested = Signal(int)
    spindle_toggle_requested = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._spindle_rpm_max = 0
        self._spindle_configured = False
        self._spindle_angle = 0.0
        self._spindle_timer = QTimer(self)
        self._spindle_timer.setInterval(100)
        self._spindle_timer.timeout.connect(self._advance_spindle_icon)
        self.confirm: Callable[[str], bool] | None = None
        self._connected = False
        self._busy = False
        self._spindle_pending = False
        self._spindle_seen_busy = False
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
        for column in range(3):
            grid.setColumnStretch(column, 1)
        for row in range(3):
            grid.setRowStretch(row, 1)
        occupied: set[tuple[int, int]] = set()
        for key, label, row, column in _MACROS:
            button = _WrappedButton("" if key == "home" else label)
            if key == "home":
                color = button.palette().color(QPalette.ColorRole.ButtonText).name()
                button.setIcon(svg_icon(_HOME_SVG, _HOME_ICON_SIZE, color))
                button.setIconSize(QSize(_HOME_ICON_SIZE, _HOME_ICON_SIZE))
                button.setToolTip(label)
            button.clicked.connect(lambda _checked=False, name=key: self._on_macro(name))
            self._macro_buttons[key] = button
            grid.addWidget(button, row, column)
            occupied.add((row, column))
        self.spindle_button = _WrappedButton("")
        color = self.spindle_button.palette().color(QPalette.ColorRole.ButtonText).name()
        self.spindle_button.setIcon(svg_icon(_MOTOR_SVG, _HOME_ICON_SIZE, color))
        self.spindle_button.setIconSize(QSize(_HOME_ICON_SIZE, _HOME_ICON_SIZE))
        self.spindle_button.setToolTip("Запуск / остановка шпинделя")
        self.spindle_button.setCheckable(True)
        self.spindle_button.set_spin_icon(True)
        self.spindle_button.toggled.connect(self._on_spindle_button_toggled)
        grid.addWidget(self.spindle_button, *_SPINDLE_CELL)
        occupied.add(_SPINDLE_CELL)
        for row in range(3):
            for column in range(3):
                if (row, column) in occupied:
                    continue
                placeholder = QWidget()
                placeholder.setSizePolicy(
                    QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
                )
                grid.addWidget(placeholder, row, column)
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
        self.step_slider = _SmoothSlider(Qt.Orientation.Horizontal)
        self.step_slider.setRange(
            round(_STEP_SLIDER_MIN_MM * _STEP_SLIDER_UNITS_PER_MM),
            round(JOG_MAX_STEP_MM * _STEP_SLIDER_UNITS_PER_MM),
        )
        self.step_slider.setValue(round(DEFAULT_JOG_STEP * _STEP_SLIDER_UNITS_PER_MM))
        self.step_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.step_slider.setTickInterval(100)
        self.step_slider.setSingleStep(100)
        self.step_slider.setPageStep(100)
        self.step_slider.setStyleSheet(_SLIDER_STYLE)
        self.step_slider.setMinimumHeight(28)
        self.step_field = _NumberField()
        self.step_field.returnPressed.connect(self._apply_step_field)
        self.step_field.editingFinished.connect(self._apply_step_field)
        self.step_slider.valueChanged.connect(self._update_step_label)
        self._update_step_label(self.step_slider.value())
        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(1, DEFAULT_JOG_SPEED)
        self.speed_slider.setValue(DEFAULT_JOG_SPEED)
        self.speed_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.speed_slider.setTickInterval(10)
        self.speed_slider.setSingleStep(10)
        self.speed_slider.setPageStep(10)
        self.speed_slider.setStyleSheet(_SLIDER_STYLE)
        self.speed_slider.setMinimumHeight(28)
        self.speed_field = _NumberField()
        self.speed_field.returnPressed.connect(self._apply_speed_field)
        self.speed_field.editingFinished.connect(self._apply_speed_field)
        self.speed_slider.valueChanged.connect(self._update_speed_label)
        self._update_speed_label(self.speed_slider.value())
        self.spindle_slider = _SmoothSlider(Qt.Orientation.Horizontal)
        self.spindle_slider.setRange(0, 0)
        self.spindle_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.spindle_slider.setTickInterval(10)
        self.spindle_slider.setSingleStep(1)
        self.spindle_slider.setPageStep(10)
        self.spindle_slider.setStyleSheet(_SLIDER_STYLE)
        self.spindle_slider.setMinimumHeight(28)
        self.spindle_field = _NumberField()
        self.spindle_field.returnPressed.connect(self._apply_spindle_field)
        self.spindle_field.editingFinished.connect(self._apply_spindle_field)
        self.spindle_slider.valueChanged.connect(self._update_spindle_label)
        self.spindle_slider.valueChanged.connect(self._on_spindle_slider_changed)
        self.spindle_slider.sliderReleased.connect(self._emit_spindle_speed)
        self._update_spindle_label(self.spindle_slider.value())
        controls = QVBoxLayout()
        self.continuous_checkbox = QCheckBox("К концевику")
        self.continuous_checkbox.setToolTip("Непрерывное движение к концевику с заданной скоростью")
        self.continuous_checkbox.toggled.connect(self.step_slider.setDisabled)
        self.continuous_checkbox.toggled.connect(self.step_field.setDisabled)
        step_col = QVBoxLayout()
        step_col.setSpacing(10)
        step_title = QLabel("Шаг, мм")
        step_title.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
        step_row = QHBoxLayout()
        step_row.addWidget(self.step_slider, 1)
        step_row.addWidget(self.step_field)
        step_col.addWidget(step_title)
        step_col.addLayout(step_row)
        speed_col = QVBoxLayout()
        speed_col.setSpacing(10)
        speed_title = QLabel("Скорость, мм/мин")
        speed_title.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
        speed_row = QHBoxLayout()
        speed_row.addWidget(self.speed_slider, 1)
        speed_row.addWidget(self.speed_field)
        speed_col.addWidget(speed_title)
        speed_col.addLayout(speed_row)
        spindle_col = QVBoxLayout()
        spindle_col.setSpacing(10)
        spindle_title = QLabel("Скорость шпинделя, об./мин.")
        spindle_title.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom)
        spindle_row = QHBoxLayout()
        spindle_row.addWidget(self.spindle_slider, 1)
        spindle_row.addWidget(self.spindle_field)
        spindle_col.addWidget(spindle_title)
        spindle_col.addLayout(spindle_row)
        controls.addWidget(self.continuous_checkbox)
        controls.addLayout(step_col)
        controls.addLayout(speed_col)
        controls.addLayout(spindle_col)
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
        position = self.step_slider.value()
        return float((position + _STEP_SLIDER_UNITS_PER_MM // 2) // _STEP_SLIDER_UNITS_PER_MM)

    def continuous_to_limit(self) -> bool:
        return self.continuous_checkbox.isChecked()

    def jog_speed(self) -> float:
        return float(self.speed_slider.value())

    def set_jog_speed_max(self, max_feed: float) -> None:
        maximum = max(1, round(max_feed))
        current = self.speed_slider.value()
        self.speed_slider.setRange(1, maximum)
        self.speed_slider.setValue(min(current, maximum))
        self._update_speed_label(self.speed_slider.value())

    def set_spindle_rpm_max(self, max_rpm: int) -> None:
        maximum = max(0, int(max_rpm))
        self._spindle_rpm_max = maximum
        steps = maximum // _SPINDLE_RPM_STEP
        self.spindle_slider.blockSignals(True)
        self.spindle_slider.setRange(0, steps)
        if not self._spindle_configured:
            default_steps = min(DEFAULT_SPINDLE_RPM // _SPINDLE_RPM_STEP, steps)
            self.spindle_slider.setValue(default_steps)
            self._spindle_configured = True
        elif self.spindle_slider.value() > steps:
            self.spindle_slider.setValue(steps)
        self.spindle_slider.blockSignals(False)
        self._update_spindle_label(self.spindle_slider.value())

    def spindle_speed(self) -> int:
        return self.spindle_slider.value() * _SPINDLE_RPM_STEP

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._apply_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        if busy:
            self._spindle_seen_busy = True
        elif self._spindle_pending and self._spindle_seen_busy:
            self._spindle_pending = False
            self._spindle_seen_busy = False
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
            elif key in {"probe_z", "set_work_zero"}:
                allowed = enabled and self._coordinate_ready
            button.setEnabled(allowed)
        for button in self.jog_buttons.values():
            button.setEnabled(enabled)
        self.continuous_checkbox.setEnabled(enabled)
        spindle_speed_enabled = (
            enabled and not self._spindle_pending and not self.spindle_button.isChecked()
        )
        self.spindle_slider.setEnabled(spindle_speed_enabled)
        self.spindle_field.setEnabled(spindle_speed_enabled)
        self.spindle_button.setEnabled(enabled and not self._spindle_pending)
        if not self._connected:
            self._spindle_pending = False
            self._spindle_seen_busy = False
        if not self._connected and self.spindle_button.isChecked():
            self.spindle_button.blockSignals(True)
            self.spindle_button.setChecked(False)
            self.spindle_button.blockSignals(False)
        self._sync_spindle_animation()
        self.stop_button.setEnabled(self._connected)

    def _sync_spindle_animation(self) -> None:
        running = (
            self.spindle_button.isChecked()
            and self._connected
            and not self._spindle_pending
            and self.spindle_button.isEnabled()
        )
        if running:
            if not self._spindle_timer.isActive():
                self._spindle_timer.start()
            return
        if self._spindle_timer.isActive():
            self._spindle_timer.stop()
        if self._spindle_angle:
            self._spindle_angle = 0.0
            self.spindle_button.set_icon_angle(0.0)

    def _advance_spindle_icon(self) -> None:
        self._spindle_angle = (self._spindle_angle + 3.0) % 360.0
        self.spindle_button.set_icon_angle(self._spindle_angle)

    def _on_spindle_button_toggled(self, running: bool) -> None:
        self._spindle_pending = True
        self._spindle_seen_busy = False
        self._apply_state()
        self.spindle_toggle_requested.emit(running)

    def spindle_command_failed(self) -> None:
        self._spindle_pending = False
        self._spindle_seen_busy = False
        self.spindle_button.blockSignals(True)
        self.spindle_button.setChecked(not self.spindle_button.isChecked())
        self.spindle_button.blockSignals(False)
        self._apply_state()

    def _update_step_label(self, _position: int) -> None:
        self.step_field.setText(f"{self.step_value():g}")

    def _apply_step_field(self) -> None:
        text = self.step_field.text().strip()
        if text.isdigit():
            value = min(max(int(text), round(_STEP_SLIDER_MIN_MM)), round(JOG_MAX_STEP_MM))
            self.step_slider.setValue(value * _STEP_SLIDER_UNITS_PER_MM)
        self._update_step_label(self.step_slider.value())

    def _update_speed_label(self, speed: int) -> None:
        self.speed_field.setText(f"{speed}")

    def _apply_speed_field(self) -> None:
        text = self.speed_field.text().strip()
        if text.isdigit():
            value = min(max(int(text), 1), self.speed_slider.maximum())
            self.speed_slider.setValue(value)
        self._update_speed_label(self.speed_slider.value())

    def _update_spindle_label(self, _value: int) -> None:
        self.spindle_field.setText(str(self.spindle_speed()))

    def _apply_spindle_field(self) -> None:
        text = self.spindle_field.text().strip()
        if text.isdigit():
            rpm = min(max(int(text), 0), self._spindle_rpm_max)
            steps = (rpm + _SPINDLE_RPM_STEP // 2) // _SPINDLE_RPM_STEP
            self.spindle_slider.setValue(steps)
        self._update_spindle_label(self.spindle_slider.value())

    def _on_spindle_slider_changed(self, _value: int) -> None:
        if not self.spindle_slider.isSliderDown():
            self._emit_spindle_speed()

    def _emit_spindle_speed(self) -> None:
        self.spindle_speed_requested.emit(self.spindle_speed())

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
