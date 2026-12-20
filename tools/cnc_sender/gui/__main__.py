"""Desktop entry point for the CNC sender control panel (plan 007)."""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from tools.cnc_sender.gui.appearance import scale_application_font
from tools.cnc_sender.gui.controller import SenderController
from tools.cnc_sender.gui.window import MainWindow
from tools.cnc_sender.runtime import default_journal_path, find_repo_root
from tools.cnc_sender.serial_io import FALLBACK_PORT


def auto_connect_once(window: MainWindow, port: str = FALLBACK_PORT) -> bool:
    """Submit one connect attempt at startup when the port node exists."""
    if not Path(port).exists():
        return False
    window.connection_panel.set_selection(port)
    window.controller.connect(port)
    return True


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    self_check = "--self-check" in args
    args = [argument for argument in args if argument != "--self-check"]
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([sys.argv[0], *args])
    app.setOrganizationName("pcb-sender")
    app.setApplicationName("pcb-sender")
    scale_application_font(app)
    temp_dir: tempfile.TemporaryDirectory[str] | None = None
    settings: QSettings | None = None
    if self_check:
        temp_dir = tempfile.TemporaryDirectory(prefix="pcb-sender-gui-")
        settings = QSettings(
            str(Path(temp_dir.name) / "settings.ini"),
            QSettings.Format.IniFormat,
        )
    controller = SenderController(find_repo_root(), default_journal_path())
    window = MainWindow(controller, settings=settings)
    window.show()
    if self_check:
        app.processEvents()
        window.close_programmatically()
        if temp_dir is not None:
            temp_dir.cleanup()
        return 0
    auto_connect_once(window)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
