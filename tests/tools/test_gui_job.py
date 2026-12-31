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


def _panel(repo_root: Path | None = None) -> JobPanel:
    panel = JobPanel(repo_root=repo_root)
    panel.set_connected(True)
    panel.set_ready(True)
    return panel


def _source_repo(repo_root: Path) -> Path:
    board = repo_root / "boards" / "alpha"
    (board / "gcode").mkdir(parents=True)
    (board / "board.yaml").write_text("machine: test\n", encoding="utf-8")
    for name in ("01_drill.nc", "02_isolation.nc"):
        (board / "gcode" / name).write_text("G0 X0\n", encoding="utf-8")
    empty = repo_root / "boards" / "empty"
    empty.mkdir(parents=True)
    (empty / "board.yaml").write_text("machine: test\n", encoding="utf-8")
    return board / "gcode"


def _plan() -> JobPlan:
    return JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT)


def test_loading_emits_the_selected_path(app: QApplication, tmp_path: Path) -> None:
    gcode = _source_repo(tmp_path)
    panel = _panel(tmp_path)
    emitted: list[str] = []
    panel.load_requested.connect(emitted.append)
    assert panel.board_combo.currentData() == "alpha"
    nc = gcode / "01_drill.nc"
    panel.file_combo.setCurrentIndex(panel.file_combo.findData(str(nc)))
    assert emitted == [str(nc)]


def test_board_without_nc_shows_empty_state(app: QApplication, tmp_path: Path) -> None:
    _source_repo(tmp_path)
    panel = _panel(tmp_path)
    emitted: list[str] = []
    panel.load_requested.connect(emitted.append)
    panel.board_combo.setCurrentIndex(panel.board_combo.findData("empty"))
    assert panel.file_combo.currentText() == "Нет NC-файлов"
    assert not panel.file_combo.isEnabled()
    assert emitted == []


def test_refresh_preserves_board_and_file_selection(app: QApplication, tmp_path: Path) -> None:
    gcode = _source_repo(tmp_path)
    panel = _panel(tmp_path)
    nc = gcode / "02_isolation.nc"
    panel.file_combo.setCurrentIndex(panel.file_combo.findData(str(nc)))
    panel.refresh_sources()
    assert panel.board_combo.currentData() == "alpha"
    assert panel.file_combo.currentData() == str(nc)


def test_a_loaded_plan_enables_start_and_shows_its_facts(app: QApplication) -> None:
    panel = _panel()
    plan = _plan()
    panel.set_loaded(plan)
    assert str(plan.line_count) in panel.lines_label.text()
    assert panel.run_button.isEnabled()


def test_start_emits_the_map_flag(app: QApplication) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    received: list[bool] = []
    panel.start_requested.connect(received.append)
    panel.run_button.click()
    assert received == [False]
    panel.set_map_available(True)
    assert panel.use_map.isEnabled()
    panel.use_map.setChecked(True)
    panel.run_button.click()
    assert received[-1] is True


def test_job_status_drives_the_buttons(app: QApplication) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    assert panel.run_button.toolTip() == "Старт"
    panel.update_job(JobState(status="running", line_count=10, lines_sent=3))
    assert panel.run_button.isEnabled()
    assert panel.run_button.toolTip() == "Стоп"
    assert panel.pause_button.isEnabled()
    assert panel.pause_button.toolTip() == "Пауза"
    panel.update_job(JobState(status="paused", line_count=10, lines_sent=3))
    assert panel.run_button.isEnabled()
    assert panel.pause_button.isEnabled()
    assert panel.pause_button.toolTip() == "Продолжить"
    panel.set_busy(False)
    panel.update_job(JobState(status="completed", line_count=10, lines_sent=10))
    assert panel.run_button.isEnabled()
    assert panel.run_button.toolTip() == "Старт"
    assert not panel.pause_button.isEnabled()


def test_job_controls_require_ready_and_keep_stop_available(app: QApplication) -> None:
    panel = JobPanel()
    panel.set_connected(True)
    panel.set_loaded(_plan())
    panel.set_map_available(True)
    actions: list[str] = []
    panel.start_requested.connect(lambda *_: actions.append("start"))
    panel.stop_requested.connect(lambda: actions.append("stop"))
    pauses: list[str] = []
    panel.pause_requested.connect(lambda: pauses.append("pause"))
    panel.resume_requested.connect(lambda: pauses.append("resume"))
    assert not panel.run_button.isEnabled()
    assert not panel.use_map.isEnabled()
    assert panel.refresh_button.isEnabled()
    panel.run_button.click()
    assert actions == []
    panel.set_ready(True)
    assert panel.run_button.isEnabled()
    assert panel.use_map.isEnabled()
    panel.update_job(JobState(status="running", line_count=10, lines_sent=3))
    panel.set_busy(True)
    panel.set_ready(False)
    assert panel.run_button.isEnabled()
    assert not panel.use_map.isEnabled()
    assert panel.pause_button.isEnabled()
    panel.pause_button.click()
    assert pauses == ["pause"]
    panel.run_button.click()
    assert actions == ["stop"]
    panel.update_job(JobState(status="paused", line_count=10, lines_sent=3))
    assert panel.pause_button.isEnabled()
    assert panel.run_button.isEnabled()
    panel.pause_button.click()
    assert pauses == ["pause", "resume"]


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
    assert panel.run_button.isEnabled()
    assert panel.use_map.isEnabled()
    assert panel.use_map.isChecked()
    panel.reset()
    assert not panel.run_button.isEnabled()
    assert not panel.use_map.isEnabled()
    assert not panel.use_map.isChecked()
    assert panel.lines_label.text() == ""
    assert panel.lines_label.isHidden()
    assert panel.progress.value() == 0
    assert panel.progress.isHidden()
