"""Shared slider and numeric-field widgets for the sender GUI."""

from __future__ import annotations

from PySide6.QtCore import QRect, QRegularExpression, Qt
from PySide6.QtGui import QMouseEvent, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QLineEdit,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QWidget,
)

SLIDER_STYLE = """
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


class SmoothSlider(QSlider):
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


class NumberField(QLineEdit):
    """Digits-only numeric field with a fixed width shared by every slider row."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,6}"), self))
        self.setFixedWidth(self.fontMetrics().horizontalAdvance("000000") + 16)


__all__ = ["SLIDER_STYLE", "NumberField", "SmoothSlider"]
