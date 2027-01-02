from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from tools.cnc_sender.gui.job_panel import JobPanel
from tools.cnc_sender.gui.job_sources import Operation
from tools.cnc_sender.job import JobPlan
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
    panel.operation_buttons[Operation.DRILL].click()
    assert emitted == [str(nc)]


def test_initial_operation_selector_selects_first_available_and_hides_missing(
    app: QApplication, tmp_path: Path
) -> None:
    _tool_repo(tmp_path)
    panel = _panel(tmp_path)
    assert panel._selected_operation() is Operation.ISOLATION_TOP
    assert panel.operation_buttons[Operation.ISOLATION_TOP].isChecked()
    assert not panel.operation_buttons[Operation.ISOLATION_TOP].isHidden()
    assert panel.operation_buttons[Operation.ISOLATION_BACK].isHidden() is False
    assert panel.operation_buttons[Operation.DRILL].isHidden() is False
    assert panel.operation_buttons[Operation.OUTLINE].isHidden()
    assert panel.no_operations_label.isHidden()
    assert panel.operation_buttons[Operation.ISOLATION_TOP].isEnabled()


def test_board_without_nc_shows_empty_state(app: QApplication, tmp_path: Path) -> None:
    _source_repo(tmp_path)
    panel = _panel(tmp_path)
    emitted: list[str] = []
    panel.load_requested.connect(emitted.append)
    assert panel.generate_button.isHidden()
    panel.board_combo.setCurrentIndex(panel.board_combo.findData("empty"))
    assert panel._selected_operation() is None
    assert all(button.isHidden() for button in panel.operation_buttons.values())
    assert not panel.no_operations_label.isHidden()
    assert panel.no_operations_label.text() == "Нет NC-файлов"
    assert not panel.generate_button.isHidden()
    assert panel.generate_button.isEnabled()
    assert emitted == []


def _approve_routing(board: Path) -> None:
    from harness.common.hashing import sha256_file

    pcb = board / "design" / "board.kicad_pcb"
    pcb.parent.mkdir(parents=True)
    pcb.write_text("(kicad_pcb)\n", encoding="utf-8")
    decisions = board / "spec" / "decisions.md"
    decisions.parent.mkdir(parents=True)
    decisions.write_text(
        "```yaml\n"
        "gate: G5\n"
        "approved: true\n"
        "date: 2026-01-01\n"
        "actor: operator\n"
        "rationale: test approval\n"
        f"board_sha256: {sha256_file(pcb)}\n"
        "```\n",
        encoding="utf-8",
    )


def test_generate_button_generates_full_nc_package_for_empty_board(
    app: QApplication, tmp_path: Path
) -> None:
    _tool_repo(tmp_path)
    empty = tmp_path / "boards" / "beta"
    empty.mkdir()
    (empty / "board.yaml").write_text("machine: test\n", encoding="utf-8")
    _approve_routing(empty)
    generated = empty / "gcode" / "01_isolation_top.nc"
    calls: list[tuple[Path, str]] = []

    def fake_generator(repo_root: Path, board_id: str) -> object:
        calls.append((repo_root, board_id))
        generated.parent.mkdir(parents=True, exist_ok=True)
        generated.write_text("G0 X0\n", encoding="utf-8")
        return (generated,)

    panel = JobPanel(repo_root=tmp_path, board_generator=fake_generator)
    panel.set_connected(True)
    panel.set_ready(True)
    messages: list[str] = []
    panel.alert_requested.connect(messages.append)
    assert panel.generate_button.isHidden()
    panel.board_combo.setCurrentIndex(panel.board_combo.findData("beta"))
    assert not panel.generate_button.isHidden()
    panel.generate_button.click()
    _wait_until(lambda: panel._selected_path() == generated)
    assert calls == [(tmp_path, "beta")]
    assert messages == []
    assert panel.generate_button.isHidden()


def test_generate_button_failure_alerts_without_reverting_tool(
    app: QApplication, tmp_path: Path
) -> None:
    from tools.cnc_sender.gui.job_tools import JobToolError

    _tool_repo(tmp_path)
    empty = tmp_path / "boards" / "beta"
    empty.mkdir()
    (empty / "board.yaml").write_text("machine: test\n", encoding="utf-8")
    _approve_routing(empty)

    def fake_generator(repo_root: Path, board_id: str) -> object:
        raise JobToolError("pcb2gcode упал")

    panel = JobPanel(repo_root=tmp_path, board_generator=fake_generator)
    panel.set_connected(True)
    panel.set_ready(True)
    messages: list[str] = []
    panel.alert_requested.connect(messages.append)
    panel.board_combo.setCurrentIndex(panel.board_combo.findData("beta"))
    panel.generate_button.click()
    _wait_until(lambda: bool(messages))
    assert "pcb2gcode упал" in messages[-1]
    assert not panel.generate_button.isHidden()
    assert panel.generate_button.isEnabled()


def test_generate_button_requires_approved_routing(app: QApplication, tmp_path: Path) -> None:
    _tool_repo(tmp_path)
    empty = tmp_path / "boards" / "beta"
    empty.mkdir()
    (empty / "board.yaml").write_text("machine: test\n", encoding="utf-8")
    calls: list[tuple[Path, str]] = []
    messages: list[str] = []

    def fake_generator(repo_root: Path, board_id: str) -> object:
        calls.append((repo_root, board_id))
        return ()

    panel = JobPanel(repo_root=tmp_path, board_generator=fake_generator)
    panel.set_connected(True)
    panel.set_ready(True)
    panel.alert_requested.connect(messages.append)
    panel.board_combo.setCurrentIndex(panel.board_combo.findData("beta"))
    panel.generate_button.click()
    assert messages == ["Сначала утвердите трассировку платы (G5)."]
    assert calls == []
    assert not panel.generate_button.isHidden()
    assert panel.generate_button.isEnabled()


def test_refresh_preserves_board_and_file_selection(app: QApplication, tmp_path: Path) -> None:
    gcode = _source_repo(tmp_path)
    panel = _panel(tmp_path)
    panel.operation_buttons[Operation.DRILL].click()
    panel.refresh_sources()
    assert panel.board_combo.currentData() == "alpha"
    assert panel._selected_operation() is Operation.DRILL
    assert panel._selected_path() == gcode / "01_drill.nc"


def test_a_loaded_plan_enables_start_and_shows_its_facts(app: QApplication) -> None:
    panel = _panel()
    plan = _plan()
    panel.set_loaded(plan)
    assert panel.lines_label.text() == f"0 / {plan.line_count}"
    assert panel.run_button.isEnabled()


def test_start_emits_the_map_flag(app: QApplication) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    received: list[bool] = []
    panel.start_requested.connect(received.append)
    panel.run_button.click()
    assert received == [False]
    assert not panel.run_button.isEnabled()
    panel.set_busy(False)
    assert panel.run_button.isEnabled()
    panel.set_map_available(True)
    assert panel.use_map.isEnabled()
    assert panel.use_map.isChecked()
    panel.run_button.click()
    assert received[-1] is True


def test_start_click_blocks_run_button_immediately(app: QApplication) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    enabled_when_start_emitted: list[bool] = []
    panel.start_requested.connect(
        lambda _use_map: enabled_when_start_emitted.append(panel.run_button.isEnabled())
    )
    panel.run_button.click()
    assert enabled_when_start_emitted == [False]
    assert not panel.run_button.isEnabled()
    panel.set_busy(False)
    assert panel.run_button.isEnabled()


@pytest.mark.parametrize(
    ("name", "operation"),
    [
        ("01_drill.nc", Operation.DRILL),
        ("04_outline.nc", Operation.OUTLINE),
    ],
)
def test_height_map_checkbox_is_disabled_for_drill_and_outline(
    app: QApplication, tmp_path: Path, name: str, operation: Operation
) -> None:
    gcode = _tool_repo(tmp_path)
    path = gcode / name
    path.write_text("G0 X0\n", encoding="utf-8")
    panel = _panel(tmp_path)
    panel.set_map_available(True)
    panel.operation_buttons[operation].click()
    panel.set_loaded(JobPlan.from_path(path, repo_root=REPO_ROOT))
    assert not panel.use_map.isChecked()
    assert not panel.use_map.isEnabled()
    assert panel.use_map.isHidden()
    assert panel.depth_title.isHidden()
    assert panel.depth_slider.isHidden()
    assert panel.depth_field.isHidden()
    received: list[bool] = []
    panel.start_requested.connect(received.append)
    panel.run_button.click()
    assert received == [False]


def test_height_map_checkbox_stays_disabled_when_map_arrives_for_outline(
    app: QApplication, tmp_path: Path
) -> None:
    gcode = _tool_repo(tmp_path)
    path = gcode / "04_outline.nc"
    path.write_text("G0 X0\n", encoding="utf-8")
    panel = _panel(tmp_path)
    panel.operation_buttons[Operation.OUTLINE].click()
    panel.set_loaded(JobPlan.from_path(path, repo_root=REPO_ROOT))
    panel.set_map_available(True)
    assert not panel.use_map.isChecked()
    assert not panel.use_map.isEnabled()
    assert panel.use_map.isHidden()


def test_height_map_checkbox_returns_for_isolation_after_outline(
    app: QApplication, tmp_path: Path
) -> None:
    gcode = _tool_repo(tmp_path)
    outline = gcode / "04_outline.nc"
    outline.write_text("G0 X0\n", encoding="utf-8")
    isolation = gcode / "02_isolation_top.nc"
    panel = _panel(tmp_path)
    panel.set_map_available(True)
    panel.operation_buttons[Operation.ISOLATION_TOP].click()
    panel.set_loaded(JobPlan.from_path(isolation, repo_root=REPO_ROOT))
    assert panel.use_map.isChecked()
    assert panel.use_map.isEnabled()
    assert not panel.use_map.isHidden()
    assert not panel.depth_slider.isHidden()
    panel.operation_buttons[Operation.OUTLINE].click()
    panel.set_loaded(JobPlan.from_path(outline, repo_root=REPO_ROOT))
    assert not panel.use_map.isChecked()
    assert not panel.use_map.isEnabled()
    assert panel.use_map.isHidden()
    assert panel.depth_slider.isHidden()
    panel.operation_buttons[Operation.ISOLATION_TOP].click()
    panel.set_loaded(JobPlan.from_path(isolation, repo_root=REPO_ROOT))
    assert panel.use_map.isChecked()
    assert panel.use_map.isEnabled()
    assert not panel.use_map.isHidden()
    assert not panel.depth_slider.isHidden()


def _drill_plan(path: Path, diameters: tuple[float, ...]) -> JobPlan:
    from harness.common.gcode_contract import drill_change_message

    lines = ["G21 G90"]
    for diameter in diameters:
        lines.append(f"(MSG, {drill_change_message(diameter)})")
        lines.append("M0")
        lines.append("G0 X0 Y0 Z1")
        lines.append("G1 Z-0.5 F50")
        lines.append("G0 Z1")
    lines.append("M2")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return JobPlan.from_path(path, repo_root=REPO_ROOT)


def test_drill_operation_shows_single_line_drill_list_with_current_bold(
    app: QApplication, tmp_path: Path
) -> None:
    _tool_repo(tmp_path)
    panel = _panel(tmp_path)
    assert panel.drill_list.isHidden()
    assert panel.drill_label.isHidden()
    panel.operation_buttons[Operation.DRILL].click()
    assert not panel.drill_label.isHidden()
    assert panel.drill_label.text() == "Свёрла"
    assert not panel.drill_list.isHidden()
    assert panel.drill_list.text() == "—"
    assert panel.tool_combo.isHidden()
    assert panel.depth_slider.isHidden()
    assert panel.use_map.isHidden()

    plan = _drill_plan(tmp_path / "drill.nc", (1.8, 0.8))
    panel.set_loaded(plan)
    assert panel.drill_list.text() == "<b>Ø1.8</b> · Ø0.8"
    panel.set_current_drill(0.8)
    assert panel.drill_list.text() == "Ø1.8 · <b>Ø0.8</b>"
    panel.update_job(JobState(status="running", line_count=10, lines_sent=1))
    assert panel.drill_list.text() == "Ø1.8 · <b>Ø0.8</b>"
    panel.update_job(JobState(status="completed", line_count=10, lines_sent=10))
    assert panel.drill_list.text() == "<b>Ø1.8</b> · Ø0.8"

    panel.operation_buttons[Operation.ISOLATION_TOP].click()
    assert panel.drill_list.isHidden()
    assert panel.drill_label.isHidden()
    assert panel.drill_list.text() == "—"


def test_outline_operation_shows_cutter_diameter_and_type(
    app: QApplication, tmp_path: Path
) -> None:
    gcode = _tool_repo(tmp_path)
    outline = gcode / "04_outline.nc"
    outline.write_text(
        "G21\n(MSG, Change tool bit to cutter diameter 2.00000mm)\nM0\nG0 X0\n",
        encoding="utf-8",
    )
    panel = _panel(tmp_path)
    assert panel.outline_label.isHidden()
    assert panel.outline_value.isHidden()
    panel.operation_buttons[Operation.OUTLINE].click()
    assert not panel.outline_label.isHidden()
    assert panel.outline_label.text() == "Фреза"
    assert not panel.outline_value.isHidden()
    assert panel.outline_value.text() == "—"
    assert panel.tool_combo.isHidden()
    assert panel.drill_list.isHidden()

    panel.set_loaded(JobPlan.from_path(outline, repo_root=REPO_ROOT))
    assert panel.outline_value.text() == "Ø2 мм · концевая фреза"

    panel.operation_buttons[Operation.ISOLATION_TOP].click()
    assert panel.outline_label.isHidden()
    assert panel.outline_value.isHidden()
    assert panel.outline_value.text() == "—"


def test_outline_operation_without_tool_message_shows_dash(
    app: QApplication, tmp_path: Path
) -> None:
    gcode = _tool_repo(tmp_path)
    outline = gcode / "04_outline.nc"
    outline.write_text("G0 X0\n", encoding="utf-8")
    panel = _panel(tmp_path)
    panel.operation_buttons[Operation.OUTLINE].click()
    panel.set_loaded(JobPlan.from_path(outline, repo_root=REPO_ROOT))
    assert panel.outline_value.text() == "—"


def test_loading_a_height_map_checks_the_use_map_checkbox(app: QApplication) -> None:
    panel = _panel()
    panel.set_connected(True)
    panel.set_loaded(_plan())
    assert not panel.use_map.isChecked()
    panel.set_map_available(True)
    assert panel.use_map.isChecked()
    panel.set_ready(True)
    assert panel.use_map.isChecked()
    assert panel.use_map.isEnabled()


def test_map_loaded_before_ready_stays_checked_when_ready_arrives(app: QApplication) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    panel.set_ready(False)
    panel.set_map_available(True)
    assert panel.use_map.isChecked()
    assert not panel.use_map.isEnabled()
    panel.set_ready(True)
    assert panel.use_map.isChecked()
    assert panel.use_map.isEnabled()


def test_map_checkbox_stays_checked_while_the_job_runs(app: QApplication) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    panel.set_map_available(True)
    panel.use_map.setChecked(True)
    assert panel.use_map.isChecked()
    panel.update_job(JobState(status="running", line_count=9390, lines_sent=0, lines_skipped=180))
    assert panel.use_map.isChecked()
    assert not panel.use_map.isEnabled()
    panel.update_job(JobState(status="completed", line_count=9390, lines_sent=9390))
    assert panel.use_map.isChecked()
    assert panel.use_map.isEnabled()
    panel.reset()
    assert not panel.use_map.isChecked()


def test_job_status_drives_the_buttons(app: QApplication) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    assert panel.run_button.toolTip() == "Старт"
    panel.update_job(JobState(status="running", line_count=10, lines_sent=3))
    assert panel.lines_label.text() == "3 / 10"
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
    assert panel.lines_label.text() == "10 / 10"
    assert panel.run_button.isEnabled()
    assert panel.run_button.toolTip() == "Старт"
    assert not panel.pause_button.isEnabled()


def test_loaded_plan_line_counter_excludes_skipped_lines(app: QApplication, tmp_path: Path) -> None:
    path = tmp_path / "commented.nc"
    path.write_text("(comment)\nG21\nG90\nM2\n", encoding="utf-8")
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    assert plan.line_count == 4
    assert len(plan.wire_lines) == 3
    panel = _panel()
    panel.set_loaded(plan)
    assert panel.lines_label.text() == "0 / 3"


def test_completed_job_shows_full_progress_and_executable_line_count(
    app: QApplication,
) -> None:
    panel = _panel()
    panel.set_loaded(_plan())
    panel.update_job(
        JobState(
            status="running",
            file_sha256="derived-sha",
            line_count=3142,
            lines_sent=0,
            lines_skipped=64,
        )
    )
    assert panel.progress.maximum() == 3078
    assert panel.lines_label.text() == "0 / 3078"
    panel.set_progress(3075, 3078)
    assert panel.progress.maximum() == 3078
    assert panel.progress.value() == 3075
    assert panel.lines_label.text() == "3075 / 3078"
    panel.set_progress(3078, 3078)
    assert panel.progress.value() == 3078
    assert panel.lines_label.text() == "3078 / 3078"
    panel.update_job(
        JobState(
            status="completed",
            file_sha256="derived-sha",
            line_count=3142,
            lines_sent=3078,
            lines_skipped=64,
        )
    )
    assert panel.progress.maximum() == 3078
    assert panel.progress.value() == 3078
    assert panel.lines_label.text() == "3078 / 3078"


def test_transformed_job_updates_the_line_counter(app: QApplication) -> None:
    panel = _panel()
    plan = _plan()
    panel.set_loaded(plan)
    panel.update_job(
        JobState(
            status="running",
            file_sha256="derived-sha",
            line_count=12,
            lines_sent=5,
        )
    )
    assert panel.lines_label.text() == "5 / 12"
    panel.update_job(
        JobState(
            status="completed",
            file_sha256="derived-sha",
            line_count=12,
            lines_sent=12,
        )
    )
    assert panel.lines_label.text() == "12 / 12"
    panel.set_loaded(JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT))
    panel.update_job(
        JobState(
            status="completed",
            file_sha256="other-job-sha",
            line_count=9,
            lines_sent=9,
        )
    )
    assert panel.lines_label.text() == f"0 / {plan.line_count}"


def test_job_eta_tracks_progress_and_excludes_pause(app: QApplication) -> None:
    panel = _panel()
    now = [100.0]
    panel._clock = lambda: now[0]
    panel.set_loaded(_plan())
    assert panel.eta.text() == "ETA: —"
    assert not panel.eta.isHidden()
    panel.update_job(JobState(status="running", line_count=6, lines_sent=0))
    now[0] = 109.0
    panel.set_progress(1, 6)
    assert panel.eta.text() == "ETA: —"
    now[0] = 112.0
    panel.set_progress(2, 6)
    assert panel.eta.text() == "ETA: 00:22"
    panel.update_job(JobState(status="paused", line_count=6, lines_sent=2))
    now[0] = 500.0
    panel.update_job(JobState(status="running", line_count=6, lines_sent=2))
    now[0] = 503.0
    panel.set_progress(3, 6)
    assert panel.eta.text() == "ETA: 00:13"
    now[0] = 520.0
    panel.set_progress(6, 6)
    assert panel.eta.text() == "ETA: 00:00"
    panel.update_job(JobState(status="completed", line_count=6, lines_sent=6))
    assert panel.eta.text() == "ETA: 00:00"
    panel.update_job(JobState(status="failed", line_count=6, lines_sent=3))
    assert panel.eta.text() == "ETA: —"
    panel.reset()
    assert panel.eta.text() == "ETA: —"
    assert panel.eta.isHidden()


def test_job_eta_ignores_long_stalls(app: QApplication) -> None:
    panel = _panel()
    now = [100.0]
    panel._clock = lambda: now[0]
    panel.set_loaded(_plan())
    panel.update_job(JobState(status="running", line_count=100, lines_sent=0))
    for done in range(1, 11):
        now[0] = 110.0 + done * 0.1
        panel.set_progress(done, 100)
    now[0] = 175.0
    panel.set_progress(11, 100)
    assert panel.eta.text() == "ETA: 01:45"


def test_job_eta_display_updates_at_most_every_three_seconds(app: QApplication) -> None:
    panel = _panel()
    now = [100.0]
    panel._clock = lambda: now[0]
    panel.set_loaded(_plan())
    panel.update_job(JobState(status="running", line_count=100, lines_sent=0))
    now[0] = 109.0
    panel.set_progress(1, 100)
    assert panel.eta.text() == "ETA: —"
    now[0] = 110.5
    panel.set_progress(2, 100)
    assert panel.eta.text() == "ETA: —"
    now[0] = 112.0
    panel.set_progress(3, 100)
    assert panel.eta.text() == "ETA: 06:28"
    now[0] = 114.9
    panel.set_progress(5, 100)
    assert panel.eta.text() == "ETA: 06:28"
    now[0] = 115.0
    panel.set_progress(6, 100)
    assert panel.eta.text() == "ETA: 03:41"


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


def test_progress_updates_the_panel_without_a_message_list(app: QApplication) -> None:
    panel = _panel()
    panel.set_progress(4, 10)
    assert panel.progress.value() == 4
    assert not hasattr(panel, "alerts")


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


def _wait_until(predicate: Callable[[], bool], timeout: float = 3.0) -> None:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        QApplication.processEvents()
        time.sleep(0.005)
    raise AssertionError("condition was not reached before the timeout")


def _tool_repo(tmp_path: Path) -> Path:
    board = tmp_path / "boards" / "alpha"
    gcode = board / "gcode"
    gcode.mkdir(parents=True)
    (board / "board.yaml").write_text("machine: test\n", encoding="utf-8")
    for name in ("01_drill.nc", "02_isolation_top.nc", "03_isolation_back.nc"):
        (gcode / name).write_text("G0 X0\n", encoding="utf-8")
    inventory = tmp_path / "lib" / "machine" / "test" / "inventory.yaml"
    inventory.parent.mkdir(parents=True)
    inventory.write_text(
        "mills:\n"
        "  - id: vbit_default\n"
        "    type: V-bit\n"
        "    angle_deg: 60\n"
        "    tip_mm: 0.1\n"
        "    use: isolation\n"
        "    default: true\n"
        "  - id: vbit_alt\n"
        "    type: V-bit\n"
        "    angle_deg: 30\n"
        "    tip_mm: 0.1\n"
        "    use: isolation\n"
        "  - id: corn_2.0\n"
        "    type: endmill\n"
        "    diameter_mm: 2.0\n"
        "    use: outline\n"
        "drills:\n"
        "  - diameter_mm: 0.8\n",
        encoding="utf-8",
    )
    return gcode


def test_tool_combo_lists_isolation_vbits_and_only_enables_for_isolation_nc(
    app: QApplication, tmp_path: Path
) -> None:
    gcode = _tool_repo(tmp_path)
    panel = _panel(tmp_path)
    emitted: list[str] = []
    panel.load_requested.connect(emitted.append)
    assert panel.tool_combo.count() == 2
    assert panel.tool_combo.currentData() == "vbit_default"
    assert panel.tool_combo.isEnabled()
    panel.operation_buttons[Operation.DRILL].click()
    assert emitted == [str(gcode / "01_drill.nc")]
    assert not panel.tool_combo.isEnabled()
    assert panel.tool_combo.isHidden()
    assert panel.tool_label.isHidden()
    panel.operation_buttons[Operation.ISOLATION_TOP].click()
    assert emitted[-1] == str(gcode / "02_isolation_top.nc")
    assert panel.tool_combo.isEnabled()
    assert not panel.tool_combo.isHidden()
    assert not panel.tool_label.isHidden()


def test_default_tool_uses_standard_nc_and_alt_tool_generates_and_caches(
    app: QApplication, tmp_path: Path
) -> None:
    from tools.cnc_sender.gui.job_tools import GeneratedIsolation

    _tool_repo(tmp_path)
    calls: list[tuple[Path, str, str]] = []
    generated_top = tmp_path / "out" / "isolation_top.nc"
    generated_back = tmp_path / "out" / "isolation_back.nc"

    def fake_generator(repo_root: Path, board_id: str, tool_id: str) -> GeneratedIsolation:
        calls.append((repo_root, board_id, tool_id))
        generated_top.parent.mkdir(parents=True, exist_ok=True)
        generated_top.write_text("G0 X0\n", encoding="utf-8")
        generated_back.write_text("G0 X0\n", encoding="utf-8")
        return GeneratedIsolation(board_id, tool_id, 0.1643, generated_top, generated_back)

    panel = JobPanel(repo_root=tmp_path, tool_generator=fake_generator)
    panel.set_connected(True)
    panel.set_ready(True)
    emitted: list[str] = []
    messages: list[str] = []
    panel.load_requested.connect(emitted.append)
    panel.alert_requested.connect(messages.append)
    assert panel._selected_operation() is Operation.ISOLATION_TOP
    panel.tool_combo.setCurrentIndex(panel.tool_combo.findData("vbit_alt"))
    _wait_until(lambda: bool(emitted) and emitted[-1] == str(generated_top))
    assert calls == [(tmp_path, "alpha", "vbit_alt")]
    assert messages == []
    assert panel.tool_combo.isEnabled()

    panel.operation_buttons[Operation.ISOLATION_BACK].click()
    assert emitted[-1] == str(generated_back)
    assert calls == [(tmp_path, "alpha", "vbit_alt")]


def test_switching_back_to_default_uses_standard_nc(app: QApplication, tmp_path: Path) -> None:
    from tools.cnc_sender.gui.job_tools import GeneratedIsolation

    gcode = _tool_repo(tmp_path)
    generated = tmp_path / "out" / "isolation_top.nc"

    def fake_generator(repo_root: Path, board_id: str, tool_id: str) -> GeneratedIsolation:
        generated.parent.mkdir(parents=True, exist_ok=True)
        generated.write_text("G0 X0\n", encoding="utf-8")
        return GeneratedIsolation(board_id, tool_id, 0.1643, generated, None)

    panel = JobPanel(repo_root=tmp_path, tool_generator=fake_generator)
    panel.set_connected(True)
    panel.set_ready(True)
    emitted: list[str] = []
    panel.load_requested.connect(emitted.append)
    panel.tool_combo.setCurrentIndex(panel.tool_combo.findData("vbit_alt"))
    _wait_until(lambda: bool(emitted) and emitted[-1] == str(generated))
    panel.tool_combo.setCurrentIndex(panel.tool_combo.findData("vbit_default"))
    assert emitted[-1] == str(gcode / "02_isolation_top.nc")


def test_generation_failure_alerts_and_reverts_to_default(
    app: QApplication, tmp_path: Path
) -> None:
    from tools.cnc_sender.gui.job_tools import JobToolError

    gcode = _tool_repo(tmp_path)

    def fake_generator(repo_root: Path, board_id: str, tool_id: str) -> object:
        raise JobToolError("pcb2gcode упал")

    panel = JobPanel(repo_root=tmp_path, tool_generator=fake_generator)  # type: ignore[arg-type]
    panel.set_connected(True)
    panel.set_ready(True)
    emitted: list[str] = []
    messages: list[str] = []
    panel.load_requested.connect(emitted.append)
    panel.alert_requested.connect(messages.append)
    panel.tool_combo.setCurrentIndex(panel.tool_combo.findData("vbit_alt"))
    _wait_until(lambda: bool(messages) and panel.tool_combo.currentData() == "vbit_default")
    assert "pcb2gcode упал" in messages[-1]
    assert emitted[-1] == str(gcode / "02_isolation_top.nc")
    assert panel.tool_combo.isEnabled()


def test_controls_are_disabled_while_generation_runs(app: QApplication, tmp_path: Path) -> None:
    import threading

    from tools.cnc_sender.gui.job_tools import GeneratedIsolation

    _tool_repo(tmp_path)
    generated = tmp_path / "out" / "isolation_top.nc"
    started = threading.Event()
    release = threading.Event()

    def fake_generator(repo_root: Path, board_id: str, tool_id: str) -> GeneratedIsolation:
        started.set()
        release.wait(3.0)
        generated.parent.mkdir(parents=True, exist_ok=True)
        generated.write_text("G0 X0\n", encoding="utf-8")
        return GeneratedIsolation(board_id, tool_id, 0.1643, generated, None)

    panel = JobPanel(repo_root=tmp_path, tool_generator=fake_generator)
    panel.set_connected(True)
    panel.set_ready(True)
    emitted: list[str] = []
    panel.load_requested.connect(emitted.append)
    panel.tool_combo.setCurrentIndex(panel.tool_combo.findData("vbit_alt"))
    try:
        assert started.wait(2.0)
        assert panel.lines_label.text() == "Генерация NC…"
        assert not panel.tool_combo.isEnabled()
        assert all(not button.isEnabled() for button in panel.operation_buttons.values())
        assert not panel.board_combo.isEnabled()
        assert not panel.refresh_button.isEnabled()
        assert not panel.run_button.isEnabled()
    finally:
        release.set()
    _wait_until(lambda: bool(emitted) and emitted[-1] == str(generated))
    assert panel.tool_combo.isEnabled()


def test_running_job_disables_tool_combo_and_board_change_resets_default(
    app: QApplication, tmp_path: Path
) -> None:
    from tools.cnc_sender.gui.job_tools import GeneratedIsolation

    _tool_repo(tmp_path)
    alternate = tmp_path / "boards" / "beta"
    (alternate / "gcode").mkdir(parents=True)
    (alternate / "board.yaml").write_text("machine: test\n", encoding="utf-8")
    (alternate / "gcode" / "01_isolation_top.nc").write_text("G0 X0\n", encoding="utf-8")
    generated = tmp_path / "out" / "isolation_top.nc"

    def fake_generator(repo_root: Path, board_id: str, tool_id: str) -> GeneratedIsolation:
        generated.parent.mkdir(parents=True, exist_ok=True)
        generated.write_text("G0 X0\n", encoding="utf-8")
        return GeneratedIsolation(board_id, tool_id, 0.1643, generated, None)

    panel = JobPanel(repo_root=tmp_path, tool_generator=fake_generator)
    panel.set_connected(True)
    panel.set_ready(True)
    emitted: list[str] = []
    panel.load_requested.connect(emitted.append)
    panel.tool_combo.setCurrentIndex(panel.tool_combo.findData("vbit_alt"))
    _wait_until(lambda: bool(emitted) and emitted[-1] == str(generated))
    assert panel.tool_combo.isEnabled()
    panel.update_job(JobState(status="running", line_count=10, lines_sent=1))
    assert not panel.tool_combo.isEnabled()
    panel.update_job(JobState(status="completed", line_count=10, lines_sent=10))
    assert panel.tool_combo.isEnabled()
    panel.board_combo.setCurrentIndex(panel.board_combo.findData("beta"))
    assert panel.tool_combo.currentData() == "vbit_default"
