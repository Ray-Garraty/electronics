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
        "G10",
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
_SETTING_WRITE = re.compile(r"^\$([0-9]+)=([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))$")
_XY_WORD = re.compile(r"(?<![A-Za-z])[XY]\s*[+-]?(?:[0-9]|\.)", re.IGNORECASE)
_MOTION_LINE = re.compile(r"^(?:G(?:0|1|2|3|38(?:\.\d+)?)\b|\$J|\$H)", re.IGNORECASE)


def _has_xy_words(line: str) -> bool:
    return _XY_WORD.search(line) is not None


def _is_motion_line(line: str) -> bool:
    return _MOTION_LINE.match(line.strip()) is not None


_DEFAULT_SETTINGS: dict[int, float] = {
    0: 10,
    1: 25,
    6: 0,
    10: 1,
    20: 0,
    22: 1,
    32: 0,
    100: 800,
    101: 800,
    102: 800,
    130: 200,
    131: 200,
    132: 200,
}
_SIMPLE_RESPONSES: dict[str, tuple[str, ...]] = {
    "$I": ("[VER:1.1h.20190825:]", "[OPT:V,15,128]", "ok"),
    "$G": ("[GC:G0 G54 G17 G21 G90 G94 M5 M9 T0 F0 S0]", "ok"),
}
_AXES = "XYZ"


def _mm(value: float) -> str:
    return f"{value:.3f}"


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
        self._settings: dict[int, float] = dict(_DEFAULT_SETTINGS)
        self._offsets: list[tuple[float, float, float]] = [(0.0, 0.0, 0.0) for _ in range(6)]
        self._g92: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self._wco: tuple[float, float, float] | None = None
        self._jog_target: tuple[float, float, float] | None = None
        self._jog_polls = 0
        self._limit_event_next: tuple[str, int, str] | None = None
        self.single_axis_homing = False
        self._last_prb: tuple[float, float, float, int] = (0.0, 0.0, 0.0, 0)
        self._probe_surface: Callable[[float, float], float] = lambda x, y: 0.0
        self._probe_initial_trigger = False
        self._suppress_probe_replies = False
        self._probe_lock = False
        self._probe_pin_active = False
        self._delayed_polls = 0
        self._remaining_polls = 0
        self._probe_guard_next: tuple[str, str | None] | None = None
        self.xy_steps: list[tuple[str, float]] = []
        self.refused_xy_lines: list[str] = []
        self.written: list[str] = []
        self.closed = False

    @property
    def state(self) -> str:
        return self._state

    @property
    def position(self) -> tuple[float, float, float]:
        return (self._x, self._y, self._z)

    @property
    def pins(self) -> str:
        return self._pins

    @property
    def probe_lock(self) -> bool:
        return self._probe_lock

    def set_pins(self, pins: str) -> None:
        self._pins = pins

    def set_delayed_completion(self, polls: int) -> None:
        """Keep a motion command in Run for ``polls`` status queries after ``ok``."""
        if polls < 0:
            raise ValueError("delayed completion polls must be non-negative")
        self._delayed_polls = polls
        self._remaining_polls = 0

    def emit_probe_guard_next(self, state: str = "blocked", *, on: str | None = None) -> None:
        """Emit one firmware PROBE_EVENT on the next matching motion line."""
        if state not in {"blocked", "stopped"}:
            raise ValueError("probe guard state must be blocked or stopped")
        self._probe_guard_next = (state, on)

    def inject_xy_bug(self, line: str = "G0 X1 Y1") -> str:
        """Drive an injected X/Y motion line into the fake trap and return the reply."""
        self.write((line + "\n").encode("utf-8"))
        return self.read().decode("utf-8")

    def _begin_delayed_completion(self) -> None:
        if self._delayed_polls > 0:
            self._state = "Run"
            self._remaining_polls = self._delayed_polls

    def set_wco(self, wco: tuple[float, float, float] | None) -> None:
        self._wco = wco

    def set_state(self, state: str) -> None:
        self._state = state

    def alarm_next(self, number: int) -> None:
        self._pending_alarm = number

    def limit_event_next(self, axis: str, direction: int, state: str = "cancelled") -> None:
        """Emit a plan 008 firmware limit event on the next jog toward ``axis``."""
        self._limit_event_next = (axis.upper(), direction, state)

    def set_setting(self, key: int, value: float) -> None:
        self._settings[key] = float(value)

    def set_travel(self, x: float, y: float, z: float) -> None:
        self._settings[130] = float(x)
        self._settings[131] = float(y)
        self._settings[132] = float(z)

    def set_single_axis_homing(self, enabled: bool) -> None:
        self.single_axis_homing = enabled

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
        if 0x85 in data:
            self._jog_cancel()
        text = data.replace(b"\x85", b"").decode("utf-8", errors="replace")
        for raw in text.replace("\r", "").split("\n"):
            if raw:
                self.written.append(raw)
        for char in text:
            self._realtime_char(char)
        remainder = text.replace("?", "").replace("!", "").replace("~", "").replace("\x18", "")
        for line in self._framer.feed(remainder.encode("utf-8")):
            self._respond(line)

    def _realtime_char(self, char: str) -> None:
        if char == "?":
            self._status()
        elif char == "!":
            self._feed_hold()
        elif char == "~":
            self._cycle_start()
        elif char == "\x18":
            self._soft_reset()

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
        self._g92 = (0.0, 0.0, 0.0)
        self._jog_target = None
        self._jog_polls = 0
        self._probe_lock = False
        self._probe_pin_active = False
        self._remaining_polls = 0
        self._probe_guard_next = None
        self._send("Grbl 1.1h ['$' for help]")
        if active:
            self._state = "Alarm"
            self._send("ALARM:3")
        else:
            self._state = "Idle"

    def _advance_jog(self) -> None:
        if self._state != "Jog":
            return
        if self._jog_target is not None:
            old = (self._x, self._y, self._z)
            self._x, self._y, self._z = self._jog_target
            if self._x != old[0]:
                self.xy_steps.append(("X", self._x - old[0]))
            if self._y != old[1]:
                self.xy_steps.append(("Y", self._y - old[1]))
            self._jog_target = None
            self._jog_polls = 1
            pending = self._limit_event_next
            if pending is not None:
                axis, direction, state = pending
                index = _AXES.index(axis)
                delta = (self._x, self._y, self._z)[index] - old[index]
                if (delta > 0 and direction > 0) or (delta < 0 and direction < 0):
                    self._limit_event_next = None
                    self._pins = axis
                    self._send(f"[MSG:LIMIT_EVENT axis={axis} dir={direction:+d} state={state}]")
        elif self._jog_polls == 1:
            self._jog_polls = 0
            self._state = "Idle"
            self._pins = ""

    def _status(self) -> None:
        if self._m0_resumed:
            self._m0_resumed = False
            self._send("ok")
        if self._state == "Run" and self._remaining_polls > 0:
            self._remaining_polls -= 1
            if self._remaining_polls == 0:
                self._state = "Idle"
        self._advance_jog()
        line = f"<{self._state}|MPos:{self._x:.3f},{self._y:.3f},{self._z:.3f}|FS:0,0"
        if self._wco is not None:
            wco = self._wco
            line += f"|WCO:{wco[0]:.3f},{wco[1]:.3f},{wco[2]:.3f}"
        pins = self._pins
        if self._probe_pin_active and "P" not in pins:
            pins += "P"
        if pins:
            line += f"|Pn:{pins}"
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
        if self._handle_probe_guard(line):
            return
        if self._refuse_locked_xy(line):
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

    def _handle_probe_guard(self, line: str) -> bool:
        pending = self._probe_guard_next
        if pending is None or not _is_motion_line(line):
            return False
        guard_state, guard_on = pending
        if guard_on is not None and not line.strip().startswith(guard_on):
            return False
        self._probe_guard_next = None
        self._state = "Idle"
        self._send(f"[MSG:PROBE_EVENT axis=Z dir=-1 state={guard_state}]")
        self._send("ok")
        return True

    def _refuse_locked_xy(self, line: str) -> bool:
        if not (self._probe_lock or self._probe_pin_active or "P" in self._pins):
            return False
        if not _has_xy_words(line):
            return False
        self.refused_xy_lines.append(line)
        self._send("error:9")
        return True

    def _special(self, line: str) -> bool:
        response = _SIMPLE_RESPONSES.get(line)
        if response is not None:
            for item in response:
                self._send(item)
            return True
        if line == "$$":
            for item in self._settings_lines():
                self._send(item)
            self._send("ok")
            return True
        if line.startswith("$J="):
            self._jog(line)
            return True
        if line == "$#":
            self._parameters()
            return True
        if line.startswith("G38.2"):
            self._probe(line)
            return True
        if line.startswith(("G10", "G92")):
            self._coordinate_command(line)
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

    def _handle_probe_lock(self, line: str) -> bool:
        if line in {"$P=1", "$P=0"}:
            if self._state != "Idle":
                self._send("error:9")
            else:
                self._probe_lock = line == "$P=1"
                self._send("ok")
        else:
            self._send("error:3")
        return True

    def _command(self, line: str) -> bool:
        if line.startswith("$P"):
            return self._handle_probe_lock(line)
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
        if line in {"$H", "$HZ"}:
            if self._probe_lock:
                self._send("error:9")
                return True
            self._homing(line)
            return True
        setting = _SETTING_WRITE.fullmatch(line)
        if setting is not None:
            self._settings[int(setting.group(1))] = float(setting.group(2))
            self._send("ok")
            return True
        if line.startswith("$"):
            self._send("error:3")
            return True
        return False

    def _coordinate_command(self, line: str) -> None:
        if line.startswith("G10"):
            self._g10(line)
        else:
            self._g92_command(line)

    def _settings_lines(self) -> tuple[str, ...]:
        lines: list[str] = []
        for key in sorted(self._settings):
            value = self._settings[key]
            rendered = str(int(value)) if value.is_integer() else _mm(value)
            lines.append(f"${key}={rendered}")
        return tuple(lines)

    def _axis_values(self, line: str, prefix: str) -> dict[str, float]:
        values: dict[str, float] = {}
        body = line[len(prefix) :] if line.startswith(prefix) else line
        for token in body.split():
            axis = token[:1].upper()
            if axis in _AXES and len(token) > 1:
                values[axis] = float(token[1:])
        return values

    def _jog(self, line: str) -> None:
        tokens = line[3:].split()
        relative = "G91" in tokens
        values = self._axis_values(" ".join(tokens), "")
        if not values:
            self._send("error:16")
            return
        target = [self._x, self._y, self._z]
        for axis, value in values.items():
            index = _AXES.index(axis)
            target[index] = target[index] + value if relative else value
        self._jog_target = (target[0], target[1], target[2])
        self._jog_polls = 0
        self._state = "Jog"
        self._send("ok")

    def _jog_cancel(self) -> None:
        if self._state == "Jog":
            self._state = "Idle"
            self._jog_target = None
            self._jog_polls = 0

    def _g10(self, line: str) -> None:
        tokens = line.split()
        if "L20" not in tokens:
            self._send("error:20")
            return
        point: int | None = None
        for token in tokens:
            if token.startswith("P"):
                point = int(token[1:])
        if point is None or not 1 <= point <= 6:
            self._send("error:20")
            return
        machine = dict(zip(_AXES, (self._x, self._y, self._z), strict=True))
        offset = list(self._offsets[point - 1])
        for axis, value in self._axis_values(line, "G10").items():
            offset[_AXES.index(axis)] = machine[axis] - value
        self._offsets[point - 1] = (offset[0], offset[1], offset[2])
        self._send("ok")

    def _g92_command(self, line: str) -> None:
        machine = dict(zip(_AXES, (self._x, self._y, self._z), strict=True))
        g92 = list(self._g92)
        for axis, value in self._axis_values(line, "G92").items():
            g92[_AXES.index(axis)] = machine[axis] - value
        self._g92 = (g92[0], g92[1], g92[2])
        self._send("ok")

    def _homing(self, line: str) -> None:
        if self._settings.get(22, 0) != 1:
            self._send("error:5")
            return
        if line == "$HZ" and not self.single_axis_homing:
            self._send("error:3")
            return
        self._pins = ""
        self._probe_pin_active = False
        self._remaining_polls = 0
        self._jog_target = None
        self._jog_polls = 0
        if line == "$H":
            self._x = 0.0
            self._y = 0.0
        self._z = 0.0
        self._state = "Idle"
        self._send("ok")

    def _pauses(self, line: str) -> bool:
        return any(token in {"M0", "M00"} for token in line.split())

    def _update_position(self, line: str) -> None:
        old = (self._x, self._y, self._z)
        for token in line.split():
            if token[:1].upper() == "X":
                self._x = float(token[1:])
            elif token[:1].upper() == "Y":
                self._y = float(token[1:])
            elif token[:1].upper() == "Z":
                self._z = float(token[1:])
        if self._x != old[0]:
            self.xy_steps.append(("X", self._x - old[0]))
        if self._y != old[1]:
            self.xy_steps.append(("Y", self._y - old[1]))
        if self._probe_pin_active and self._z > self._probe_surface(self._x, self._y):
            self._probe_pin_active = False
        self._begin_delayed_completion()

    def _parameters(self) -> None:
        for index, name in enumerate(("G54", "G55", "G56", "G57", "G58", "G59")):
            x, y, z = self._offsets[index]
            self._send(f"[{name}:{_mm(x)},{_mm(y)},{_mm(z)}]")
        for name in ("G28", "G30"):
            self._send(f"[{name}:0.000,0.000,0.000]")
        x, y, z = self._g92
        self._send(f"[G92:{_mm(x)},{_mm(y)},{_mm(z)}]")
        self._send("[TLO:0.000]")
        self._send(self._prb_line())
        self._send("ok")

    def _prb_line(self) -> str:
        x, y, z, success = self._last_prb
        return f"[PRB:{_mm(x)},{_mm(y)},{_mm(z)}:{success}]"

    def _probe(self, line: str) -> None:
        self._probe_pin_active = False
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
        self._probe_pin_active = True
        self._begin_delayed_completion()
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
