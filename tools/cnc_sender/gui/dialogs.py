# pyright: basic, reportMissingImports=false
"""Shared confirmation dialog with explicit button order and centering.

Qt's standard ``QMessageBox`` lays the Yes/No buttons out in platform order.
The operator asked for the swapped order (Yes then No) with both buttons
centered horizontally, so this dialog sets that layout explicitly while keeping
the question icon and the Yes/No labels.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)


def ask_confirmation(
    parent: QWidget | None,
    question: str,
    title: str = "Подтверждение",
) -> bool:
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setModal(True)
    icon = QLabel()
    icon.setPixmap(
        dialog.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxQuestion).pixmap(32, 32)
    )
    icon.setAlignment(Qt.AlignmentFlag.AlignTop)
    text = QLabel(question)
    text.setWordWrap(True)
    message = QHBoxLayout()
    message.addWidget(icon)
    message.addWidget(text, 1)
    no_button = QPushButton("&No")
    yes_button = QPushButton("&Yes")
    yes_button.setDefault(True)
    no_button.clicked.connect(dialog.reject)
    yes_button.clicked.connect(dialog.accept)
    buttons = QHBoxLayout()
    buttons.addStretch(1)
    buttons.addWidget(yes_button)
    buttons.addWidget(no_button)
    buttons.addStretch(1)
    layout = QVBoxLayout(dialog)
    layout.addLayout(message)
    layout.addLayout(buttons)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    dialog.deleteLater()
    return accepted


__all__ = ["ask_confirmation"]
