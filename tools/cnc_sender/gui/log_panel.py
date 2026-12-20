"""Append-only operator log with the G-code command line at the bottom."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPainter, QPalette, QPixmap, QTextCursor
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.gui.controller import ControllerError, validate_raw_command

_ERASER_SVG = """\
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
<g transform="rotate(-45 12 12)" fill="none" stroke="{color}" stroke-width="1.8"
   stroke-linejoin="round" stroke-linecap="round">
<rect x="5" y="7.5" width="14" height="7" rx="1.6"/>
<line x1="10.5" y1="7.5" x2="10.5" y2="14.5"/>
</g>
<line x1="4" y1="21" x2="20" y2="21" stroke="{color}" stroke-width="1.8"
      stroke-linecap="round"/>
</svg>
"""


def _eraser_icon(size: int, color: str) -> QIcon:
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(_ERASER_SVG.format(color=color).encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return QIcon(pixmap)


class LogPanel(QGroupBox):
    command_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Журнал", parent)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._connected = False
        self._busy = False
        self._text = QPlainTextEdit()
        self._text.setReadOnly(True)
        self._text.setMaximumBlockCount(2000)
        self.command_field = QComboBox()
        self.command_field.setEditable(True)
        self.command_field.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.command_field.lineEdit().returnPressed.connect(self._send_command)
        clear = QPushButton()
        clear.setToolTip("Очистить журнал")
        clear.clicked.connect(self._text.clear)
        send = QPushButton("↑")
        send.setToolTip("Отправить")
        send.clicked.connect(self._send_command)
        self.command_button = send
        button_width = max(clear.sizeHint().width(), send.sizeHint().width()) // 2
        button_height = max(clear.sizeHint().height(), send.sizeHint().height())
        clear.setFixedSize(button_width, button_height)
        send.setFixedSize(button_width, button_height)
        icon_size = QSize(button_height, button_height)
        color = self.palette().color(QPalette.ColorRole.WindowText).name()
        clear.setIcon(_eraser_icon(button_height, color))
        clear.setIconSize(icon_size)
        command_row = QHBoxLayout()
        command_row.addWidget(self.command_field, 1)
        command_row.addWidget(clear)
        command_row.addWidget(send)
        layout = QVBoxLayout(self)
        layout.addWidget(self._text, 1)
        layout.addLayout(command_row)
        self._apply_state()

    def text(self) -> str:
        return self._text.toPlainText()

    def append(self, text: str) -> None:
        self._text.appendPlainText(text)
        self._text.moveCursor(QTextCursor.MoveOperation.End)

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._apply_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._apply_state()

    def _apply_state(self) -> None:
        enabled = self._connected and not self._busy
        self.command_button.setEnabled(enabled)
        self.command_field.setEnabled(enabled)

    def _send_command(self) -> None:
        try:
            command = validate_raw_command(self.command_field.currentText())
        except ControllerError as exc:
            self.append(f"ОШИБКА: {exc}")
            return
        text = command.text
        if self.command_field.findText(text) == -1:
            self.command_field.insertItem(0, text)
        self.command_field.setCurrentText(text)
        self.command_requested.emit(text)


__all__ = ["LogPanel"]
