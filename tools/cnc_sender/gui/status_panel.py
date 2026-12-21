"""Read-only machine projection: state, position, pins, job and map progress."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QSizePolicy,
    QWidget,
)

from tools.cnc_sender.state import MachineState, parse_work_coordinates

_LIMIT_PINS = frozenset({"X", "Y", "Z"})


class _ElidedLabel(QLabel):
    """Single-line label that elides to its width instead of widening the window."""

    def __init__(self, text: str = "—", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        super().setText(text)

    @property
    def full_text(self) -> str:
        return self._full_text

    def setText(self, text: str) -> None:  # noqa: N802 - Qt override
        self._full_text = text
        self.setToolTip("" if text == "—" else text)
        self._elide()

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        width = self.contentsRect().width()
        if width <= 0:
            elided = self._full_text
        else:
            elided = self.fontMetrics().elidedText(
                self._full_text, Qt.TextElideMode.ElideMiddle, width
            )
        super().setText(elided)


class StatusPanel(QGroupBox):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._status = QLabel("—")
        self._machine_state = "Unknown"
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
        self._map = _ElidedLabel("—")
        self._map_bar = QProgressBar()
        self._map_bar.setRange(0, 1)
        self._map_bar.setValue(0)
        self._map_bar.setVisible(False)
        self._work_coords = QLabel("—")
        self._workpiece_z = QLabel("—")
        self._z_probe = QLabel("—")
        left = QFormLayout()
        left.addRow("Статус", self._status)
        left.addRow("Текущ. поз.", self._position)
        left.addRow("Концевики", self._pins)
        left.addRow("Z щуп", self._z_probe)
        right = QFormLayout()
        right.addRow("Раб. коорд.", self._work_coords)
        right.addRow("Z заготовки", self._workpiece_z)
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
        return "—" if not self._connected else self._machine_state

    @property
    def position_text(self) -> str:
        return self._position.text()

    @property
    def work_coords_text(self) -> str:
        return self._work_coords.text()

    @property
    def map_text(self) -> str:
        return self._map.full_text

    @property
    def map_tooltip(self) -> str:
        return self._map.toolTip()

    def update_state(self, state: MachineState, *, homed: bool) -> None:
        self._connected = state.state != "Unknown"
        self._machine_state = state.state
        self._render_status()
        self._position.setText(_position_text(state, homed=homed))
        limit_pins = sorted(pin for pin in state.pins if pin in _LIMIT_PINS)
        self._pins.setText(", ".join(limit_pins) or "—")
        coordinates = parse_work_coordinates(state.baseline.get("$#", ()))
        self._work_coords.setText(
            "—" if coordinates is None else ", ".join(f"{value:.3f}" for value in coordinates[:2])
        )
        contact = state.motion.contact
        self._workpiece_z.setText("—" if contact is None else f"{contact[2]:.3f}")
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
        self._render_status()

    def set_operation(self, label: str | None) -> None:
        self._operation = label
        self._render_status()

    def _render_status(self) -> None:
        if not self._connected:
            text = "—"
        elif self._machine_state == "Alarm":
            text = self._machine_state
        elif self._busy_active:
            text = self._operation or "выполняет операцию"
        else:
            text = "свободен" if self._machine_state == "Idle" else self._machine_state
        self._status.setText(text)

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
