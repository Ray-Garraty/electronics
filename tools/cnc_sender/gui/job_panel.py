"""NC job panel: load a file, run it, watch progress and read alerts."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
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
from tools.cnc_sender.job import (
    ENGRAVING_DEPTH_DEFAULT_PERCENT,
    ENGRAVING_DEPTH_MAX_PERCENT,
    ENGRAVING_DEPTH_MIN_PERCENT,
    JobPlan,
    JobResult,
    engraving_base_z_mm,
)
from tools.cnc_sender.state import JobState

_FOLDER_SVG = """\
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"
 fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"/>
</svg>
"""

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


class JobPanel(QWidget):
    load_requested = Signal(str)
    start_requested = Signal(bool)
    pause_requested = Signal()
    resume_requested = Signal()
    stop_requested = Signal()
    depth_percent_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.open_dialog: Callable[[], str | None] | None = None
        self._connected = False
        self._busy = False
        self._ready = False
        self._loaded = False
        self._map_available = False
        self._engraving_depth = False
        self._syncing_depth = False
        self._status = "idle"
        self.file_label = QLabel("файл не загружен")
        self.lines_label = QLabel("")
        self.lines_label.setVisible(False)
        color = self.palette().color(QPalette.ColorRole.ButtonText).name()
        folder_icon = svg_icon(_FOLDER_SVG, 20, color)
        self._play_icon = svg_icon(_PLAY_SVG, 20, color)
        self._stop_icon = svg_icon(_STOP_SVG, 20, color)
        self._pause_icon = svg_icon(_PAUSE_SVG, 20, color)
        self.load_button = QPushButton()
        self.load_button.setIcon(folder_icon)
        self.load_button.setToolTip("Загрузить NC")
        self.run_button = QPushButton()
        self.run_button.setIcon(self._play_icon)
        self.run_button.setToolTip("Старт")
        self.pause_button = QPushButton()
        self.pause_button.setIcon(self._pause_icon)
        self.pause_button.setToolTip("Пауза")
        for button in (self.load_button, self.run_button, self.pause_button):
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
        self.load_button.clicked.connect(self._choose_file)
        self.run_button.clicked.connect(self._on_run_clicked)
        self.pause_button.clicked.connect(self._on_pause_clicked)
        forms = QGridLayout()
        forms.addWidget(QLabel("Файл"), 0, 0)
        forms.addWidget(self.file_label, 0, 1, 1, 3)
        forms.addWidget(self.lines_label, 1, 0, 1, 4)
        buttons = QHBoxLayout()
        buttons.addWidget(self.load_button)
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
        self.file_label.setText(str(plan.path))
        self.lines_label.setText(f"{plan.line_count} строк")
        self.lines_label.setVisible(True)
        self.progress.setVisible(True)
        self._apply_state()

    def reset(self) -> None:
        """Clear loaded job, map availability and use_map after a disconnect/loss."""
        self._loaded = False
        self._map_available = False
        self._engraving_depth = False
        self._reset_depth()
        self._status = "idle"
        self.use_map.setChecked(False)
        self.file_label.setText("файл не загружен")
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

    def _choose_file(self) -> None:
        path = self.open_dialog() if self.open_dialog is not None else self._ask_path()
        if path:
            self.load_requested.emit(path)

    def _ask_path(self) -> str | None:
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Выберите NC-файл",
            "",
            "G-code (*.nc *.gcode *.tap *.ngc);;Все файлы (*)",
        )
        return path or None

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
        self.load_button.setEnabled(base and not running)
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
