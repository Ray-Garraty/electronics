"""Append-only operator log: controller messages, alerts and errors."""

from __future__ import annotations

from PySide6.QtWidgets import QGroupBox, QPlainTextEdit, QVBoxLayout, QWidget


class LogPanel(QGroupBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Журнал", parent)
        self._text = QPlainTextEdit()
        self._text.setReadOnly(True)
        self._text.setMaximumBlockCount(2000)
        layout = QVBoxLayout(self)
        layout.addWidget(self._text)

    def append(self, text: str) -> None:
        self._text.appendPlainText(text)


__all__ = ["LogPanel"]
