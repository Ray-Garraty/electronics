from __future__ import annotations

import re

from tools.cnc_sender.serial_io import SerialLineFramer
from tools.cnc_sender.transport import TransportError

_SUPPORTED = frozenset(
    {
        "G0",
        "G1",
        "G2",
        "G3",
        "G4",
        "G17",
        "G18",
        "G19",
        "G20",
        "G21",
        "G53",
        "G54",
        "G55",
        "G56",
        "G57",
        "G58",
        "G59",
        "G90",
        "G91",
        "G92",
        "G94",
        "M0",
        "M1",
        "M2",
        "M3",
        "M4",
        "M5",
        "M7",
        "M8",
        "M9",
        "M30",
    }
)
_CODE = re.compile(r"^([GM])([0-9]+(?:\.[0-9]+)?)$")

_SETTINGS = (
    "$0=10",
    "$1=25",
    "$6=0",
    "$10=1",
    "$20=0",
    "$22=1",
    "$32=0",
    "$130=200.000",
    "$131=200.000",
    "$132=200.000",
)
_PARAMETERS = (
    "[G54:0.000,0.000,0.000]",
    "[G55:0.000,0.000,0.000]",
    "[G56:0.000,0.000,0.000]",
    "[G57:0.000,0.000,0.000]",
    "[G58:0.000,0.000,0.000]",
    "[G59:0.000,0.000,0.000]",
    "[G28:0.000,0.000,0.000]",
    "[G30:0.000,0.000,0.000]",
    "[G92:0.000,0.000,0.000]",
    "[TLO:0.000]",
    "[PRB:0.000,0.000,0.000:0]",
)
_SIMPLE_RESPONSES: dict[str, tuple[str, ...]] = {
    "$I": ("[VER:1.1h.20190825:]", "[OPT:V,15,128]", "ok"),
    "$$": (*_SETTINGS, "ok"),
    "$#": (*_PARAMETERS, "ok"),
    "$G": ("[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]", "ok"),
}


class FakeGrbl:
    """Deterministic in-memory Grbl 1.1 transport for tests and replays."""

    def __init__(self) -> None:
        self._framer = SerialLineFramer()
        self._rx = bytearray()
        self._pins = ""
        self._state = "Idle"
        self._pending_alarm: int | None = None
        self.written: list[str] = []
        self.closed = False

    def set_pins(self, pins: str) -> None:
        self._pins = pins

    def set_state(self, state: str) -> None:
        self._state = state

    def alarm_next(self, number: int) -> None:
        self._pending_alarm = number

    def _send(self, line: str) -> None:
        self._rx.extend((line + "\r\n").encode("utf-8"))

    def write(self, data: bytes) -> None:
        if self.closed:
            raise TransportError("fake Grbl transport is closed")
        text = data.decode("utf-8", errors="replace")
        for raw in text.replace("\r", "").split("\n"):
            if raw:
                self.written.append(raw)
        for char in text:
            if char == "?":
                self._status()
            elif char == "\x18":
                self._send("Grbl 1.1h ['$' for help]")
        remainder = text.replace("?", "").replace("!", "").replace("~", "").replace("\x18", "")
        for line in self._framer.feed(remainder.encode("utf-8")):
            self._respond(line)

    def _status(self) -> None:
        line = f"<{self._state}|MPos:0.000,0.000,0.000|FS:0,0"
        if self._pins:
            line += f"|Pn:{self._pins}"
        self._send(line + ">")

    def _respond(self, line: str) -> None:
        if self._pending_alarm is not None:
            number = self._pending_alarm
            self._pending_alarm = None
            self._state = "Alarm"
            self._send(f"ALARM:{number}")
            return
        if not line or line.startswith(("(", ";")):
            self._send("ok")
            return
        response = _SIMPLE_RESPONSES.get(line)
        if response is not None:
            for item in response:
                self._send(item)
            return
        if line.startswith("$J="):
            self._send("ok")
            return
        if line == "$X":
            if self._state == "Alarm":
                self._state = "Idle"
                self._send("[MSG:Caution: Unlocked]")
            self._send("ok")
            return
        if line.startswith("$"):
            self._send("error:3")
            return
        if self._unsupported(line):
            self._send("error:20")
            return
        self._send("ok")

    def _unsupported(self, line: str) -> bool:
        for token in line.split():
            match = _CODE.fullmatch(token)
            if match is None:
                continue
            code = f"{match.group(1)}{int(float(match.group(2)))}"
            if code not in _SUPPORTED:
                return True
        return False

    def read(self, timeout: float | None = None) -> bytes:
        if self.closed:
            raise TransportError("fake Grbl transport is closed")
        data = bytes(self._rx)
        self._rx.clear()
        return data

    def close(self) -> None:
        self.closed = True


__all__ = ["FakeGrbl"]
