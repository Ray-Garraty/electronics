from __future__ import annotations

import pytest

from tools.cnc_sender.transport import (
    MemoryTransport,
    SerialTransport,
    Transport,
    TransportError,
)


class FakePort:
    def __init__(self) -> None:
        self.timeout: float | None = None
        self._in_waiting = 3
        self._data = b"abc"
        self.written: list[bytes] = []
        self.flushed = False
        self.closed = False

    @property
    def in_waiting(self) -> int:
        return self._in_waiting

    def write(self, data: bytes) -> int:
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        self.flushed = True

    def read(self, size: int = 1) -> bytes:
        return self._data[:size]

    def close(self) -> None:
        self.closed = True


def test_memory_transport_is_a_transport() -> None:
    assert isinstance(MemoryTransport(), Transport)


def test_memory_transport_round_trip() -> None:
    transport = MemoryTransport()
    transport.feed(b"hello")
    assert transport.read() == b"hello"
    assert transport.read() == b""
    transport.write(b"G4 P0\n")
    assert transport.written == [b"G4 P0\n"]


def test_memory_transport_closed_rejects_io() -> None:
    transport = MemoryTransport()
    transport.close()
    with pytest.raises(TransportError):
        transport.write(b"x")
    with pytest.raises(TransportError):
        transport.read()


def test_serial_transport_writes_and_flushes() -> None:
    port = FakePort()
    transport = SerialTransport(port)
    transport.write(b"?")
    assert port.written == [b"?"]
    assert port.flushed is True


def test_serial_transport_reads_available_bytes() -> None:
    port = FakePort()
    transport = SerialTransport(port)
    assert transport.read(0.2) == b"abc"
    assert port.timeout == 0.2


def test_serial_transport_closes_once() -> None:
    port = FakePort()
    transport = SerialTransport(port)
    transport.close()
    transport.close()
    assert port.closed is True
    with pytest.raises(TransportError):
        transport.write(b"x")
