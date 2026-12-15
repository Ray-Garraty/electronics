"""Append-only operator log with the G-code command line at the bottom."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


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
        send = QPushButton("↑")
        send.setToolTip("Отправить")
        send.clicked.connect(self._send_command)
        self.command_button = send
        command_row = QHBoxLayout()
        command_row.addWidget(self.command_field, 1)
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
        text = self.command_field.currentText().strip()
        if not text:
            return
        if self.command_field.findText(text) == -1:
            self.command_field.insertItem(0, text)
        self.command_field.setCurrentText(text)
        self.command_requested.emit(text)


__all__ = ["LogPanel"]
