"""Desktop entry point for the CNC sender control panel (plan 007)."""

from __future__ import annotations

import sys
from collections.abc import Sequence

from PySide6.QtWidgets import QApplication

from tools.cnc_sender.gui.controller import SenderController
from tools.cnc_sender.gui.window import MainWindow
from tools.cnc_sender.runtime import default_journal_path, find_repo_root


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    self_check = "--self-check" in args
    args = [argument for argument in args if argument != "--self-check"]
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([sys.argv[0], *args])
    controller = SenderController(find_repo_root(), default_journal_path())
    window = MainWindow(controller)
    window.show()
    if self_check:
        app.processEvents()
        window.close()
        return 0
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
