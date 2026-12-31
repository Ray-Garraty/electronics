"""NC job panel: load a file, run it, watch progress and read alerts."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPalette, QShowEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QProgressBar,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.gui.controls import SLIDER_STYLE, NumberField, SmoothSlider
from tools.cnc_sender.gui.icons import svg_icon
from tools.cnc_sender.gui.job_sources import list_boards, list_nc_files
from tools.cnc_sender.job import (
    ENGRAVING_DEPTH_DEFAULT_PERCENT,
    ENGRAVING_DEPTH_MAX_PERCENT,
    ENGRAVING_DEPTH_MIN_PERCENT,
    JobPlan,
    JobResult,
    engraving_base_z_mm,
)
from tools.cnc_sender.runtime import find_repo_root
from tools.cnc_sender.state import JobState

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

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        repo_root: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.repo_root = find_repo_root() if repo_root is None else repo_root
        self._connected = False
        self._busy = False
        self._ready = False
        self._loaded = False
        self._map_available = False
        self._engraving_depth = False
        self._syncing_depth = False
        self._syncing_sources = False
        self._board_count = 0
        self._file_count = 0
        self._status = "idle"
        self.board_combo = _JobComboBox()
        self.file_combo = _JobComboBox()
        self.refresh_button = QPushButton("Обновить")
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
        self.alerts = QListWidget()
        self.alerts.setMaximumHeight(110)
        self.board_combo.currentIndexChanged.connect(self._on_board_changed)
        self.file_combo.currentIndexChanged.connect(self._on_file_changed)
        self.board_combo.popup_opening.connect(self.refresh_sources)
        self.file_combo.popup_opening.connect(self.refresh_sources)
        self.refresh_button.clicked.connect(self.refresh_sources)
        self.run_button.clicked.connect(self._on_run_clicked)
        self.pause_button.clicked.connect(self._on_pause_clicked)
        forms = QGridLayout()
        forms.addWidget(QLabel("Плата"), 0, 0)
        forms.addWidget(self.board_combo, 0, 1)
        forms.addWidget(self.refresh_button, 0, 2)
        forms.addWidget(QLabel("NC-файл"), 1, 0)
        forms.addWidget(self.file_combo, 1, 1, 1, 2)
        forms.addWidget(self.lines_label, 2, 0, 1, 3)
        buttons = QHBoxLayout()
        buttons.addWidget(self.run_button)
        buttons.addWidget(self.pause_button)
        buttons.addStretch(1)
        depth_row = QHBoxLayout()
        depth_title = QLabel("Глубина Z, %")
        depth_title.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        depth_row.addWidget(depth_title)
        depth_row.addWidget(self.depth_slider, 1)
        depth_row.addWidget(self.depth_field)
        layout = QVBoxLayout(self)
        layout.addLayout(forms)
        layout.addLayout(buttons)
        layout.addLayout(depth_row)
        layout.addWidget(self.use_map)
        layout.addWidget(self.progress)
        layout.addWidget(QLabel("Сообщения из файла"))
        layout.addWidget(self.alerts)
        self.refresh_sources()
        self._apply_state()

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        self.refresh_sources()

    def refresh_sources(self) -> None:
        """Rescan boards and NC files while preserving the current selection."""
        preferred_board = self.board_combo.currentData()
        preferred_file = self.file_combo.currentData()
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
            self._fill_files(preferred_file if isinstance(preferred_file, str) else "")
        finally:
            self._syncing_sources = False
        self._apply_state()

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._apply_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._apply_state()

    def set_ready(self, ready: bool) -> None:
        self._ready = ready
        self._apply_state()

    def set_loaded(self, plan: JobPlan) -> None:
        self._loaded = True
        self._engraving_depth = engraving_base_z_mm(plan) is not None
        self._reset_depth()
        self.lines_label.setText(f"{plan.line_count} строк")
        self.lines_label.setVisible(True)
        self.progress.setVisible(True)
        self._select_loaded_file(plan.path)
        self._apply_state()

    def reset(self) -> None:
        """Clear loaded job, map availability and use_map after a disconnect/loss."""
        self._loaded = False
        self._map_available = False
        self._engraving_depth = False
        self._reset_depth()
        self._status = "idle"
        self.use_map.setChecked(False)
        self.lines_label.setText("")
        self.lines_label.setVisible(False)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        self._apply_state()

    def set_map_available(self, available: bool) -> None:
        self._map_available = available
        if not available:
            self.use_map.setChecked(False)
        self._apply_state()

    def update_job(self, job: JobState) -> None:
        self._status = job.status
        self.progress.setRange(0, max(job.line_count, 1))
        self.progress.setValue(min(job.lines_sent, max(job.line_count, 1)))
        self._apply_state()

    def set_progress(self, done: int, total: int) -> None:
        maximum = max(total, 1)
        self.progress.setRange(0, maximum)
        self.progress.setValue(min(done, maximum))

    def update_result(self, result: JobResult) -> None:
        outcome = result.outcome
        self.alerts.addItem(f"задание: {outcome} {result.reason}".strip())

    def add_alert(self, text: str) -> None:
        self.alerts.addItem(text)

    def _on_board_changed(self, _index: int) -> None:
        if self._syncing_sources:
            return
        self._syncing_sources = True
        try:
            self._fill_files("")
        finally:
            self._syncing_sources = False
        self._apply_state()

    def _on_file_changed(self, _index: int) -> None:
        if self._syncing_sources:
            return
        path = self.file_combo.currentData()
        if isinstance(path, str) and path:
            self.load_requested.emit(path)

    def _fill_files(self, preferred_file: str) -> None:
        board_id = self.board_combo.currentData()
        files = (
            list_nc_files(self.repo_root, board_id)
            if isinstance(board_id, str) and board_id
            else ()
        )
        self._file_count = len(files)
        self.file_combo.clear()
        if not files:
            self.file_combo.addItem("Нет NC-файлов", "")
            self.file_combo.setCurrentIndex(0)
            return
        self.file_combo.addItem("Выберите NC-файл", "")
        for path in files:
            self.file_combo.addItem(path.name, str(path))
        file_index = self.file_combo.findData(preferred_file) if preferred_file else -1
        self.file_combo.setCurrentIndex(max(file_index, 0))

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

    def _emit_start(self) -> None:
        self.start_requested.emit(self.use_map.isChecked())

    def _on_run_clicked(self) -> None:
        if self._status in {"running", "paused"}:
            self.stop_requested.emit()
        else:
            self._emit_start()

    def _on_pause_clicked(self) -> None:
        if self._status == "paused":
            self.resume_requested.emit()
        elif self._status == "running":
            self.pause_requested.emit()

    def _apply_state(self) -> None:
        base = self._connected and not self._busy
        running = self._status in {"running", "paused"} or self._busy
        job_running = self._status in {"running", "paused"}
        self.board_combo.setEnabled(base and not running and self._board_count > 0)
        self.file_combo.setEnabled(base and not running and self._file_count > 0)
        self.refresh_button.setEnabled(base and not running)
        start_allowed = base and self._ready and self._loaded and not running
        stop_allowed = self._connected and job_running
        self.run_button.setEnabled(start_allowed or stop_allowed)
        self.run_button.setIcon(self._stop_icon if job_running else self._play_icon)
        self.run_button.setToolTip("Стоп" if job_running else "Старт")
        paused = self._status == "paused"
        self.pause_button.setEnabled(self._connected and job_running)
        self.pause_button.setIcon(self._play_icon if paused else self._pause_icon)
        self.pause_button.setToolTip("Продолжить" if paused else "Пауза")
        use_map = base and self._ready and not running and self._map_available
        self.use_map.setEnabled(use_map)
        if not use_map:
            self.use_map.setChecked(False)
        depth_enabled = self._connected and self._engraving_depth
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
