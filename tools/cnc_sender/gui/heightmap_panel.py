"""Height-map panel: probe-point settings, the probe run and the value table."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.gui.dialogs import ask_confirmation
from tools.cnc_sender.mapfile import CandleMap
from tools.cnc_sender.probe import (
    DEFAULT_RETRACT_MM,
    MAX_RETRACT_MM,
    MIN_RETRACT_MM,
    Border,
)

_CONFIRM = "Щупы подключены? Положение выставлено?"
_OUTLIER_YELLOW = QColor(Qt.GlobalColor.yellow)
_OUTLIER_RED = QColor(Qt.GlobalColor.red)
_WARNING_RESIDUAL_MM = 0.02
_CRITICAL_RESIDUAL_MM = 0.05
_ETA_PLACEHOLDER = "ETA: —"
_ETA_MIN_ELAPSED_S = 10.0
_ETA_MAX_REASONABLE_S = 3600.0
_ETA_SAMPLE_LIMIT = 8


class HeightmapPanel(QWidget):
    probe_requested = Signal(int, int, int)
    load_map_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.confirm: Callable[[str], bool] | None = None
        self.save_dialog: Callable[[], str | None] | None = None
        self.open_dialog: Callable[[], str | None] | None = None
        self._connected = False
        self._busy = False
        self._ready = False
        self._job_available = False
        self._clock: Callable[[], float] = time.monotonic
        self._eta_started_at: float | None = None
        self._eta_samples: list[tuple[float, int]] = []
        self._eta_done = 0
        self.x_points = QSpinBox()
        self.x_points.setRange(2, 500)
        self.x_points.setValue(2)
        self.y_points = QSpinBox()
        self.y_points.setRange(2, 500)
        self.y_points.setValue(2)
        self.retract_mm = QSpinBox()
        self.retract_mm.setRange(MIN_RETRACT_MM, MAX_RETRACT_MM)
        self.retract_mm.setValue(DEFAULT_RETRACT_MM)
        self.retract_mm.setToolTip("Подъём оси Z вверх от точки касания с заготовкой")
        self.map_path = QLineEdit()
        self.map_path.setReadOnly(True)
        self.quality = QLineEdit()
        self.quality.setReadOnly(True)
        self.choose_path = QPushButton("Сохранить как…")
        self.probe_button = QPushButton("Создать")
        self.load_button = QPushButton("Загрузить карту")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.eta = QLabel(_ETA_PLACEHOLDER)
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.quality.setText("—")
        self.choose_path.clicked.connect(self._choose_save_path)
        self.probe_button.clicked.connect(self.request_probe)
        self.load_button.clicked.connect(self._choose_open_path)
        self.x_points.valueChanged.connect(self._grid_points_changed)
        self.y_points.valueChanged.connect(self._grid_points_changed)
        settings = QGridLayout()
        settings.addWidget(QLabel("Точек по X"), 0, 0)
        settings.addWidget(self.x_points, 0, 1)
        settings.addWidget(QLabel("Точек по Y"), 0, 2)
        settings.addWidget(self.y_points, 0, 3)
        settings.addWidget(QLabel("Отъезд по Z вверх, мм"), 1, 0)
        settings.addWidget(self.retract_mm, 1, 1)
        settings.addWidget(QLabel("Файл карты"), 2, 0)
        settings.addWidget(self.map_path, 2, 1, 1, 2)
        settings.addWidget(self.choose_path, 2, 3)
        settings.addWidget(QLabel("Качество карты"), 3, 0)
        settings.addWidget(self.quality, 3, 1, 1, 3)
        buttons = QHBoxLayout()
        buttons.addWidget(self.probe_button)
        buttons.addWidget(self.load_button)
        layout = QVBoxLayout(self)
        progress_row = QHBoxLayout()
        progress_row.addWidget(self.progress, 1)
        progress_row.addWidget(self.eta)
        layout.addLayout(settings)
        layout.addLayout(buttons)
        layout.addLayout(progress_row)
        layout.addWidget(self.table, 1)
        self._reset_table()
        self._apply_state()

    def grid_points(self) -> tuple[int, int]:
        return (self.x_points.value(), self.y_points.value())

    def set_grid_points(self, x_points: int, y_points: int) -> None:
        self.x_points.setValue(x_points)
        self.y_points.setValue(y_points)

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._apply_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._apply_state()

    def set_ready(self, ready: bool) -> None:
        self._ready = ready
        self._apply_state()

    def set_job_available(self, available: bool) -> None:
        self._job_available = available
        self._apply_state()

    def set_progress(self, done: int, total: int) -> None:
        maximum = max(total, 1)
        self.progress.setRange(0, maximum)
        self.progress.setValue(min(done, maximum))
        if total <= 0 or done < 0:
            self.reset_eta()
            return
        now = self._clock()
        if self._eta_started_at is None:
            self._eta_started_at = now
            self._eta_samples = [(now, 0)]
        if done > self._eta_done:
            self._eta_done = done
            self._eta_samples.append((now, done))
            if len(self._eta_samples) > _ETA_SAMPLE_LIMIT:
                self._eta_samples = self._eta_samples[-_ETA_SAMPLE_LIMIT:]
        self._update_eta(now, done, total)

    def reset_eta(self) -> None:
        self._eta_started_at = None
        self._eta_samples = []
        self._eta_done = 0
        self.eta.setText(_ETA_PLACEHOLDER)

    def _update_eta(self, now: float, done: int, total: int) -> None:
        if (
            self._eta_started_at is None
            or done <= 0
            or now - self._eta_started_at < _ETA_MIN_ELAPSED_S
        ):
            self.eta.setText(_ETA_PLACEHOLDER)
            return
        if done >= total:
            self.eta.setText("ETA: 0 с")
            return
        if len(self._eta_samples) < 2:
            self.eta.setText(_ETA_PLACEHOLDER)
            return
        anchor_time, anchor_done = self._eta_samples[0]
        span_done = done - anchor_done
        span_time = now - anchor_time
        if span_done <= 0 or span_time <= 0:
            self.eta.setText(_ETA_PLACEHOLDER)
            return
        eta_seconds = (total - done) * span_time / span_done
        if not math.isfinite(eta_seconds) or eta_seconds > _ETA_MAX_REASONABLE_S:
            self.eta.setText(_ETA_PLACEHOLDER)
            return
        self.eta.setText(f"ETA: {_format_duration(eta_seconds)}")

    def show_map(self, heightmap: CandleMap) -> None:
        if heightmap.path is not None:
            self.map_path.setText(str(heightmap.path))
        self._prepare_table(
            heightmap.grid_x,
            heightmap.grid_y,
            [
                _axis_label(
                    heightmap.border_x, heightmap.border_width, heightmap.grid_x, index, "X"
                )
                for index in range(heightmap.grid_x)
            ],
            [
                _axis_label(
                    heightmap.border_y, heightmap.border_height, heightmap.grid_y, index, "Y"
                )
                for index in range(heightmap.grid_y)
            ],
        )
        for row, values in enumerate(heightmap.values):
            for column, value in enumerate(values):
                self._set_cell(row, column, value)
        self.quality.setText(_quality_text(heightmap.grid_x, heightmap.grid_y, heightmap.values))
        self._apply_outlier_colors(heightmap)

    def _apply_outlier_colors(self, heightmap: CandleMap) -> None:
        if heightmap.grid_x < 3 or heightmap.grid_y < 3:
            return
        located = [
            (float(column), float(row), float(value), row, column)
            for row, row_values in enumerate(heightmap.values)
            for column, value in enumerate(row_values)
            if math.isfinite(value)
        ]
        if len(located) < 3:
            return
        points = [(x, y, z) for x, y, z, _row, _column in located]
        mean_z = sum(z for _x, _y, z in points) / len(points)
        residuals = _plane_residuals(points, mean_z)
        for (_x, _y, _z, row, column), residual in zip(located, residuals, strict=True):
            item = self.table.item(self._display_row(row), column)
            if item is None:
                continue
            magnitude = abs(residual)
            if magnitude > _CRITICAL_RESIDUAL_MM:
                item.setForeground(QBrush(_OUTLIER_RED))
            elif magnitude > _WARNING_RESIDUAL_MM:
                item.setForeground(QBrush(_OUTLIER_YELLOW))
            else:
                item.setForeground(QBrush())

    def prepare_map(self, grid_x: int, grid_y: int, border: Border) -> None:
        self._prepare_table(
            grid_x,
            grid_y,
            [_axis_label(border.x, border.width, grid_x, index, "X") for index in range(grid_x)],
            [_axis_label(border.y, border.height, grid_y, index, "Y") for index in range(grid_y)],
        )
        self._eta_started_at = self._clock()
        self._eta_samples = [(self._eta_started_at, 0)]

    def set_point(self, row: int, column: int, delta: float) -> None:
        if 0 <= row < self.table.rowCount() and 0 <= column < self.table.columnCount():
            self._set_cell(row, column, delta)

    def _grid_points_changed(self, _value: int) -> None:
        self._reset_table()

    def _reset_table(self) -> None:
        grid_x, grid_y = self.grid_points()
        self._prepare_table(
            grid_x,
            grid_y,
            [str(index + 1) for index in range(grid_x)],
            [str(index + 1) for index in range(grid_y)],
        )

    def _prepare_table(
        self,
        grid_x: int,
        grid_y: int,
        x_labels: list[str],
        y_labels: list[str],
    ) -> None:
        self.table.clear()
        self.table.setRowCount(grid_y)
        self.table.setColumnCount(grid_x)
        self.table.setHorizontalHeaderLabels(x_labels)
        self.table.setVerticalHeaderLabels(list(reversed(y_labels)))
        self.quality.setText("—")
        self.reset_eta()
        for row in range(grid_y):
            for column in range(grid_x):
                self._set_cell(row, column, None)

    def _display_row(self, row: int) -> int:
        return self.table.rowCount() - 1 - row

    def _set_cell(self, row: int, column: int, value: float | None) -> None:
        text = "—" if value is None or value != value else _cell(value)
        display_row = self._display_row(row)
        item = self.table.item(display_row, column)
        if item is None:
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(display_row, column, item)
            return
        item.setText(text)

    def request_probe(self) -> None:
        if not self.probe_button.isEnabled():
            return
        if not self._ask(_CONFIRM):
            return
        self.probe_requested.emit(
            self.x_points.value(), self.y_points.value(), self.retract_mm.value()
        )

    def _choose_save_path(self) -> None:
        path = self.ask_save_path()
        if path:
            self.map_path.setText(path)

    def ask_save_path(self) -> str | None:
        if self.save_dialog is not None:
            return self.save_dialog()
        default = self.map_path.text().strip() or "surface.map"
        path, _selected = QFileDialog.getSaveFileName(
            self, "Карта высот", default, "Candle map (*.map)"
        )
        return path or None

    def _choose_open_path(self) -> None:
        path = self.open_dialog() if self.open_dialog is not None else self._ask_open_path()
        if path:
            self.load_map_requested.emit(path)

    def _ask_open_path(self) -> str | None:
        path, _selected = QFileDialog.getOpenFileName(
            self, "Открыть карту", "", "Candle map (*.map);;Все файлы (*)"
        )
        return path or None

    def _ask(self, question: str) -> bool:
        if self.confirm is not None:
            return self.confirm(question)
        return ask_confirmation(self, question)

    def _apply_state(self) -> None:
        enabled = self._connected and not self._busy
        self.probe_button.setEnabled(enabled and self._ready and self._job_available)
        self.load_button.setEnabled(enabled)


def _axis_label(start: float, size: float, points: int, index: int, axis: str) -> str:
    step = size / (points - 1) if points > 1 else 0.0
    return f"{axis}={start + index * step:.2f}"


def _cell(value: float) -> str:
    if value != value:
        return "—"
    return f"{value:.3f}"


def _format_duration(seconds: float) -> str:
    total = max(0, round(seconds))
    if total < 60:
        return f"{total} с"
    minutes, remainder = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} мин {remainder:02d} с"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} ч {minutes:02d} мин"


def _quality_text(grid_x: int, grid_y: int, values: Sequence[Sequence[float]]) -> str:
    if grid_x < 3 or grid_y < 3:
        return "—"
    points = [
        (float(column), float(row), float(value))
        for row, row_values in enumerate(values)
        for column, value in enumerate(row_values)
        if math.isfinite(value)
    ]
    count = len(points)
    if count < 2:
        return "—"
    mean_z = sum(z for _x, _y, z in points) / count
    variance = sum((z - mean_z) ** 2 for _x, _y, z in points) / (count - 1)
    std = math.sqrt(variance)
    residual = _plane_residual_rms(points, mean_z)
    recommendation = _quality_recommendation(std, residual)
    return f"СКО {std:.4f} мм · остаток {residual:.4f} мм · {recommendation}"


def _quality_recommendation(std: float, residual: float) -> str:
    recommendations: list[str] = []
    if residual > _CRITICAL_RESIDUAL_MM:
        recommendations.append("проверьте, ровно ли закреплена заготовка")
    elif residual > _WARNING_RESIDUAL_MM:
        recommendations.append("проверьте состояние поверхности заготовки")
    if std > _CRITICAL_RESIDUAL_MM:
        recommendations.append("проверьте состояние биты")
    return "; ".join(recommendations) or "замечаний нет"


def _plane_residuals(points: Sequence[tuple[float, float, float]], mean_z: float) -> list[float]:
    count = len(points)
    mean_x = sum(x for x, _y, _z in points) / count
    mean_y = sum(y for _x, y, _z in points) / count
    sxx = sum((x - mean_x) ** 2 for x, _y, _z in points)
    syy = sum((y - mean_y) ** 2 for _x, y, _z in points)
    sxy = sum((x - mean_x) * (y - mean_y) for x, y, _z in points)
    sxz = sum((x - mean_x) * (z - mean_z) for x, _y, z in points)
    syz = sum((y - mean_y) * (z - mean_z) for _x, y, z in points)
    determinant = sxx * syy - sxy * sxy
    if determinant <= 0:
        return [z - mean_z for _x, _y, z in points]
    slope_x = (sxz * syy - syz * sxy) / determinant
    slope_y = (syz * sxx - sxz * sxy) / determinant
    return [z - mean_z - slope_x * (x - mean_x) - slope_y * (y - mean_y) for x, y, z in points]


def _plane_residual_rms(points: Sequence[tuple[float, float, float]], mean_z: float) -> float:
    residuals = _plane_residuals(points, mean_z)
    return math.sqrt(sum(residual**2 for residual in residuals) / len(residuals))


__all__ = ["HeightmapPanel"]
