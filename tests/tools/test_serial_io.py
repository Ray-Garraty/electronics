from __future__ import annotations

from types import SimpleNamespace

import pytest

from tools.cnc_sender import serial_io
from tools.cnc_sender.serial_io import (
    MAX_LINE_BYTES,
    SerialFramingError,
    SerialLineFramer,
    detect_port,
    open_serial,
    resolve_port,
)


class FakeSerial:
    def __init__(self, baudrate: int = 115200, timeout: float = 0.1) -> None:
        self.baudrate = baudrate
        self.timeout = timeout
        self.port: str | None = None
        self.dtr: bool | None = None
        self.rts: bool | None = None
        self.opened = False
        self.reset = False
        self.reset_count = 0

    def open(self) -> None:
        self.opened = True

    def reset_input_buffer(self) -> None:
        self.reset = True
        self.reset_count += 1


def test_framer_splits_lines_and_strips_cr() -> None:
    framer = SerialLineFramer()
    assert framer.feed(b"line1\r\nline2\n\nline3\n") == ["line1", "line2", "line3"]


def test_framer_accumulates_partial_frames() -> None:
    framer = SerialLineFramer()
    assert framer.feed(b"partial") == []
    assert framer.feed(b"-1\n") == ["partial-1"]


def test_framer_rejects_invalid_utf8() -> None:
    framer = SerialLineFramer()
    with pytest.raises(SerialFramingError, match="UTF-8"):
        framer.feed(b"line \xff\xfe\n")
    assert framer.feed(b"ok\n") == ["ok"]


def test_framer_ignores_empty_lines() -> None:
    framer = SerialLineFramer()
    assert framer.feed(b"\n\n\n") == []


def test_open_serial_does_not_reset_grbl_pins(monkeypatch) -> None:
    monkeypatch.setattr(serial_io, "serial", SimpleNamespace(Serial=FakeSerial))
    handle = open_serial("/dev/ttyUSB0", 115200)
    assert handle.port == "/dev/ttyUSB0"
    assert handle.dtr is None
    assert handle.rts is None
    assert handle.opened is True
    assert handle.reset is True


def test_open_serial_can_reset_pins(monkeypatch) -> None:
    monkeypatch.setattr(serial_io, "serial", SimpleNamespace(Serial=FakeSerial))
    handle = open_serial("/dev/ttyUSB0", 115200, reset_pins=True)
    assert handle.dtr is False
    assert handle.rts is False


def test_open_serial_settle_clears_boot_noise(monkeypatch) -> None:
    slept: list[float] = []
    monkeypatch.setattr(serial_io, "serial", SimpleNamespace(Serial=FakeSerial))
    monkeypatch.setattr(serial_io.time, "sleep", lambda seconds: slept.append(seconds))
    handle = open_serial("/dev/ttyUSB0", 115200, settle=1.5)
    assert slept == [1.5]
    assert handle.reset_count == 2


def test_resolve_port_explicit_beats_env(monkeypatch) -> None:
    monkeypatch.setattr(serial_io, "detect_port", lambda: "/dev/ttyUSB9")
    assert resolve_port("/dev/ttyUSB1", "/dev/ttyUSB2") == "/dev/ttyUSB1"


def test_resolve_port_uses_env(monkeypatch) -> None:
    monkeypatch.setattr(serial_io, "detect_port", lambda: "/dev/ttyUSB9")
    assert resolve_port(None, "/dev/ttyUSB2") == "/dev/ttyUSB2"


def test_resolve_port_prefers_detected_usb_port(monkeypatch) -> None:
    monkeypatch.setattr(serial_io, "detect_port", lambda: "/dev/ttyACM3")
    assert resolve_port(None, None) == "/dev/ttyACM3"


def test_resolve_port_falls_back(monkeypatch) -> None:
    monkeypatch.setattr(serial_io, "detect_port", lambda: None)
    monkeypatch.setattr(serial_io, "_scan_ports", lambda: None)
    assert resolve_port(None, None) == "/dev/ttyUSB0"


def test_detect_port_prefers_operator_ch340(monkeypatch) -> None:
    ports = [
        SimpleNamespace(device="/dev/ttyUSB1", vid=0x0403, pid=0x6001),
        SimpleNamespace(device="/dev/ttyUSB0", vid=0x1A86, pid=0x7523),
    ]
    monkeypatch.setattr(serial_io.list_ports, "comports", lambda: ports)
    assert detect_port() == "/dev/ttyUSB0"


def test_detect_port_accepts_other_usb_serial(monkeypatch) -> None:
    ports = [SimpleNamespace(device="/dev/ttyACM7", vid=0x239A, pid=0x800B)]
    monkeypatch.setattr(serial_io.list_ports, "comports", lambda: ports)
    assert detect_port() == "/dev/ttyACM7"


def test_detect_port_skips_non_usb_serial(monkeypatch) -> None:
    ports = [SimpleNamespace(device="/dev/ttyS0", vid=None, pid=None)]
    monkeypatch.setattr(serial_io.list_ports, "comports", lambda: ports)
    monkeypatch.setattr(serial_io, "_scan_ports", lambda: "/dev/ttyUSB4")
    assert detect_port() == "/dev/ttyUSB4"


def test_framer_retains_partial_bytes_across_empty_feeds() -> None:
    framer = SerialLineFramer()
    assert framer.feed(b"ok\r\n[MSG:LIMIT") == ["ok"]
    assert framer.feed(b"") == []
    assert framer.feed(b"_EVENT axis=X dir=+1 state=cancelled]\r\n") == [
        "[MSG:LIMIT_EVENT axis=X dir=+1 state=cancelled]"
    ]
    assert framer.feed(b"<Idle|MPos:0,0,0|") == []
    assert framer.feed(b"FS:0,0>\n") == ["<Idle|MPos:0,0,0|FS:0,0>"]


def test_framer_rejects_overlong_partial_without_retaining_bytes() -> None:
    framer = SerialLineFramer()
    with pytest.raises(SerialFramingError, match="exceeds"):
        framer.feed(b"x" * 100_000)
    assert framer.feed(b"ok\n") == ["ok"]


def test_framer_line_cap_boundary() -> None:
    framer = SerialLineFramer()
    assert framer.feed(b"x" * MAX_LINE_BYTES + b"\n") == ["x" * MAX_LINE_BYTES]
    with pytest.raises(SerialFramingError, match="exceeds"):
        framer.feed(b"x" * (MAX_LINE_BYTES + 1) + b"\n")


def test_framer_accepts_cr_only_and_mixed_terminators() -> None:
    framer = SerialLineFramer()
    assert framer.feed(b"line1\rline2\r\nline3\n") == ["line1", "line2", "line3"]
    assert framer.feed(b"part") == []
    assert framer.feed(b"ial\r") == ["partial"]


def test_framer_keeps_valid_utf8_control_lines() -> None:
    framer = SerialLineFramer()
    assert framer.feed(b"ok\r\n<Idle|MPos:0,0,0|FS:0,0>\r\n") == [
        "ok",
        "<Idle|MPos:0,0,0|FS:0,0>",
    ]
