"""Connection controls: port, baud, connect/disconnect and preflight."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.serial_io import DEFAULT_BAUD, detect_port

try:
    from serial.tools import list_ports
except ImportError:  # pragma: no cover - the sender extra is required at runtime
    list_ports = None


class ConnectionPanel(QGroupBox):
    connect_requested = Signal(str, int)
    disconnect_requested = Signal()
    preflight_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Подключение", parent)
        self._connected = False
        self._busy = False
        self._port = QComboBox()
        self._port.setEditable(True)
        self._baud = QComboBox()
        self._baud.setEditable(True)
        self._baud.addItems(["115200", "250000", "57600", "9600"])
        self._baud.setCurrentText(str(DEFAULT_BAUD))
        self._refresh = QPushButton("Обновить порты")
        self._connect = QPushButton("Подключить")
        self._disconnect = QPushButton("Отключить")
        self._preflight = QPushButton("Preflight")
        self._disconnect.setEnabled(False)
        self._preflight.setEnabled(False)
        self._refresh.clicked.connect(self.refresh_ports)
        self._connect.clicked.connect(self._emit_connect)
        self._disconnect.clicked.connect(self.disconnect_requested.emit)
        self._preflight.clicked.connect(self.preflight_requested.emit)
        form = QFormLayout()
        form.addRow("Порт", self._port)
        form.addRow("Скорость", self._baud)
        buttons = QGridLayout()
        buttons.addWidget(self._refresh, 0, 0)
        buttons.addWidget(self._connect, 0, 1)
        buttons.addWidget(self._disconnect, 1, 0)
        buttons.addWidget(self._preflight, 1, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)
        self.refresh_ports()

    def refresh_ports(self) -> None:
        current = self._port.currentText()
        self._port.clear()
        ports = sorted(port.device for port in list_ports.comports()) if list_ports else []
        self._port.addItems(ports)
        if current:
            self._port.setCurrentText(current)
        else:
            detected = detect_port()
            if detected:
                self._port.setCurrentText(detected)

    def selected_port(self) -> str:
        return self._port.currentText().strip()

    def selected_baud(self) -> int:
        try:
            return int(self._baud.currentText().strip())
        except ValueError:
            return DEFAULT_BAUD

    def set_selection(self, port: str, baud: int) -> None:
        if port:
            self._port.setCurrentText(port)
        self._baud.setCurrentText(str(baud))

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._apply_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._apply_state()

    def _apply_state(self) -> None:
        self._connect.setEnabled(not self._connected and not self._busy)
        self._disconnect.setEnabled(self._connected and not self._busy)
        self._preflight.setEnabled(self._connected and not self._busy)

    def _emit_connect(self) -> None:
        self.connect_requested.emit(self.selected_port(), self.selected_baud())


__all__ = ["ConnectionPanel"]
