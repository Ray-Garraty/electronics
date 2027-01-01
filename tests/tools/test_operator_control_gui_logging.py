"""Offscreen MainWindow button-click logging observer tests (plan 022 TASK-9)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import create_autospec

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QPushButton

from tools.cnc_sender.gui.controller import ControlGate, SenderController
from tools.cnc_sender.gui.window import MainWindow
from tools.cnc_sender.state import MachineState


@pytest.fixture(scope="module")
def app() -> Iterator[QApplication]:
    existing = QApplication.instance()
    application = existing if isinstance(existing, QApplication) else QApplication([])
    yield application


def _window(
    app: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Any, MainWindow]:
    from tools.cnc_sender.gui import connection_panel as panel_module

    class _Port:
        def __init__(self, device: str) -> None:
            self.device = device

    monkeypatch.setattr(panel_module.list_ports, "comports", lambda: [_Port("/dev/ttyUSB0")])
    monkeypatch.setattr(panel_module, "detect_port", lambda: "/dev/ttyUSB0")
    controller = create_autospec(SenderController, instance=True)
    controller.connected = True
    controller.homed_in_session = True
    controller.jog_feed_limits.return_value = (200.0, 200.0)
    controller.spindle_rpm_limit.return_value = 12000
    controller.calibration_defaults.return_value = {
        "X": 284.869,
        "Y": 158.406,
        "Z": 39.491,
    }
    controller.control_gate.return_value = ControlGate(
        ready=True, home=True, goto_work=True, coordinates=True
    )
    window = MainWindow(
        controller,
        settings=QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )
    window.status_received.emit(MachineState(state="Idle"))
    window.busy_changed.emit(False)
    app.processEvents()
    return controller, window


def _click_records(records: list[str]) -> list[str]:
    return [record for record in records if "КНОПКА" in record]


def test_enabled_click_logs_exactly_one_record_with_identity_and_enabled_state(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _controller, window = _window(app, tmp_path, monkeypatch)
    records: list[str] = []
    window.log_received.connect(records.append)
    button = window.manual_panel.stop_button
    assert isinstance(button, QPushButton)
    assert button.isEnabled()

    button.click()

    clicks = _click_records(records)
    assert len(clicks) == 1
    assert "■" in clicks[0]
    assert "Остановить движение" in clicks[0]
    assert "enabled=true" in clicks[0]
    assert clicks[0] in window.log_panel.text()
    window.close()


def test_each_enabled_button_click_is_logged_independently(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _controller, window = _window(app, tmp_path, monkeypatch)
    window.manual_panel.confirm = lambda _question: True
    records: list[str] = []
    window.log_received.connect(records.append)
    buttons = [
        window.job_panel.refresh_button,
        window.manual_panel.stop_button,
        window.manual_panel.macro_buttons["home"],
    ]
    for button in buttons:
        assert button.isEnabled()
        before = len(_click_records(records))
        button.click()
        assert len(_click_records(records)) == before + 1
    assert len(_click_records(records)) == len(buttons)
    window.close()


def test_disabled_button_click_produces_no_dispatch_and_no_record(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controller, window = _window(app, tmp_path, monkeypatch)
    records: list[str] = []
    window.log_received.connect(records.append)
    button = window.job_panel.pause_button
    assert not button.isEnabled()

    button.click()

    assert _click_records(records) == []
    assert not controller.pause_job.called
    window.close()


def test_programmatic_clicked_signal_emission_does_not_log_a_click(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _controller, window = _window(app, tmp_path, monkeypatch)
    records: list[str] = []
    window.log_received.connect(records.append)
    button = window.job_panel.refresh_button
    assert button.isEnabled()

    button.clicked.emit()

    assert _click_records(records) == []
    window.close()


def test_installing_click_wiring_twice_does_not_duplicate_records(
    app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _controller, window = _window(app, tmp_path, monkeypatch)
    records: list[str] = []
    window.log_received.connect(records.append)
    window._wire_button_click_logging()
    window._wire_button_click_logging()
    button = window.job_panel.refresh_button
    assert button.isEnabled()

    button.click()

    assert len(_click_records(records)) == 1
    window.close()
