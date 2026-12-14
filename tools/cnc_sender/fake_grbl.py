from __future__ import annotations

import re
from collections.abc import Callable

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
        self._check_mode = False
        self._m0_pending = False
        self._m0_resumed = False
        self._x = 0.0
        self._y = 0.0
        self._z = 0.0
        self._last_prb: tuple[float, float, float, int] = (0.0, 0.0, 0.0, 0)
        self._probe_surface: Callable[[float, float], float] = lambda x, y: 0.0
        self._probe_initial_trigger = False
        self._suppress_probe_replies = False
        self.written: list[str] = []
        self.closed = False

    def set_pins(self, pins: str) -> None:
        self._pins = pins

    def set_state(self, state: str) -> None:
        self._state = state

    def alarm_next(self, number: int) -> None:
        self._pending_alarm = number

    def set_probe_surface(self, surface: Callable[[float, float], float]) -> None:
        self._probe_surface = surface

    def set_probe_initial_trigger(self, enabled: bool) -> None:
        self._probe_initial_trigger = enabled

    def suppress_probe_replies(self, enabled: bool) -> None:
        self._suppress_probe_replies = enabled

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
            elif char == "!":
                self._feed_hold()
            elif char == "~":
                self._cycle_start()
            elif char == "\x18":
                self._soft_reset()
        remainder = text.replace("?", "").replace("!", "").replace("~", "").replace("\x18", "")
        for line in self._framer.feed(remainder.encode("utf-8")):
            self._respond(line)

    def _feed_hold(self) -> None:
        if self._state in {"Run", "Jog", "Home"}:
            self._state = "Hold"

    def _cycle_start(self) -> None:
        if self._state != "Hold":
            return
        if self._m0_pending:
            self._m0_pending = False
            self._m0_resumed = True
            self._state = "Idle"
        else:
            self._state = "Run"

    def _soft_reset(self) -> None:
        active = self._state in {"Run", "Jog", "Home", "Hold"}
        self._check_mode = False
        self._m0_pending = False
        self._m0_resumed = False
        self._send("Grbl 1.1h ['$' for help]")
        if active:
            self._state = "Alarm"
            self._send("ALARM:3")
        else:
            self._state = "Idle"

    def _status(self) -> None:
        if self._m0_resumed:
            self._m0_resumed = False
            self._send("ok")
        line = f"<{self._state}|MPos:{self._x:.3f},{self._y:.3f},{self._z:.3f}|FS:0,0"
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
        if self._special(line):
            return
        if self._command(line):
            return
        if self._unsupported(line):
            self._send("error:20")
            return
        if self._handle_pause(line):
            return
        self._send("ok")

    def _special(self, line: str) -> bool:
        response = _SIMPLE_RESPONSES.get(line)
        if response is not None:
            for item in response:
                self._send(item)
            return True
        if line.startswith("$J="):
            self._send("ok")
            return True
        if line == "$#":
            self._parameters()
            return True
        if line.startswith("G38.2"):
            self._probe(line)
            return True
        if line.startswith(("G0", "G1")):
            self._update_position(line)
        return False

    def _handle_pause(self, line: str) -> bool:
        if not self._pauses(line):
            return False
        if self._check_mode:
            self._send("ok")
            return True
        self._state = "Hold"
        self._m0_pending = True
        self._m0_resumed = False
        return True

    def _command(self, line: str) -> bool:
        if line == "$C":
            if self._check_mode:
                self._check_mode = False
                self._state = "Idle"
                self._send("[MSG:Disabled]")
            else:
                self._check_mode = True
                self._state = "Check"
                self._send("[MSG:Enabled]")
            self._send("ok")
            return True
        if line == "$X":
            if self._state == "Alarm":
                self._state = "Idle"
                self._send("[MSG:Caution: Unlocked]")
            self._send("ok")
            return True
        if line.startswith("$"):
            self._send("error:3")
            return True
        return False

    def _pauses(self, line: str) -> bool:
        return any(token in {"M0", "M00"} for token in line.split())

    def _update_position(self, line: str) -> None:
        for token in line.split():
            if token[:1].upper() == "X":
                self._x = float(token[1:])
            elif token[:1].upper() == "Y":
                self._y = float(token[1:])
            elif token[:1].upper() == "Z":
                self._z = float(token[1:])

    def _parameters(self) -> None:
        for item in _PARAMETERS:
            if item.startswith("[PRB:"):
                self._send(self._prb_line())
            else:
                self._send(item)
        self._send("ok")

    def _prb_line(self) -> str:
        x, y, z, success = self._last_prb
        return f"[PRB:{x:.3f},{y:.3f},{z:.3f}:{success}]"

    def _probe(self, line: str) -> None:
        if self._probe_initial_trigger:
            self._state = "Alarm"
            self._send("ALARM:4")
            return
        target = self._z
        for token in line.split():
            if token[:1].upper() == "Z":
                target = float(token[1:])
        surface = self._probe_surface(self._x, self._y)
        if surface < target:
            self._z = target
            self._last_prb = (self._x, self._y, target, 0)
            self._send(self._prb_line())
            self._state = "Alarm"
            self._send("ALARM:5")
            return
        self._z = surface
        self._last_prb = (self._x, self._y, surface, 1)
        if not self._suppress_probe_replies:
            self._send(self._prb_line())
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
