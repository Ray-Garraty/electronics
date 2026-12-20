from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from tools.cnc_sender.gui.job_panel import JobPanel
from tools.cnc_sender.job import JobPlan, JobResult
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
    return panel


def _plan() -> JobPlan:
    return JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT)


def test_loading_emits_the_selected_path(app: QApplication) -> None:
    panel = _panel()
    emitted: list[str] = []
    panel.load_requested.connect(emitted.append)
    panel.open_dialog = lambda: str(JOBS / "heightmap_linear.nc")
    panel.load_button.click()
    assert emitted == [str(JOBS / "heightmap_linear.nc")]


def test_a_loaded_plan_enables_start_and_shows_its_facts(app: QApplication) -> None:
    panel = _panel()
    plan = _plan()
    panel.set_loaded(plan)
    assert plan.path.name in panel.file_label.text()
    assert str(plan.line_count) in panel.lines_label.text()
    assert panel.start_button.isEnabled()


def test_start_emits_check_mode_and_map_flags(app: QApplication) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    received: list[tuple[bool, bool]] = []
    panel.start_requested.connect(lambda check, use_map: received.append((check, use_map)))
    panel.check_mode.setChecked(True)
    panel.start_button.click()
    assert received == [(True, False)]
    panel.set_map_available(True)
    assert panel.use_map.isEnabled()
    panel.use_map.setChecked(True)
    panel.start_button.click()
    assert received[-1] == (True, True)


def test_job_status_drives_the_buttons(app: QApplication) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    panel.update_job(JobState(status="running", line_count=10, lines_sent=3))
    assert not panel.start_button.isEnabled()
    assert panel.pause_button.isEnabled()
    assert not panel.resume_button.isEnabled()
    assert panel.stop_button.isEnabled()
    panel.update_job(JobState(status="paused", line_count=10, lines_sent=3))
    assert panel.resume_button.isEnabled()
    assert not panel.pause_button.isEnabled()
    panel.set_busy(False)
    panel.update_job(JobState(status="completed", line_count=10, lines_sent=10))
    assert panel.start_button.isEnabled()
    assert not panel.stop_button.isEnabled()


def test_job_controls_require_ready_and_keep_stop_available(app: QApplication) -> None:
    panel = JobPanel()
    panel.set_connected(True)
    panel.set_loaded(_plan())
    panel.set_map_available(True)
    actions: list[str] = []
    panel.start_requested.connect(lambda *_: actions.append("start"))
    panel.stop_requested.connect(lambda: actions.append("stop"))
    assert not panel.start_button.isEnabled()
    assert not panel.check_mode.isEnabled()
    assert not panel.use_map.isEnabled()
    assert panel.load_button.isEnabled()
    panel.start_button.click()
    assert actions == []
    panel.set_ready(True)
    assert panel.start_button.isEnabled()
    assert panel.check_mode.isEnabled()
    assert panel.use_map.isEnabled()
    panel.update_job(JobState(status="running", line_count=10, lines_sent=3))
    panel.set_busy(True)
    panel.set_ready(False)
    assert not panel.start_button.isEnabled()
    assert not panel.check_mode.isEnabled()
    assert not panel.use_map.isEnabled()
    assert panel.pause_button.isEnabled()
    assert panel.stop_button.isEnabled()
    panel.stop_button.click()
    assert actions == ["stop"]
    panel.update_job(JobState(status="paused", line_count=10, lines_sent=3))
    assert panel.resume_button.isEnabled()
    assert panel.stop_button.isEnabled()


def test_progress_and_alerts_update_the_panel(app: QApplication) -> None:
    panel = _panel()
    panel.set_progress(4, 10)
    assert panel.progress.value() == 4
    panel.add_alert("смените инструмент")
    assert panel.alerts.count() == 1
    panel.update_result(JobResult("completed", "", "sha", 10, 10, 0, 10, False))
    assert panel.alerts.count() == 2


def test_reset_clears_loaded_job_map_and_use_map(app: QApplication) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    panel.set_map_available(True)
    panel.use_map.setChecked(True)
    assert panel.start_button.isEnabled()
    assert panel.use_map.isEnabled()
    assert panel.use_map.isChecked()
    panel.reset()
    assert not panel.start_button.isEnabled()
    assert not panel.use_map.isEnabled()
    assert not panel.use_map.isChecked()
    assert panel.file_label.text() == "файл не загружен"
    assert panel.sha_label.text() == "—"
    assert panel.lines_label.text() == "0 строк"
    assert panel.progress.value() == 0
