# pyright: basic, reportMissingImports=false
"""Shared message and confirmation dialogs with one consistent layout.

Every modal in the desktop adapter uses the same icon + wrapped text body and a
centered button row. Qt's stock ``QMessageBox`` lays buttons out in platform
order and position, so the dialogs are built explicitly here.
"""

from __future__ import annotations

from collections.abc import Callable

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


class MessageDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        icon: QStyle.StandardPixmap,
        text: str,
        detail: str = "",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self._text = text
        self._detail = detail
        self._icon = icon
        icon_label = QLabel()
        icon_label.setPixmap(self.style().standardIcon(icon).pixmap(32, 32))
        icon_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        body = text if not detail else f"{text}\n\n{detail}"
        self._label = QLabel(body)
        text_label = self._label
        text_label.setWordWrap(True)
        text_label.setTextFormat(Qt.TextFormat.PlainText)
        text_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        message = QHBoxLayout()
        message.addWidget(icon_label)
        message.addWidget(text_label, 1)
        self._buttons = QHBoxLayout()
        self._buttons.addStretch(1)
        self._buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addLayout(message)
        layout.addLayout(self._buttons)

    def add_button(
        self,
        label: str,
        slot: Callable[[], object],
        *,
        default: bool = False,
    ) -> QPushButton:
        button = QPushButton(label)
        button.setDefault(default)
        button.clicked.connect(slot)
        self._buttons.insertWidget(self._buttons.count() - 1, button)
        return button

    def text(self) -> str:
        return self._text

    def append_text(self, text: str) -> None:
        self._text = f"{self._text}\n\n{text}"
        self._label.setText(self._text)

    def informativeText(self) -> str:  # noqa: N802 - QMessageBox-compatible accessor
        return self._detail

    def icon(self) -> QStyle.StandardPixmap:
        return self._icon


def notice_dialog(
    parent: QWidget | None,
    title: str,
    text: str,
    *,
    detail: str = "",
    icon: QStyle.StandardPixmap = QStyle.StandardPixmap.SP_MessageBoxWarning,
) -> MessageDialog:
    dialog = MessageDialog(parent, title, icon, text, detail)
    dialog.add_button("ОК", dialog.accept, default=True)  # noqa: RUF001
    return dialog


def show_error(parent: QWidget | None, text: str, title: str = "Ошибка") -> None:
    dialog = notice_dialog(
        parent,
        title,
        text,
        icon=QStyle.StandardPixmap.SP_MessageBoxCritical,
    )
    dialog.setModal(True)
    dialog.exec()
    dialog.deleteLater()


def ask_confirmation(
    parent: QWidget | None,
    question: str,
    title: str = "Подтверждение",
) -> bool:
    dialog = MessageDialog(
        parent,
        title,
        QStyle.StandardPixmap.SP_MessageBoxQuestion,
        question,
    )
    dialog.setModal(True)
    dialog.add_button("ОК", dialog.accept, default=True)  # noqa: RUF001
    dialog.add_button("Отмена", dialog.reject)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    dialog.deleteLater()
    return accepted


__all__ = ["MessageDialog", "ask_confirmation", "notice_dialog", "show_error"]
