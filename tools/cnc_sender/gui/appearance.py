"""Application-wide visual defaults shared by the desktop entry and snapshots."""

from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

FONT_SCALE = 1.5


def scale_application_font(application: QApplication, factor: float = FONT_SCALE) -> None:
    """Scale the inherited application font once so every widget grows together."""
    base = application.font()
    font = QFont(base)
    if base.pointSizeF() > 0:
        font.setPointSizeF(base.pointSizeF() * factor)
    else:
        font.setPixelSize(max(1, round(base.pixelSize() * factor)))
    application.setFont(font)


__all__ = ["FONT_SCALE", "scale_application_font"]
