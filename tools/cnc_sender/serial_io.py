"""Serial utilities adapted from the operator's ecotiter_firmware project.

Source: ecotiter_firmware commit 44373cb2f47d9e68cf0445d14606788f997659eb
(`scripts/lib/serial/serial_utils.py`, `scripts/lib/serial/port_resolve.py`).
Operator-owned; reuse authorized 2026-12-14. Only the Grbl-safe subset is
carried over: `SerialLineFramer`, `open_serial` (``reset_pins`` defaults to
False for Grbl) and `resolve_port`. The ESP32-specific reset and stream
modules are intentionally not copied. Port detection is extended here to
prefer the operator's CH340 USB-serial bridge by VID/PID.
"""

from __future__ import annotations

import os
import time

import serial
from serial.tools import list_ports

FALLBACK_PORT = "/dev/ttyUSB0"
DEFAULT_BAUD = 115200
USB_SERIAL_PREFIXES = ("/dev/ttyUSB", "/dev/ttyACM")
ENV_PORT = "PCB_SENDER_PORT"
OPERATOR_CH340 = (0x1A86, 0x7523)
PREFERRED_USB_SERIAL = frozenset(
    {
        OPERATOR_CH340,
        (0x10C4, 0xEA60),
        (0x0403, 0x6001),
        (0x2341, 0x0043),
        (0x2341, 0x0001),
    }
)


class SerialLineFramer:
    """Frame a raw serial byte stream into complete decoded lines."""

    def __init__(self) -> None:
        self._partial = b""

    def feed(self, data: bytes) -> list[str]:
        self._partial += data
        lines: list[str] = []
        while b"\n" in self._partial:
            raw, self._partial = self._partial.split(b"\n", 1)
            line = raw.decode("utf-8", errors="replace").strip("\r")
            if line:
                lines.append(line)
        return lines


def open_serial(
    port: str,
    baud: int = DEFAULT_BAUD,
    timeout: float = 0.1,
    reset_pins: bool = False,
    settle: float = 0.0,
) -> serial.Serial:
    """Open a pyserial port; Grbl uses ``reset_pins=False`` so it is not reset."""
    handle = serial.Serial(baudrate=baud, timeout=timeout)
    handle.port = port
    if reset_pins:
        handle.dtr = False
        handle.rts = False
    handle.open()
    handle.reset_input_buffer()
    if settle:
        time.sleep(settle)
        handle.reset_input_buffer()
    return handle


def _scan_ports() -> str | None:
    try:
        names = sorted(os.listdir("/dev"))
    except OSError:
        return None
    for name in names:
        if name.startswith(("ttyUSB", "ttyACM")):
            return os.path.join("/dev", name)
    return None


def is_usb_serial(port: object) -> bool:
    """True for USB-serial adapters, false for phantom onboard ttyS UARTs."""
    device = getattr(port, "device", "")
    if not isinstance(device, str):
        return False
    if device.startswith(USB_SERIAL_PREFIXES):
        return True
    return getattr(port, "vid", None) is not None and getattr(port, "pid", None) is not None


def detect_port() -> str | None:
    """Return the most likely CNC port, preferring the operator's CH340 bridge."""
    ports = sorted(list_ports.comports(), key=lambda item: item.device)
    for item in ports:
        if (item.vid, item.pid) == OPERATOR_CH340:
            return item.device
    for item in ports:
        if (item.vid, item.pid) in PREFERRED_USB_SERIAL:
            return item.device
    for item in ports:
        if item.vid is not None and item.pid is not None:
            return item.device
    return _scan_ports()


def resolve_port(explicit: str | None, env_port: str | None) -> str:
    """Resolve the port: explicit > environment > USB VID/PID detection > scan."""
    if explicit:
        return explicit
    if env_port:
        return env_port
    detected = detect_port()
    if detected:
        return detected
    return FALLBACK_PORT
