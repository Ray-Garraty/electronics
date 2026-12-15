"""Read-only machine projection: state, position, pins, job and map progress."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QLabel,
    QProgressBar,
    QWidget,
)

from tools.cnc_sender.state import MachineState


class StatusPanel(QGroupBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Станок", parent)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._state = QLabel("—")
        self._busy = QLabel("—")
        self._connected = False
        self._busy_active = False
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
        form = QFormLayout(self)
        form.addRow("Состояние", self._state)
        form.addRow("Статус", self._busy)
        form.addRow("Позиция, мм", self._position)
        form.addRow("Концевики", self._pins)
        form.addRow("Задание", self._job)
        form.addRow(self._job_bar)
        form.addRow("Карта высот", self._map)
        form.addRow(self._map_bar)

    @property
    def state_text(self) -> str:
        return self._state.text()

    def update_state(self, state: MachineState) -> None:
        self._connected = state.state != "Unknown"
        self._state.setText("—" if not self._connected else state.state)
        self._render_busy()
        self._position.setText(_position_text(state))
        self._pins.setText(", ".join(sorted(state.pins)) or "—")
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
        self._render_busy()

    def _render_busy(self) -> None:
        if not self._connected:
            text = "—"
        elif self._busy_active:
            text = "выполняет операцию"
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


def _position_text(state: MachineState) -> str:
    if state.position is None:
        return "—"
    return ", ".join(f"{value:.3f}" for value in state.position[:3])


__all__ = ["StatusPanel"]
