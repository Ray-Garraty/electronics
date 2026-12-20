"""Read-only machine projection: state, position, pins, job and map progress."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QWidget,
)

from tools.cnc_sender.state import MachineState, parse_work_coordinates

_LIMIT_PINS = frozenset({"X", "Y", "Z"})


class StatusPanel(QGroupBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._state = QLabel("—")
        self._busy = QLabel("—")
        self._connected = False
        self._busy_active = False
        self._operation: str | None = None
        self._position = QLabel("—")
        self._pins = QLabel("—")
        self._job = QLabel("—")
        self._job_bar = QProgressBar()
        self._job_bar.setRange(0, 1)
        self._job_bar.setValue(0)
        self._job_bar.setVisible(False)
        self._map = QLabel("—")
        self._map_bar = QProgressBar()
        self._map_bar.setRange(0, 1)
        self._map_bar.setValue(0)
        self._map_bar.setVisible(False)
        self._work_coords = QLabel("—")
        self._z_probe = QLabel("—")
        left = QFormLayout()
        left.addRow("Состояние", self._state)
        left.addRow("Статус", self._busy)
        left.addRow("Текущ. поз.", self._position)
        left.addRow("Концевики", self._pins)
        right = QFormLayout()
        right.addRow("Раб. коорд.", self._work_coords)
        right.addRow("Z щуп", self._z_probe)
        right.addRow("Задание", self._job)
        right.addRow(self._job_bar)
        right.addRow("Карта высот", self._map)
        right.addRow(self._map_bar)
        columns = QHBoxLayout(self)
        columns.addLayout(left, 1)
        columns.addSpacing(24)
        columns.addLayout(right, 1)

    @property
    def state_text(self) -> str:
        return self._state.text()

    @property
    def position_text(self) -> str:
        return self._position.text()

    @property
    def work_coords_text(self) -> str:
        return self._work_coords.text()

    def update_state(self, state: MachineState, *, homed: bool) -> None:
        self._connected = state.state != "Unknown"
        self._state.setText("—" if not self._connected else state.state)
        self._render_busy()
        self._position.setText(_position_text(state, homed=homed))
        limit_pins = sorted(pin for pin in state.pins if pin in _LIMIT_PINS)
        self._pins.setText(", ".join(limit_pins) or "—")
        coordinates = parse_work_coordinates(state.baseline.get("$#", ()))
        self._work_coords.setText(
            "—" if coordinates is None else ", ".join(f"{value:.3f}" for value in coordinates[:2])
        )
        if state.probe_triggered:
            self._z_probe.setText("✓")
            self._z_probe.setStyleSheet("color: #2e9e44;")
        else:
            self._z_probe.setText("—")
            self._z_probe.setStyleSheet("")
        job = state.job
        has_job = job.status != "idle"
        self._job_bar.setVisible(has_job)
        if not has_job:
            self._job.setText("—")
            _set_bar(self._job_bar, 0, 0)
        else:
            self._job.setText(f"{job.status} · {job.lines_sent}/{job.line_count}")
            _set_bar(self._job_bar, job.lines_sent, job.line_count)
        if state.map.path is not None:
            self._map.setText(f"{state.map.path} · {state.map.grid_x}x{state.map.grid_y}")
            self._map_bar.setVisible(True)
        elif state.probe.status != "idle":
            self._map.setText(
                f"{state.probe.status} · {state.probe.points_done}/{state.probe.points_total}"
            )
            self._map_bar.setVisible(True)
            _set_bar(self._map_bar, state.probe.points_done, state.probe.points_total)
        else:
            self._map.setText("—")
            self._map_bar.setVisible(False)

    def set_busy(self, busy: bool) -> None:
        self._busy_active = busy
        if not busy:
            self._operation = None
        self._render_busy()

    def set_operation(self, label: str | None) -> None:
        self._operation = label
        self._render_busy()

    def _render_busy(self) -> None:
        if not self._connected:
            text = "—"
        elif self._busy_active:
            text = self._operation or "выполняет операцию"
        else:
            text = "свободен"
        self._busy.setText(text)

    def set_progress(self, kind: str, done: int, total: int) -> None:
        if kind == "job":
            self._job_bar.setVisible(True)
            self._job.setText(f"выполняется · {done}/{total}")
            _set_bar(self._job_bar, done, total)
        elif kind == "map":
            self._map_bar.setVisible(True)
            self._map.setText(f"проба · {done}/{total}")
            _set_bar(self._map_bar, done, total)


def _set_bar(bar: QProgressBar, value: int, total: int) -> None:
    maximum = max(total, 1)
    bar.setRange(0, maximum)
    bar.setValue(min(value, maximum))


def _position_text(state: MachineState, *, homed: bool) -> str:
    if not homed or state.position is None:
        return "—"
    return ", ".join(f"{value:.3f}" for value in state.position[:3])


__all__ = ["StatusPanel"]
