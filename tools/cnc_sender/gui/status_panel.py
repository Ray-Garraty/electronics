"""Read-only machine projection: state, position, pins, job and map progress."""

from __future__ import annotations

import time
from collections.abc import Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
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
        self._map = _ElidedLabel("—")
        self._work_coords = QLabel("—")
        self._workpiece_z = QLabel("—")
        self._z_probe = QLabel("—")
        self._feed = QLabel("—")
        self._spindle = QLabel("—")
        self._clock: Callable[[], float] = time.monotonic
        self._last_sample: tuple[float, tuple[float, ...]] | None = None
        left = QFormLayout()
        left.addRow("Статус", self._status)
        left.addRow("Текущ. поз.", self._position)
        left.addRow("Концевики", self._pins)
        left.addRow("Z щуп", self._z_probe)
        left.addRow("Подача, мм/мин", self._feed)
        right = QFormLayout()
        right.addRow("Раб. коорд.", self._work_coords)
        right.addRow("Z заготовки", self._workpiece_z)
        right.addRow("Карта высот", self._map)
        right.addRow("Шпиндель, об./мин", self._spindle)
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
    def feed_text(self) -> str:
        return self._feed.text()

    @property
    def spindle_text(self) -> str:
        return self._spindle.text()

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
        self._feed.setText(self._feed_text(state, homed=homed))
        self._spindle.setText("—" if state.spindle_rpm is None else f"{state.spindle_rpm:.0f}")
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
        if state.map.path is not None:
            self._map.setText(f"{state.map.path} · {state.map.grid_x}x{state.map.grid_y}")
        elif state.probe.status != "idle":
            self._map.setText(
                f"{state.probe.status} · {state.probe.points_done}/{state.probe.points_total}"
            )
        else:
            self._map.setText("—")

    def _feed_text(self, state: MachineState, *, homed: bool) -> str:
        if not homed or state.position is None:
            self._last_sample = None
            return "—"
        position = tuple(state.position[:3])
        now = self._clock()
        previous = self._last_sample
        self._last_sample = (now, position)
        if previous is None:
            return "X: —, Y: —, Z: —"
        elapsed = now - previous[0]
        if elapsed <= 0.0:
            return self._feed.text() if self._feed.text() != "—" else "X: —, Y: —, Z: —"
        rates = [
            abs(current - before) / elapsed * 60.0
            for current, before in zip(position, previous[1], strict=False)
        ]
        while len(rates) < 3:
            rates.append(0.0)
        return ", ".join(f"{axis}: {rate:.1f}" for axis, rate in zip("XYZ", rates, strict=True))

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
        if kind == "map":
            self._map.setText(f"проба · {done}/{total}")


def _position_text(state: MachineState, *, homed: bool) -> str:
    if not homed or state.position is None:
        return "—"
    return ", ".join(f"{value:.3f}" for value in state.position[:3])


__all__ = ["StatusPanel"]
