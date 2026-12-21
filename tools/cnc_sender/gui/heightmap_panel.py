"""Height-map panel: probe-point settings, the probe run and the value table."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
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
from tools.cnc_sender.probe import Border

_CONFIRM = "Щупы подключены? Положение выставлено?"


class HeightmapPanel(QWidget):
    probe_requested = Signal(int, int)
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
        self.x_points = QSpinBox()
        self.x_points.setRange(2, 500)
        self.x_points.setValue(2)
        self.y_points = QSpinBox()
        self.y_points.setRange(2, 500)
        self.y_points.setValue(2)
        self.map_path = QLineEdit()
        self.map_path.setReadOnly(True)
        self.choose_path = QPushButton("Сохранить как…")
        self.probe_button = QPushButton("Создать")
        self.load_button = QPushButton("Загрузить карту")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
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
        settings.addWidget(QLabel("Файл карты"), 1, 0)
        settings.addWidget(self.map_path, 1, 1, 1, 2)
        settings.addWidget(self.choose_path, 1, 3)
        buttons = QHBoxLayout()
        buttons.addWidget(self.probe_button)
        buttons.addWidget(self.load_button)
        layout = QVBoxLayout(self)
        layout.addLayout(settings)
        layout.addLayout(buttons)
        layout.addWidget(self.progress)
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

    def prepare_map(self, grid_x: int, grid_y: int, border: Border) -> None:
        self._prepare_table(
            grid_x,
            grid_y,
            [_axis_label(border.x, border.width, grid_x, index, "X") for index in range(grid_x)],
            [_axis_label(border.y, border.height, grid_y, index, "Y") for index in range(grid_y)],
        )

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
        self.table.setVerticalHeaderLabels(y_labels)
        for row in range(grid_y):
            for column in range(grid_x):
                self._set_cell(row, column, None)

    def _set_cell(self, row: int, column: int, value: float | None) -> None:
        text = "—" if value is None or value != value else _cell(value)
        item = self.table.item(row, column)
        if item is None:
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, column, item)
            return
        item.setText(text)

    def request_probe(self) -> None:
        if not self.probe_button.isEnabled():
            return
        if not self._ask(_CONFIRM):
            return
        self.probe_requested.emit(self.x_points.value(), self.y_points.value())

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


__all__ = ["HeightmapPanel"]
