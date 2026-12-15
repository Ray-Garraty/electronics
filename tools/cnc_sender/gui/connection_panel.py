"""Connection controls: port, connect/disconnect and preflight."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QPushButton,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from tools.cnc_sender.serial_io import detect_port, is_usb_serial

try:
    from serial.tools import list_ports
except ImportError:  # pragma: no cover - the sender extra is required at runtime
    list_ports = None


class ConnectionPanel(QGroupBox):
    connect_requested = Signal(str)
    disconnect_requested = Signal()
    preflight_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Подключение", parent)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self._connected = False
        self._busy = False
        self._port = QComboBox()
        self._port.setEditable(True)
        self._refresh = QPushButton()
        self._refresh.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload))
        self._refresh.setToolTip("Обновить порты")
        self._toggle = QPushButton("Подключить")
        self._preflight = QPushButton("Preflight")
        button_height = max(self._refresh.sizeHint().height(), self._toggle.sizeHint().height())
        self._refresh.setFixedHeight(button_height)
        self._toggle.setFixedHeight(button_height)
        self._preflight.setEnabled(False)
        self._refresh.clicked.connect(self.refresh_ports)
        self._toggle.clicked.connect(self._on_toggle)
        self._preflight.clicked.connect(self.preflight_requested.emit)
        self._port.currentTextChanged.connect(lambda _text: self._apply_state())
        form = QFormLayout()
        form.addRow("Порт", self._port)
        buttons = QGridLayout()
        buttons.addWidget(self._refresh, 0, 0)
        buttons.addWidget(self._toggle, 0, 1)
        buttons.addWidget(self._preflight, 1, 0, 1, 2)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)
        self.refresh_ports()
        self._apply_state()

    def refresh_ports(self) -> None:
        current = self._port.currentText().strip()
        self._port.clear()
        ports = (
            sorted(port.device for port in list_ports.comports() if is_usb_serial(port))
            if list_ports
            else []
        )
        self._port.addItems(ports)
        if current and current in ports:
            self._port.setCurrentText(current)
        elif ports:
            detected = detect_port()
            self._port.setCurrentText(detected if detected in ports else ports[0])
        else:
            self._port.setCurrentText("")

    def selected_port(self) -> str:
        return self._port.currentText().strip()

    def set_selection(self, port: str) -> None:
        if port:
            self._port.setCurrentText(port)

    def set_connected(self, connected: bool) -> None:
        self._connected = connected
        self._apply_state()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._apply_state()

    def _apply_state(self) -> None:
        self._toggle.setText("Отключить" if self._connected else "Подключить")
        can_toggle = self._connected or bool(self.selected_port())
        self._toggle.setEnabled(can_toggle and not self._busy)
        self._preflight.setEnabled(self._connected and not self._busy)

    def _on_toggle(self) -> None:
        if self._connected:
            self.disconnect_requested.emit()
        else:
            self.connect_requested.emit(self.selected_port())


__all__ = ["ConnectionPanel"]
