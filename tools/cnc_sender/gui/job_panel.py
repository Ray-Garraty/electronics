"""NC job panel: load a file, run it, and watch progress."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPalette, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.gui.controls import SLIDER_STYLE, NumberField, SmoothSlider
from tools.cnc_sender.gui.eta import ETA_PLACEHOLDER, EtaTracker, format_mmss
from tools.cnc_sender.gui.icons import svg_icon
from tools.cnc_sender.gui.job_sources import list_boards, list_nc_files
from tools.cnc_sender.gui.job_tools import (
    GeneratedIsolation,
    VBitOption,
    default_tool_id,
    generate_board_nc,
    generate_isolation_job,
    has_approved_routing,
    isolation_side,
    list_isolation_tools,
    supports_height_map,
)
from tools.cnc_sender.job import (
    ENGRAVING_DEPTH_DEFAULT_PERCENT,
    ENGRAVING_DEPTH_MAX_PERCENT,
    ENGRAVING_DEPTH_MIN_PERCENT,
    JobPlan,
    engraving_base_z_mm,
)
from tools.cnc_sender.runtime import find_repo_root
from tools.cnc_sender.state import JobState

_ETA_RENDER_INTERVAL_S = 3.0

_PLAY_SVG = """\
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
<path d="M8 5v14l11-7z" fill="{color}"/>
</svg>
"""

_STOP_SVG = """\
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
<rect x="6" y="6" width="12" height="12" rx="1" fill="{color}"/>
</svg>
"""

_PAUSE_SVG = """\
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
<rect x="7" y="5" width="3.5" height="14" rx="1" fill="{color}"/>
<rect x="13.5" y="5" width="3.5" height="14" rx="1" fill="{color}"/>
</svg>
"""


class _JobComboBox(QComboBox):
    popup_opening = Signal()

    def showPopup(self) -> None:  # noqa: N802 - Qt override
        self.popup_opening.emit()
        super().showPopup()


class JobPanel(QWidget):
    load_requested = Signal(str)
    start_requested = Signal(bool)
    pause_requested = Signal()
    resume_requested = Signal()
    stop_requested = Signal()
    depth_percent_changed = Signal(int)
    generation_finished = Signal(object)
    alert_requested = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        repo_root: Path | None = None,
        tool_generator: Callable[[Path, str, str], GeneratedIsolation] | None = None,
        board_generator: Callable[[Path, str], object] | None = None,
    ) -> None:
        super().__init__(parent)
        self.repo_root = find_repo_root() if repo_root is None else repo_root
        self._connected = False
        self._busy = False
        self._ready = False
        self._loaded = False
        self._loaded_path: Path | None = None
        self._loaded_sha256 = None
        self._map_available = False
        self._map_operation_allowed = True
        self._engraving_depth = False
        self._syncing_depth = False
        self._syncing_sources = False
        self._board_count = 0
        self._file_count = 0
        self._tool_count = 0
        self._tool_syncing = False
        self._tool_id = ""
        self._default_tool_id: str | None = None
        self._previous_tool_id = ""
        self._tools_by_id: dict[str, VBitOption] = {}
        self._generating = False
        self._generation_token = 0
        self._pending_generation: tuple[str, str, str] | None = None
        self._pending_board_generation: str | None = None
        self._generated: dict[tuple[str, str], GeneratedIsolation] = {}
        self._tool_generator = generate_isolation_job if tool_generator is None else tool_generator
        self._board_generator = generate_board_nc if board_generator is None else board_generator
        self._status = "idle"
        self._pending_control: str | None = None
        self._clock: Callable[[], float] = time.monotonic
        self._eta = EtaTracker(clock=lambda: self._clock(), formatter=format_mmss)
        self._eta_rendered_at: float | None = None
        self._loaded_sha256: str | None = None
        self.board_combo = _JobComboBox()
        self.file_combo = _JobComboBox()
        self.file_combo.setPlaceholderText("—")
        self.tool_combo = _JobComboBox()
        self.tool_combo.setToolTip("V-фреза из реестра станка")
        self.refresh_button = QPushButton("Обновить")
        self.generate_button = QPushButton("Сгенерировать")
        self.lines_label = QLabel("")
        self.lines_label.setVisible(False)
        color = self.palette().color(QPalette.ColorRole.ButtonText).name()
        self._play_icon = svg_icon(_PLAY_SVG, 20, color)
        self._stop_icon = svg_icon(_STOP_SVG, 20, color)
        self._pause_icon = svg_icon(_PAUSE_SVG, 20, color)
        self.run_button = QPushButton()
        self.run_button.setIcon(self._play_icon)
        self.run_button.setToolTip("Старт")
        self.pause_button = QPushButton()
        self.pause_button.setIcon(self._pause_icon)
        self.pause_button.setToolTip("Пауза")
        for button in (self.run_button, self.pause_button):
            button.setFixedSize(36, 36)
            button.setIconSize(QSize(20, 20))
        self.depth_slider = SmoothSlider(Qt.Orientation.Horizontal)
        self.depth_slider.setRange(ENGRAVING_DEPTH_MIN_PERCENT, ENGRAVING_DEPTH_MAX_PERCENT)
        self.depth_slider.setValue(ENGRAVING_DEPTH_DEFAULT_PERCENT)
        self.depth_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.depth_slider.setTickInterval(10)
        self.depth_slider.setSingleStep(1)
        self.depth_slider.setPageStep(5)
        self.depth_slider.setStyleSheet(SLIDER_STYLE)
        self.depth_slider.setMinimumHeight(28)
        self.depth_field = NumberField()
        self.depth_field.returnPressed.connect(self._apply_depth_field)
        self.depth_field.editingFinished.connect(self._apply_depth_field)
        self.depth_slider.valueChanged.connect(self._update_depth_field)
        self.depth_slider.valueChanged.connect(self._emit_depth_percent)
        self._update_depth_field(self.depth_slider.value())
        self.use_map = QCheckBox("Учесть карту высот")
        self.use_map.setEnabled(False)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        self.eta = QLabel(ETA_PLACEHOLDER)
        self.eta.setVisible(False)
        self.board_combo.currentIndexChanged.connect(self._on_board_changed)
        self.file_combo.currentIndexChanged.connect(self._on_file_changed)
        self.tool_combo.currentIndexChanged.connect(self._on_tool_changed)
        self.board_combo.popup_opening.connect(self.refresh_sources)
        self.file_combo.popup_opening.connect(self.refresh_sources)
        self.tool_combo.popup_opening.connect(self.refresh_sources)
        self.generation_finished.connect(self._on_generation_finished)
        self.refresh_button.clicked.connect(self.refresh_sources)
        self.generate_button.clicked.connect(self._on_generate_clicked)
        self.run_button.clicked.connect(self._on_run_clicked)
        self.pause_button.clicked.connect(self._on_pause_clicked)
        forms = QGridLayout()
        forms.addWidget(QLabel("Плата"), 0, 0)
        forms.addWidget(self.board_combo, 0, 1)
        forms.addWidget(self.refresh_button, 0, 2)
        forms.addWidget(QLabel("NC-файл"), 1, 0)
        forms.addWidget(self.file_combo, 1, 1)
        forms.addWidget(self.generate_button, 1, 2)
        forms.addWidget(QLabel("V-фреза"), 2, 0)
        forms.addWidget(self.tool_combo, 2, 1, 1, 2)
        forms.setColumnStretch(0, 0)
        forms.setColumnStretch(1, 1)
        forms.setColumnStretch(2, 0)
        depth_row = QHBoxLayout()
        depth_title = QLabel("Глубина Z, %")
        depth_title.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        depth_row.addWidget(depth_title)
        depth_row.addWidget(self.depth_slider, 1)
        depth_row.addWidget(self.depth_field)
        depth_row.addWidget(self.use_map)
        layout = QVBoxLayout(self)
        layout.addLayout(forms)
        layout.addLayout(depth_row)
        buttons = QWidget()
        buttons_layout = QHBoxLayout(buttons)
        buttons_layout.setContentsMargins(0, 0, 0, 0)
        buttons_layout.addWidget(self.run_button)
        buttons_layout.addWidget(self.pause_button)
        progress_row = QHBoxLayout()
        progress_row.addWidget(buttons, 0, Qt.AlignmentFlag.AlignLeft)
        progress_row.addWidget(self.progress, 1)
        progress_row.addWidget(
            self.lines_label,
            0,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        )
        progress_row.addWidget(self.eta)
        layout.addLayout(progress_row)
        layout.addStretch(1)
        self.refresh_sources()
        self._apply_state()

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        self.refresh_sources()

    def refresh_sources(self) -> None:
        """Rescan boards and NC files while preserving the current selection."""
        preferred_board = self.board_combo.currentData()
        preferred_file = self.file_combo.currentData()
        preferred_tool = self.tool_combo.currentData()
        boards = list_boards(self.repo_root)
        self._board_count = len(boards)
        self._syncing_sources = True
        try:
            self.board_combo.clear()
            if boards:
                for board_id in boards:
                    self.board_combo.addItem(board_id, board_id)
                board_index = (
                    self.board_combo.findData(preferred_board)
                    if isinstance(preferred_board, str)
                    else -1
                )
                self.board_combo.setCurrentIndex(max(board_index, 0))
            else:
                self.board_combo.addItem("Платы не найдены", "")
                self.board_combo.setCurrentIndex(0)
            self._fill_tools(preferred_tool if isinstance(preferred_tool, str) else None)
            self._fill_files(preferred_file if isinstance(preferred_file, str) else "")
        finally:
            self._syncing_sources = False
        self._apply_state()

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        if not connected:
            self._pending_control = None
        self._apply_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._apply_state()

    def set_ready(self, ready: bool) -> None:
        self._ready = ready
        self._apply_state()

    def set_loaded(self, plan: JobPlan) -> None:
        self._loaded = True
        self._loaded_path = plan.path
        self._loaded_sha256 = plan.sha256
        self._engraving_depth = engraving_base_z_mm(plan) is not None
        self._reset_depth()
        self.lines_label.setText(f"0 / {plan.line_count}")
        self.lines_label.setVisible(True)
        self._eta.reset()
        self._eta_rendered_at = None
        self.eta.setText(ETA_PLACEHOLDER)
        self.eta.setVisible(True)
        self.progress.setVisible(True)
        self._select_loaded_file(plan.path)
        self._apply_state()

    def reset(self) -> None:
        """Clear loaded job, map availability and use_map after a disconnect/loss."""
        self._cancel_generation()
        self._loaded = False
        self._loaded_path: Path | None = None
        self._loaded_sha256 = None
        self._map_available = False
        self._map_operation_allowed = True
        self._engraving_depth = False
        self._reset_depth()
        self._status = "idle"
        self._pending_control = None
        self.use_map.setChecked(False)
        self.lines_label.setText("")
        self.lines_label.setVisible(False)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        self._eta.reset()
        self._eta_rendered_at = None
        self.eta.setText(ETA_PLACEHOLDER)
        self.eta.setVisible(False)
        self._apply_state()

    def set_map_available(self, available: bool) -> None:
        self._map_available = available
        self.use_map.setChecked(available)
        self._apply_state()

    def _resolve_pending_control(self, status: str) -> None:
        pending = self._pending_control
        if pending is None:
            return
        settled = (
            status not in {"running", "paused"}
            or (pending == "pause" and status == "paused")
            or (pending == "resume" and status == "running")
        )
        if settled:
            self._pending_control = None

    def update_job(self, job: JobState) -> None:
        previous = self._status
        self._status = job.status
        self._resolve_pending_control(job.status)
        if job.status == "running":
            if previous not in {"running", "paused"}:
                self._eta.begin()
                self._eta_rendered_at = None
                self.eta.setText(ETA_PLACEHOLDER)
            elif previous == "paused":
                self._eta.resume()
        elif job.status == "paused":
            self._eta.pause()
        elif job.status in {"aborted", "failed"}:
            self._eta.reset()
            self._eta_rendered_at = None
            self.eta.setText(ETA_PLACEHOLDER)
        if job.status in {"running", "paused"} and job.file_sha256 is not None:
            self._loaded_sha256 = job.file_sha256
        self.progress.setRange(0, max(job.line_count, 1))
        self.progress.setValue(min(job.lines_sent, max(job.line_count, 1)))
        same_job = (
            job.file_sha256 is None
            or self._loaded_sha256 is None
            or job.file_sha256 == self._loaded_sha256
        )
        if job.line_count > 0 and same_job and not self._generating:
            self.lines_label.setText(f"{job.lines_sent} / {job.line_count}")
        self._apply_state()

    def set_progress(self, done: int, total: int) -> None:
        maximum = max(total, 1)
        self.progress.setRange(0, maximum)
        self.progress.setValue(min(done, maximum))
        text = self._eta.update(done, total)
        if total <= 0 or done < 0:
            self._eta_rendered_at = None
            self.eta.setText(text)
            return
        now = self._clock()
        due = self._eta_rendered_at is None or now - self._eta_rendered_at >= _ETA_RENDER_INTERVAL_S
        if due or done >= total:
            self._eta_rendered_at = now
            self.eta.setText(text)

    def _on_board_changed(self, _index: int) -> None:
        if self._syncing_sources:
            return
        self._syncing_sources = True
        try:
            self._fill_tools(None)
            self._fill_files("")
        finally:
            self._syncing_sources = False
        self._apply_state()

    def _on_file_changed(self, _index: int) -> None:
        if self._syncing_sources:
            return
        self._request_selection_load()

    def _on_tool_changed(self, _index: int) -> None:
        if self._tool_syncing:
            return
        tool_id = self.tool_combo.currentData()
        if not isinstance(tool_id, str) or not tool_id or tool_id == self._tool_id:
            return
        self._previous_tool_id = self._tool_id
        self._tool_id = tool_id
        self._request_selection_load()

    def _fill_tools(self, preferred_tool: str | None) -> None:
        board_id = self.board_combo.currentData()
        tools = (
            list_isolation_tools(self.repo_root, board_id)
            if isinstance(board_id, str) and board_id
            else ()
        )
        self._tools_by_id = {tool.id: tool for tool in tools}
        self._tool_count = len(tools)
        self._default_tool_id = default_tool_id(tools)
        self._tool_syncing = True
        self.tool_combo.blockSignals(True)
        try:
            self.tool_combo.clear()
            if not tools:
                self.tool_combo.addItem("Нет V-фрез", "")
                self.tool_combo.setCurrentIndex(0)
                self._tool_id = ""
            else:
                for tool in tools:
                    self.tool_combo.addItem(tool.label, tool.id)
                target = preferred_tool if preferred_tool in self._tools_by_id else None
                if target is None:
                    target = self._default_tool_id or tools[0].id
                self.tool_combo.setCurrentIndex(self.tool_combo.findData(target))
                self._tool_id = target
            self._previous_tool_id = self._tool_id
        finally:
            self.tool_combo.blockSignals(False)
            self._tool_syncing = False

    def _selected_isolation_side(self) -> str | None:
        current = self.file_combo.currentData()
        if not isinstance(current, str) or not current:
            return None
        return isolation_side(Path(current))

    def _uses_generated_nc(self) -> bool:
        return (
            self._selected_isolation_side() is not None
            and bool(self._tool_id)
            and self._tool_id != self._default_tool_id
        )

    def _request_selection_load(self) -> None:
        if self._generating:
            return
        current = self.file_combo.currentData()
        if not isinstance(current, str) or not current:
            return
        path = Path(current)
        side = isolation_side(path)
        if side is not None and self._uses_generated_nc():
            board_id = self.board_combo.currentData()
            if not isinstance(board_id, str) or not board_id or not self._tool_id:
                return
            cached = self._generated.get((board_id, self._tool_id))
            target = None
            if cached is not None:
                target = cached.top_path if side == "top" else cached.back_path
            if target is not None and target.is_file():
                self._emit_load(target)
                return
            self._start_generation(board_id, self._tool_id, side)
            return
        self._emit_load(path)

    def _emit_load(self, path: Path) -> None:
        self._loaded = False
        self._loaded_path = None
        self._engraving_depth = False
        self._reset_depth()
        self._apply_state()
        self.load_requested.emit(str(path))

    def _start_generation(self, board_id: str, tool_id: str, side: str) -> None:
        self._start_generation_worker(
            pending=(board_id, tool_id, side),
            pending_board=None,
            work=lambda: self._tool_generator(self.repo_root, board_id, tool_id),
        )

    def _start_board_generation(self, board_id: str) -> None:
        self._start_generation_worker(
            pending=None,
            pending_board=board_id,
            work=lambda: self._board_generator(self.repo_root, board_id),
        )

    def _start_generation_worker(
        self,
        *,
        pending: tuple[str, str, str] | None,
        pending_board: str | None,
        work: Callable[[], object],
    ) -> None:
        self._generation_token += 1
        token = self._generation_token
        self._generating = True
        self._pending_generation = pending
        self._pending_board_generation = pending_board
        self._loaded = False
        self.lines_label.setText("Генерация NC…")
        self.lines_label.setVisible(True)
        self._apply_state()

        def run() -> None:
            try:
                result = work()
            except Exception as exc:
                detail = str(exc).strip() or exc.__class__.__name__
                self.generation_finished.emit((token, None, detail))
                return
            self.generation_finished.emit((token, result, None))

        threading.Thread(target=run, name="job-nc-generate", daemon=True).start()

    def _on_generation_finished(self, payload: object) -> None:
        if not isinstance(payload, tuple) or len(payload) != 3:
            return
        token, result, error = payload
        if token != self._generation_token:
            return
        self._generating = False
        pending = self._pending_generation
        pending_board = self._pending_board_generation
        self._pending_generation = None
        self._pending_board_generation = None
        if error is not None:
            self._generation_failed(str(error), revert_tool=pending is not None)
            return
        if pending_board is not None:
            self._finish_board_generation(pending_board, result)
            return
        if not isinstance(result, GeneratedIsolation):
            self._generation_failed("генератор вернул неожиданный результат")
            return
        self._generated[(result.board_id, result.tool_id)] = result
        if pending is None:
            self._apply_state()
            return
        board_id, tool_id, side = pending
        current = self.file_combo.currentData()
        current_file = current if isinstance(current, str) and current else ""
        if (
            self.board_combo.currentData() != board_id
            or self._tool_id != tool_id
            or (current_file and isolation_side(Path(current_file)) != side)
        ):
            self._apply_state()
            return
        target = result.top_path if side == "top" else result.back_path
        if target is None or not target.is_file():
            self._generation_failed(f"нет isolation NC для стороны {side}")
            return
        self.lines_label.setVisible(False)
        self._emit_load(target)

    def _finish_board_generation(self, board_id: str, result: object) -> None:
        if not isinstance(result, tuple) or not result:
            self._generation_failed("генератор не вернул NC-файлы", revert_tool=False)
            return
        if self.board_combo.currentData() != board_id:
            self._apply_state()
            return
        self.lines_label.setVisible(False)
        self.refresh_sources()

    def _generation_failed(self, detail: str, *, revert_tool: bool = True) -> None:
        self.lines_label.setText("")
        self.lines_label.setVisible(False)
        self.alert_requested.emit(f"ошибка генерации NC: {detail}")
        if not revert_tool:
            self._loaded = False
            self._apply_state()
            return
        fallback = self._default_tool_id
        if fallback is None and self._previous_tool_id in self._tools_by_id:
            fallback = self._previous_tool_id
        if fallback is not None and fallback in self._tools_by_id:
            self._tool_syncing = True
            self.tool_combo.blockSignals(True)
            try:
                self.tool_combo.setCurrentIndex(self.tool_combo.findData(fallback))
                self._tool_id = fallback
                self._previous_tool_id = fallback
            finally:
                self.tool_combo.blockSignals(False)
                self._tool_syncing = False
            self._request_selection_load()
            return
        self._loaded = False
        self._apply_state()

    def _cancel_generation(self) -> None:
        self._generation_token += 1
        self._generating = False
        self._pending_generation = None
        self._pending_board_generation = None

    def _fill_files(self, preferred_file: str) -> None:
        board_id = self.board_combo.currentData()
        has_board = isinstance(board_id, str) and bool(board_id)
        files = list_nc_files(self.repo_root, board_id) if has_board else ()
        self._file_count = len(files)
        self.file_combo.clear()
        self.generate_button.setVisible(has_board and not files)
        if not files:
            self.file_combo.addItem("Нет NC-файлов", "")
            self.file_combo.setCurrentIndex(0)
            return
        for path in files:
            self.file_combo.addItem(path.name, str(path))
        file_index = self.file_combo.findData(preferred_file) if preferred_file else -1
        self.file_combo.setCurrentIndex(file_index)

    def _select_loaded_file(self, path: Path) -> None:
        target = path.resolve()
        selected = -1
        for index in range(self.file_combo.count()):
            data = self.file_combo.itemData(index)
            if not isinstance(data, str) or not data:
                continue
            if Path(data).resolve() == target:
                selected = index
                break
        if selected < 0:
            return
        self._syncing_sources = True
        try:
            self.file_combo.setCurrentIndex(selected)
        finally:
            self._syncing_sources = False

    def _active_nc_path(self) -> Path | None:
        if self._loaded_path is not None:
            return self._loaded_path
        current = self.file_combo.currentData()
        return Path(current) if isinstance(current, str) and current else None

    def _height_map_allowed(self) -> bool:
        path = self._active_nc_path()
        return path is None or supports_height_map(path)

    def _emit_start(self) -> None:
        self.start_requested.emit(self.use_map.isChecked() and self._height_map_allowed())

    def _on_run_clicked(self) -> None:
        if self._status in {"running", "paused"}:
            self.stop_requested.emit()
        else:
            self.run_button.setEnabled(False)
            self._emit_start()

    def _on_pause_clicked(self) -> None:
        if self._pending_control is not None:
            return
        if self._status == "paused":
            self._pending_control = "resume"
            self._apply_state()
            self.resume_requested.emit()
        elif self._status == "running":
            self._pending_control = "pause"
            self._apply_state()
            self.pause_requested.emit()

    def _on_generate_clicked(self) -> None:
        if self._generating:
            return
        board_id = self.board_combo.currentData()
        if not isinstance(board_id, str) or not board_id:
            return
        if not has_approved_routing(self.repo_root, board_id):
            self.alert_requested.emit("Сначала утвердите трассировку платы (G5).")
            return
        self._start_board_generation(board_id)

    def _apply_state(self) -> None:
        base = self._connected and not self._busy
        running = self._status in {"running", "paused"} or self._busy
        job_running = self._status in {"running", "paused"}
        controls = base and not running and not self._generating
        self.board_combo.setEnabled(controls and self._board_count > 0)
        self.file_combo.setEnabled(controls and self._file_count > 0)
        self.refresh_button.setEnabled(controls)
        self.generate_button.setEnabled(controls and self._file_count == 0)
        tool_enabled = (
            controls and self._tool_count > 0 and self._selected_isolation_side() is not None
        )
        self.tool_combo.setEnabled(tool_enabled)
        start_allowed = controls and self._ready and self._loaded
        stop_allowed = self._connected and job_running
        self.run_button.setEnabled(start_allowed or stop_allowed)
        self.run_button.setIcon(self._stop_icon if job_running else self._play_icon)
        self.run_button.setToolTip("Стоп" if job_running else "Старт")
        paused = self._status == "paused"
        self.pause_button.setEnabled(
            self._connected and job_running and self._pending_control is None
        )
        self.pause_button.setIcon(self._play_icon if paused else self._pause_icon)
        self.pause_button.setToolTip("Продолжить" if paused else "Пауза")
        map_allowed = self._height_map_allowed()
        map_usable = self._ready and self._map_available and map_allowed
        self.use_map.setEnabled(controls and map_usable)
        if not self._map_available or not map_allowed:
            self.use_map.setChecked(False)
        elif not self._map_operation_allowed:
            self.use_map.setChecked(True)
        self._map_operation_allowed = map_allowed
        depth_enabled = self._connected and self._engraving_depth and not self._generating
        self.depth_slider.setEnabled(depth_enabled)
        self.depth_field.setEnabled(depth_enabled)

    def _reset_depth(self) -> None:
        self._syncing_depth = True
        self.depth_slider.blockSignals(True)
        self.depth_slider.setValue(ENGRAVING_DEPTH_DEFAULT_PERCENT)
        self.depth_field.setText(str(ENGRAVING_DEPTH_DEFAULT_PERCENT))
        self.depth_slider.blockSignals(False)
        self._syncing_depth = False

    def _update_depth_field(self, value: int) -> None:
        self.depth_field.setText(str(value))

    def _apply_depth_field(self) -> None:
        text = self.depth_field.text().strip()
        if text.isdigit():
            value = min(
                max(int(text), ENGRAVING_DEPTH_MIN_PERCENT),
                ENGRAVING_DEPTH_MAX_PERCENT,
            )
            self.depth_slider.setValue(value)
        self.depth_field.setText(str(self.depth_slider.value()))

    def _emit_depth_percent(self, value: int) -> None:
        if self._syncing_depth or not self._engraving_depth:
            return
        self.depth_percent_changed.emit(value)


__all__ = ["JobPanel"]
