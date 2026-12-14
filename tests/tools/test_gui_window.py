from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QPushButton

from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.gui.controller import SenderController
from tools.cnc_sender.gui.window import MainWindow
from tools.cnc_sender.session import Session
from tools.cnc_sender.state import MachineState

REPO_ROOT = Path(__file__).parents[2]
FIXED_TS = "2026-12-14T00:00:00+00:00"


@pytest.fixture(scope="module")
def app() -> Iterator[QApplication]:
    existing = QApplication.instance()
    application = existing if isinstance(existing, QApplication) else QApplication([])
    yield application


def _controller(tmp_path: Path) -> SenderController:
    fake = FakeGrbl()

    def factory(journal: Path) -> Session:
        return Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: fake,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        )

    return SenderController(REPO_ROOT, tmp_path / "window.jsonl", session_factory=factory)


def test_window_builds_with_connection_and_status_panels(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    window = MainWindow(controller)
    try:
        assert "pcb-sender" in window.windowTitle()
        buttons = {button.text() for button in window.connection_panel.findChildren(QPushButton)}
        assert {"Подключить", "Отключить", "Preflight"} <= buttons
        assert window.status_panel.state_text == "Unknown"
    finally:
        window.close()


def test_status_signal_updates_the_projection_label(app: QApplication, tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    window = MainWindow(controller)
    try:
        window.status_received.emit(MachineState(state="Idle"))
        app.processEvents()
        assert window.status_panel.state_text == "Idle"
        window.busy_changed.emit(True)
        app.processEvents()
    finally:
        window.close()
