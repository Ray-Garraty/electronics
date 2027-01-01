"""Offscreen JobPanel pending/confirmed control tests (plan 022 TASK-8)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from tools.cnc_sender.gui.job_panel import JobPanel
from tools.cnc_sender.job import JobPlan
from tools.cnc_sender.state import JobState

REPO_ROOT = Path(__file__).parents[2]
JOBS = Path(__file__).parent / "fixtures" / "jobs"


@pytest.fixture(scope="module")
def app() -> Iterator[QApplication]:
    existing = QApplication.instance()
    application = existing if isinstance(existing, QApplication) else QApplication([])
    yield application


def _panel() -> JobPanel:
    panel = JobPanel()
    panel.set_connected(True)
    panel.set_ready(True)
    panel.set_loaded(JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT))
    return panel


def _signals(panel: JobPanel) -> list[str]:
    actions: list[str] = []
    panel.pause_requested.connect(lambda: actions.append("pause"))
    panel.resume_requested.connect(lambda: actions.append("resume"))
    panel.stop_requested.connect(lambda: actions.append("stop"))
    return actions


def test_pause_locks_immediately_until_confirmed_paused(app: QApplication) -> None:
    panel = _panel()
    actions = _signals(panel)
    panel.update_job(JobState(status="running", line_count=10, lines_sent=1))
    assert panel.pause_button.isEnabled()

    panel.pause_button.click()

    assert actions == ["pause"]
    assert not panel.pause_button.isEnabled()
    assert panel.pause_button.toolTip() == "Пауза"
    panel.pause_button.click()
    assert actions == ["pause"]

    panel.update_job(JobState(status="running", line_count=10, lines_sent=2))
    assert not panel.pause_button.isEnabled()
    panel.pause_button.click()
    assert actions == ["pause"]

    panel.update_job(JobState(status="paused", line_count=10, lines_sent=2))
    assert panel.pause_button.isEnabled()
    assert panel.pause_button.toolTip() == "Продолжить"
    assert panel.pause_button.icon().cacheKey() == panel._play_icon.cacheKey()


def test_resume_locks_until_confirmed_running(app: QApplication) -> None:
    panel = _panel()
    actions = _signals(panel)
    panel.update_job(JobState(status="paused", line_count=10, lines_sent=2))
    assert panel.pause_button.toolTip() == "Продолжить"

    panel.pause_button.click()

    assert actions == ["resume"]
    assert not panel.pause_button.isEnabled()
    assert panel.pause_button.toolTip() == "Продолжить"
    panel.pause_button.click()
    assert actions == ["resume"]

    panel.update_job(JobState(status="paused", line_count=10, lines_sent=2))
    assert not panel.pause_button.isEnabled()

    panel.update_job(JobState(status="running", line_count=10, lines_sent=3))
    assert panel.pause_button.isEnabled()
    assert panel.pause_button.toolTip() == "Пауза"
    assert panel.pause_button.icon().cacheKey() == panel._pause_icon.cacheKey()


def test_pending_control_reverts_when_job_ends_or_resets(app: QApplication) -> None:
    panel = _panel()
    actions = _signals(panel)
    panel.update_job(JobState(status="running", line_count=10, lines_sent=1))
    panel.pause_button.click()
    assert actions == ["pause"]
    assert not panel.pause_button.isEnabled()

    panel.update_job(JobState(status="aborted", line_count=10, lines_sent=1))
    assert not panel.pause_button.isEnabled()
    panel.update_job(JobState(status="running", line_count=10, lines_sent=0))
    assert panel.pause_button.isEnabled()

    panel.pause_button.click()
    assert actions == ["pause", "pause"]
    assert not panel.pause_button.isEnabled()
    panel.reset()
    panel.update_job(JobState(status="running", line_count=10, lines_sent=0))
    assert panel.pause_button.isEnabled()


def test_stop_stays_available_and_dispatches_while_pause_is_pending(app: QApplication) -> None:
    panel = _panel()
    actions = _signals(panel)
    panel.update_job(JobState(status="running", line_count=10, lines_sent=3))
    panel.pause_button.click()
    assert not panel.pause_button.isEnabled()
    assert actions == ["pause"]
    assert panel.run_button.isEnabled()
    assert panel.run_button.toolTip() == "Стоп"

    panel.run_button.click()

    assert actions == ["pause", "stop"]
    assert panel.run_button.isEnabled()


def test_pause_click_while_not_running_emits_nothing(app: QApplication) -> None:
    panel = _panel()
    actions = _signals(panel)
    panel.update_job(JobState(status="idle", line_count=10, lines_sent=0))
    assert not panel.pause_button.isEnabled()

    panel.pause_button.click()

    assert actions == []
