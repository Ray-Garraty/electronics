from __future__ import annotations

from typing import Protocol, runtime_checkable

import serial


class TransportError(Exception):
    """The transport is closed or cannot move bytes."""


@runtime_checkable
class Transport(Protocol):
    def write(self, data: bytes) -> None: ...

    def read(self, timeout: float | None = None) -> bytes: ...

    def close(self) -> None: ...


class SerialTransport:
    def __init__(self, port: serial.Serial) -> None:
        self._port = port
        self._closed = False

    def write(self, data: bytes) -> None:
        if self._closed:
            raise TransportError("serial transport is closed")
        self._port.write(data)
        self._port.flush()

    def read(self, timeout: float | None = None) -> bytes:
        if self._closed:
            raise TransportError("serial transport is closed")
        if timeout is not None:
            self._port.timeout = timeout
        return self._port.read(self._port.in_waiting or 1)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._port.close()


class MemoryTransport:
    def __init__(self) -> None:
        self._rx = bytearray()
        self.written: list[bytes] = []
        self.closed = False

    def feed(self, data: bytes) -> None:
        self._rx.extend(data)

    def write(self, data: bytes) -> None:
        if self.closed:
            raise TransportError("memory transport is closed")
        self.written.append(data)

    def read(self, timeout: float | None = None) -> bytes:
        if self.closed:
            raise TransportError("memory transport is closed")
        data = bytes(self._rx)
        self._rx.clear()
        return data

    def close(self) -> None:
        self.closed = True


__all__ = [
    "MemoryTransport",
    "SerialTransport",
    "Transport",
    "TransportError",
]
