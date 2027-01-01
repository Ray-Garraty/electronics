from __future__ import annotations

import math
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
        "G38.2",
        "G38.3",
        "G43.1",
        "G49",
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
        "G92.1",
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
_WORD = re.compile(r"([A-Za-z])([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))")
_COMMENT = re.compile(r"\([^)]*\)?|;.*$")
_SETTING_WRITE = re.compile(r"^\$([0-9]+)=([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))$")
_XY_WORD = re.compile(r"(?<![A-Za-z])[XY]\s*[+-]?(?:[0-9]|\.)", re.IGNORECASE)
_MOTION_LINE = re.compile(r"^(?:G(?:0|1|2|3|38(?:\.\d+)?)\b|\$J|\$H)", re.IGNORECASE)
_AXES = "XYZ"
_AXIS_INDEX = {"X": 0, "Y": 1, "Z": 2}
_PARAM_LETTERS = frozenset("XYZIJKFRSTPLN")
_LINE_BUFFER_SIZE = 80
_PULLOFF_MM = 2.0
_RESET_ACTIVE_ALARM = {
    "Run": 3,
    "Jog": 3,
    "Hold": 3,
    "Door": 3,
    "Home": 6,
}
_BANNER = "Grbl 1.1f ['$' for help]"


def _has_xy_words(line: str) -> bool:
    return _XY_WORD.search(line) is not None


def _is_motion_line(line: str) -> bool:
    return _MOTION_LINE.match(line.strip()) is not None


def _parse_words(text: str) -> list[tuple[str, float]] | None:
    words: list[tuple[str, float]] = []
    pos = 0
    while pos < len(text):
        if text[pos].isspace():
            pos += 1
            continue
        match = _WORD.match(text, pos)
        if match is None:
            return None
        value = float(match.group(2))
        if not math.isfinite(value):
            return None
        words.append((match.group(1).upper(), value))
        pos = match.end()
    return words


def _filter_line(text: str) -> tuple[str, bool]:
    stripped = _COMMENT.sub("", text)
    compact = "".join(char for char in stripped if char > " " and char != "/").upper()
    if len(compact) > _LINE_BUFFER_SIZE - 1:
        return "", True
    spaced = " ".join(stripped.replace("/", " ").split()).upper()
    return spaced, False


_DEFAULT_SETTINGS: dict[int, float] = {
    0: 10,
    1: 25,
    2: 0,
    3: 3,
    4: 0,
    5: 0,
    6: 0,
    10: 1,
    11: 0.010,
    12: 0.002,
    13: 0,
    20: 0,
    21: 1,
    22: 1,
    23: 0,
    24: 25.000,
    25: 500.000,
    26: 25,
    27: 1.000,
    30: 1000,
    31: 0,
    32: 0,
    100: 800,
    101: 800,
    102: 800,
    110: 1000,
    111: 1000,
    112: 600,
    120: 30,
    121: 30,
    122: 30,
    130: 200,
    131: 200,
    132: 200,
}
_SIMPLE_RESPONSES: dict[str, tuple[str, ...]] = {
    "$I": ("[VER:1.1f.20170801:]", "[OPT:V,15,128]", "ok"),
}


def _code_name(prefix: str, value: float) -> str:
    number = int(value) if value.is_integer() else value
    return f"{prefix}{number}"


def _mm(value: float) -> str:
    return f"{value:.3f}"


class FakeGrbl:
    """Deterministic in-memory Grbl 1.1 transport for tests and replays."""

    def __init__(self) -> None:
        self._framer = SerialLineFramer()
        self._line_buf = bytearray()
        self._last_was_cr = False
        self._rx = bytearray()
        self._pins = ""
        self._limit_pins = ""
        self._limit_lock = False
        self._limit_blocked: set[tuple[str, int]] = set()
        self._state = "Idle"
        self._substate: int | None = None
        self._pending_alarm: int | None = None
        self._check_mode = False
        self._m0_pending = False
        self._m0_resumed = False
        self._x = 0.0
        self._y = 0.0
        self._z = 0.0
        self._settings: dict[int, float] = dict(_DEFAULT_SETTINGS)
        self._offsets: list[tuple[float, float, float]] = [(0.0, 0.0, 0.0) for _ in range(6)]
        self._active_coord = 1
        self._g92: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self._tlo = 0.0
        self._absolute = True
        self._metric = True
        self._motion_code = "G0"
        self._spindle = "M5"
        self._coolant = "M9"
        self._wco: tuple[float, float, float] | None = None
        self._report_wco = False
        self._wco_refresh: int | None = None
        self._wco_countdown = 0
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
        self._homing_reset_alarm: int | None = None
        self._homing_reset_silent = False
        self.homing_pulloff_z_steps = 0
        self.homing_pulloff_probe_active = False
        self._door_ajar = False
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
        composed = ""
        if self._probe_pin_active or "P" in self._pins:
            composed += "P"
        for axis in _AXES:
            if axis in self._pins or axis in self._limit_pins:
                composed += axis
        return composed

    @property
    def probe_lock(self) -> bool:
        return self._probe_lock

    @property
    def limit_lock(self) -> bool:
        return self._limit_lock

    def set_pins(self, pins: str) -> None:
        self._pins = pins
        self._limit_pins = ""
        active = {axis for axis in _AXES if axis in self.pins}
        self._limit_blocked = {item for item in self._limit_blocked if item[0] in active}

    def release_limit_pin(self, axis: str) -> None:
        axis = axis.upper()
        self._limit_pins = self._limit_pins.replace(axis, "")
        self._pins = self._pins.replace(axis, "")
        self._limit_blocked = {item for item in self._limit_blocked if item[0] != axis}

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
            self._substate = None
            self._remaining_polls = self._delayed_polls

    def set_wco(self, wco: tuple[float, float, float] | None) -> None:
        self._wco = wco
        self._report_wco = wco is not None
        self._wco_countdown = 0

    def set_wco_refresh(self, period: int | None) -> None:
        """Report WCO every ``period`` status polls, as Grbl does; None reports every poll."""
        if period is not None and period < 1:
            raise ValueError("WCO refresh period must be at least 1")
        self._wco_refresh = period
        self._wco_countdown = 0

    def _flag_wco_change(self) -> None:
        self._report_wco = True
        self._wco_countdown = 0

    def set_state(self, state: str) -> None:
        self._state = state
        self._check_mode = state == "Check"
        self._substate = None

    def set_door_ajar(self, ajar: bool) -> None:
        self._door_ajar = ajar
        if ajar:
            if self._state in {"Run", "Jog", "Hold", "Home"}:
                self._substate = 1
                self._state = "Door"
                self._m0_pending = False
                self._jog_target = None
                self._jog_polls = 0
                self._remaining_polls = 0
            elif self._state == "Idle":
                self._state = "Door"
                self._substate = 1
            self._send("[MSG:Check Door]")
        elif self._state == "Door":
            self._substate = 0

    def alarm_next(self, number: int) -> None:
        self._pending_alarm = number

    def limit_event_next(self, axis: str, direction: int, state: str = "cancelled") -> None:
        """Emit a plan 008 firmware limit event on the next motion toward ``axis``."""
        self._limit_event_next = (axis.upper(), direction, state)

    def engage_limit_pin(self, axis: str) -> None:
        axis = axis.upper()
        if axis not in _AXIS_INDEX:
            raise ValueError("limit axis must be X, Y or Z")
        if axis not in self._limit_pins:
            self._limit_pins += axis
        self._limit_blocked = {item for item in self._limit_blocked if item[0] != axis}
        self._limit_lock = True
        self._state = "Idle"
        self._substate = None
        self._send(f"[MSG:LIMIT_EVENT axis={axis} dir=0 state=idle]")

    def set_setting(self, key: int, value: float) -> None:
        self._settings[key] = float(value)

    def set_travel(self, x: float, y: float, z: float) -> None:
        self._settings[130] = float(x)
        self._settings[131] = float(y)
        self._settings[132] = float(z)

    def set_single_axis_homing(self, enabled: bool) -> None:
        self.single_axis_homing = enabled

    def homing_alarm_then_reset(self, number: int = 8) -> None:
        """Make ``$H`` answer ``ALARM:n``, a stale ``ok`` and the boot banner, then go silent."""
        self._homing_reset_alarm = number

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
        self._record_written(data)
        if self._homing_reset_silent:
            return
        if 0x85 in data:
            self._jog_cancel()
        for byte in data:
            self._consume_byte(byte)

    def _record_written(self, data: bytes) -> None:
        decoded = data.replace(b"\x85", b"").decode("utf-8", errors="replace")
        for part in re.split(r"\r\n|\r|\n", decoded):
            if part:
                self.written.append(part)

    def _consume_byte(self, byte: int) -> None:
        if byte == 0x85:
            return
        if byte in {0x3F, 0x21, 0x7E, 0x18, 0x87}:
            self._last_was_cr = False
            self._realtime_char(chr(byte))
            return
        if byte in {0x0A, 0x0D}:
            if byte == 0x0A and self._last_was_cr:
                self._last_was_cr = False
                return
            self._last_was_cr = byte == 0x0D
            raw = bytes(self._line_buf)
            self._line_buf.clear()
            if raw:
                self._process_line(raw)
            return
        self._last_was_cr = False
        self._line_buf.append(byte)

    def _process_line(self, raw: bytes) -> None:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            self._send("error:3")
            return
        filtered, overflow = _filter_line(text)
        if overflow:
            self._send("error:11")
            return
        self._respond(filtered)

    def _realtime_char(self, char: str) -> None:
        if char == "?":
            self._status()
        elif char == "!":
            self._feed_hold()
        elif char == "~":
            self._cycle_start()
        elif char == "\x18":
            self._soft_reset()
        elif char == "\x87":
            self._soft_stop()

    def _feed_hold(self) -> None:
        if self._state in {"Run", "Jog"}:
            self._state = "Hold"
            self._substate = 1

    def _soft_stop(self) -> None:
        """Firmware 0x87: decelerated stop, spindle stop, flush, Idle; no Alarm/reset."""
        self._spindle = "M5"
        if self._state in {"Run", "Jog", "Hold", "Home"}:
            self._state = "Idle"
            self._substate = None
            self._jog_target = None
            self._jog_polls = 0
            self._remaining_polls = 0
            self._m0_pending = False

    def _cycle_start(self) -> None:
        if self._state == "Hold":
            if self._m0_pending:
                self._m0_pending = False
                self._m0_resumed = True
                self._state = "Idle"
                self._substate = None
            else:
                self._state = "Run"
                self._substate = None
        elif self._state == "Door" and self._substate == 0:
            self._state = "Idle"
            self._substate = None

    def _soft_reset(self) -> None:
        prior = self._state
        self._check_mode = False
        self._m0_pending = False
        self._m0_resumed = False
        self._g92 = (0.0, 0.0, 0.0)
        self._tlo = 0.0
        self._active_coord = 1
        self._absolute = True
        self._metric = True
        self._motion_code = "G0"
        self._spindle = "M5"
        self._coolant = "M9"
        self._jog_target = None
        self._jog_polls = 0
        self._probe_lock = False
        self._probe_pin_active = False
        self._remaining_polls = 0
        self._probe_guard_next = None
        self._limit_lock = False
        self._limit_blocked = set()
        self._door_ajar = False
        self._substate = None
        self._send(_BANNER)
        if prior in _RESET_ACTIVE_ALARM:
            self._state = "Alarm"
            self._send("[MSG:Reset while running]")
            self._send(f"ALARM:{_RESET_ACTIVE_ALARM[prior]}")
        elif prior in {"Sleep", "Alarm"}:
            self._state = "Alarm"
            self._send("[MSG:'$H'|'$X' to unlock]")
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
            self._clear_probe_after_retract()
            self._jog_polls = 1
            pending = self._limit_event_next
            if pending is not None:
                axis, direction, state = pending
                index = _AXIS_INDEX[axis]
                delta = (self._x, self._y, self._z)[index] - old[index]
                if (delta > 0 and direction > 0) or (delta < 0 and direction < 0):
                    self._limit_event_next = None
                    self._latch_limit(axis, direction)
                    self._state = "Idle"
                    self._substate = None
                    self._jog_polls = 0
                    self._send(self._limit_event_text(axis, direction, state))
        elif self._jog_polls == 1:
            self._jog_polls = 0
            self._state = "Idle"
            self._substate = None

    def _latch_limit(self, axis: str, direction: int, *, pin: bool = True) -> None:
        if pin and axis not in self._limit_pins:
            self._limit_pins += axis
        if pin and direction:
            self._limit_blocked.add((axis, direction))
        self._limit_lock = True

    def _limit_event_text(self, axis: str, direction: int, state: str) -> str:
        rendered = f"{direction:+d}" if direction else "0"
        return f"[MSG:LIMIT_EVENT axis={axis} dir={rendered} state={state}]"

    def _status(self) -> None:
        if self._m0_resumed:
            self._m0_resumed = False
            self._send("ok")
        if self._state == "Run" and self._remaining_polls > 0:
            self._remaining_polls -= 1
            if self._remaining_polls == 0:
                self._state = "Idle"
        self._advance_jog()
        state_text = self._state if self._substate is None else f"{self._state}:{self._substate}"
        line = f"<{state_text}|MPos:{self._x:.3f},{self._y:.3f},{self._z:.3f}|FS:0,0"
        include_wco = self._report_wco
        if include_wco and self._wco_refresh is not None:
            if self._wco_countdown > 0:
                self._wco_countdown -= 1
                include_wco = False
            else:
                self._wco_countdown = self._wco_refresh - 1
        if include_wco:
            wco = self._computed_wco()
            line += f"|WCO:{wco[0]:.3f},{wco[1]:.3f},{wco[2]:.3f}"
        pins = self.pins
        if pins:
            line += f"|Pn:{pins}"
        self._send(line + ">")

    def _computed_wco(self) -> tuple[float, float, float]:
        base = self._wco if self._wco is not None else (0.0, 0.0, 0.0)
        offset = self._offsets[self._active_coord - 1]
        return (
            base[0] + offset[0] + self._g92[0],
            base[1] + offset[1] + self._g92[1],
            base[2] + offset[2] + self._g92[2] + self._tlo,
        )

    def _respond(self, line: str) -> None:
        if self._pending_alarm is not None:
            self._emit_pending_alarm()
            return
        if not line:
            self._send("ok")
            return
        if self._handle_probe_guard(line):
            return
        if self._reject_line(line):
            return
        if self._special(line):
            return
        if self._command(line):
            return
        if self._handle_pause(line):
            return
        if self._unsupported(line):
            self._send("error:20")
            return
        if line[0] in {"G", "M", "N"} or _has_xy_words(line):
            self._send("error:3")
            return
        self._send("ok")

    def _emit_pending_alarm(self) -> None:
        number = self._pending_alarm
        self._pending_alarm = None
        self._state = "Alarm"
        self._substate = None
        self._send(f"ALARM:{number}")

    def _reject_line(self, line: str) -> bool:
        if self._gcode_lock_blocked(line):
            self._send("error:9")
            return True
        return self._refuse_locked_xy(line)

    def _gcode_lock_blocked(self, line: str) -> bool:
        if line.startswith("$"):
            return False
        if self._state in {"Alarm", "Jog", "Sleep"}:
            return True
        return self._limit_lock

    def _handle_probe_guard(self, line: str) -> bool:
        pending = self._probe_guard_next
        if pending is None or not _is_motion_line(line):
            return False
        guard_state, guard_on = pending
        if guard_on is not None and not line.strip().startswith(guard_on):
            return False
        self._probe_guard_next = None
        self._state = "Idle"
        self._substate = None
        self._send(f"[MSG:PROBE_EVENT axis=Z dir=-1 state={guard_state}]")
        self._send("ok")
        return True

    def _refuse_locked_xy(self, line: str) -> bool:
        if self._probe_lock and _has_xy_words(line):
            self.refused_xy_lines.append(line)
            self._send("error:9")
            return True
        return False

    def _special(self, line: str) -> bool:
        if line.startswith("$"):
            return self._special_dollar(line)
        if line[0] == "M":
            if self._pauses(line):
                return False
            self._mcode(line)
            return True
        if line[0] == "G" or line[0] in _AXES or line[0] in {"F", "S", "T", "N"}:
            self._gcode(line)
            return True
        return False

    def _special_dollar(self, line: str) -> bool:
        if line.startswith("$I"):
            return self._report_identity(line)
        if line == "$G":
            self._send(self._modal_line())
            self._send("ok")
            return True
        if line == "$$":
            return self._report_settings()
        if line.startswith("$J="):
            self._jog(line)
            return True
        if line == "$#":
            return self._report_parameters()
        return False

    def _report_identity(self, line: str) -> bool:
        if line != "$I":
            self._send("error:3")
            return True
        if self._state not in {"Idle", "Alarm"}:
            self._send("error:8")
            return True
        for item in _SIMPLE_RESPONSES["$I"]:
            self._send(item)
        return True

    def _report_settings(self) -> bool:
        if self._state in {"Run", "Hold"}:
            self._send("error:8")
            return True
        for item in self._settings_lines():
            self._send(item)
        self._send("ok")
        return True

    def _report_parameters(self) -> bool:
        if self._state not in {"Idle", "Alarm"}:
            self._send("error:8")
            return True
        self._parameters()
        return True

    def _handle_pause(self, line: str) -> bool:
        if not self._pauses(line):
            return False
        if self._check_mode:
            self._send("ok")
            return True
        self._state = "Hold"
        self._substate = None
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
            self._toggle_check_mode()
            return True
        if line == "$X":
            self._unlock_command()
            return True
        if line in {"$H", "$HZ"}:
            return self._homing_command(line)
        if line == "$SLP":
            self._sleep_command()
            return True
        setting = _SETTING_WRITE.fullmatch(line)
        if setting is not None:
            self._setting_command(setting)
            return True
        if line.startswith("$"):
            self._send("error:3")
            return True
        return False

    def _toggle_check_mode(self) -> None:
        if self._state == "Check":
            self._check_mode = False
            self._send("[MSG:Disabled]")
            self._send("ok")
            self._soft_reset()
        elif self._state == "Idle":
            self._check_mode = True
            self._state = "Check"
            self._substate = None
            self._send("[MSG:Enabled]")
            self._send("ok")
        else:
            self._send("error:8")

    def _unlock_command(self) -> None:
        if self._state == "Alarm":
            if self._door_ajar:
                self._send("error:13")
                return
            self._state = "Idle"
            self._substate = None
            self._send("[MSG:Caution: Unlocked]")
        self._limit_lock = False
        self._send("ok")

    def _homing_command(self, line: str) -> bool:
        if self._state not in {"Idle", "Alarm"}:
            self._send("error:8")
            return True
        if self._probe_lock:
            self._send("error:9")
            return True
        if self._settings.get(22, 0) != 1:
            self._send("error:5")
            return True
        if line == "$HZ" and not self.single_axis_homing:
            self._send("error:3")
            return True
        self._homing(line)
        return True

    def _sleep_command(self) -> None:
        if self._state not in {"Idle", "Alarm"}:
            self._send("error:8")
            return
        self._send("[MSG:Sleeping]")
        self._send("ok")
        self._state = "Sleep"
        self._substate = None

    def _setting_command(self, match: re.Match[str]) -> None:
        if self._state not in {"Idle", "Alarm"}:
            self._send("error:8")
            return
        self._settings[int(match.group(1))] = float(match.group(2))
        self._send("ok")

    def _modal_line(self) -> str:
        coord = f"G{53 + self._active_coord}"
        plane = "G17"
        units = "G21" if self._metric else "G20"
        distance = "G90" if self._absolute else "G91"
        return (
            f"[GC:{self._motion_code} {coord} {plane} {units} {distance} G94 "
            f"{self._spindle} {self._coolant} T0 F0 S0]"
        )

    def _gcode(self, line: str) -> None:
        parsed = self._parse_gcode(line)
        if parsed is None:
            return
        words, values, g_codes, m_codes = parsed
        if (0 in m_codes or 1 in m_codes) and self._handle_pause(line):
            return
        self._apply_gcode_modes(g_codes)
        if self._apply_gcode_commands(g_codes, values, line):
            return
        if 53 in g_codes:
            self._move(words, values, machine_override=True)
            return
        motion = self._gcode_motion(g_codes)
        if motion is not None:
            self._motion_code = f"G{int(motion)}"
            self._move(words, values)
            return
        self._finish_gcode(words, values, g_codes, m_codes)

    def _parse_gcode(
        self, line: str
    ) -> tuple[list[tuple[str, float]], dict[str, float], list[float], list[float]] | None:
        words = _parse_words(line)
        if words is None:
            self._send("error:2")
            return None
        g_codes: list[float] = []
        m_codes: list[float] = []
        values: dict[str, float] = {}
        for letter, value in words:
            if letter == "G":
                g_codes.append(value)
            elif letter == "M":
                m_codes.append(value)
            elif letter in _PARAM_LETTERS:
                values[letter] = value
            else:
                self._send("error:20")
                return None
        if any(_code_name("G", value) not in _SUPPORTED for value in g_codes):
            self._send("error:20")
            return None
        if any(_code_name("M", value) not in _SUPPORTED for value in m_codes):
            self._send("error:20")
            return None
        return words, values, g_codes, m_codes

    def _apply_gcode_modes(self, g_codes: list[float]) -> None:
        for value in g_codes:
            if value == 20:
                self._metric = False
            elif value == 21:
                self._metric = True
            elif value == 90:
                self._absolute = True
            elif value == 91:
                self._absolute = False
            elif 54 <= value <= 59:
                self._active_coord = int(value) - 53
                self._flag_wco_change()

    def _apply_gcode_commands(
        self, g_codes: list[float], values: dict[str, float], line: str
    ) -> bool:
        for value in g_codes:
            if value == 43.1:
                if "Z" not in values:
                    self._send("error:20")
                    return True
                self._tlo = values["Z"] * self._scale()
                self._flag_wco_change()
                self._send("ok")
                return True
            if value == 49:
                self._tlo = 0.0
                self._flag_wco_change()
                self._send("ok")
                return True
            if value == 10:
                self._g10(values)
                return True
            if value == 92:
                self._g92_command(values)
                return True
            if value == 92.1:
                self._g92 = (0.0, 0.0, 0.0)
                self._flag_wco_change()
                self._send("ok")
                return True
            if value in {38.2, 38.3}:
                self._probe_command(line)
                return True
        return False

    def _gcode_motion(self, g_codes: list[float]) -> float | None:
        return next((value for value in g_codes if value in {0.0, 1.0, 2.0, 3.0}), None)

    def _finish_gcode(
        self,
        words: list[tuple[str, float]],
        values: dict[str, float],
        g_codes: list[float],
        m_codes: list[float],
    ) -> None:
        for value in m_codes:
            self._apply_mcode(value)
        implicit = not m_codes and not g_codes and any(letter in values for letter in _AXES)
        if implicit:
            self._move(words, values)
            return
        self._send("ok")

    def _mcode(self, line: str) -> None:
        words = _parse_words(line)
        if words is None:
            self._send("error:2")
            return
        for letter, value in words:
            if letter == "M":
                code = f"M{int(value) if value.is_integer() else value}"
                if code not in _SUPPORTED:
                    self._send("error:20")
                    return
        for letter, value in words:
            if letter == "M":
                self._apply_mcode(value)
        self._send("ok")

    def _apply_mcode(self, value: float) -> None:
        if value == 3:
            self._spindle = "M3"
        elif value == 4:
            self._spindle = "M4"
        elif value == 5:
            self._spindle = "M5"
        elif value == 7:
            self._coolant = "M7"
        elif value == 8:
            self._coolant = "M8"
        elif value == 9:
            self._coolant = "M9"
        elif value in {2, 30}:
            self._motion_code = "G1"
            self._active_coord = 1
            self._absolute = True
            self._metric = True
            self._spindle = "M5"
            self._coolant = "M9"

    def _scale(self) -> float:
        return 1.0 if self._metric else 25.4

    def _machine_axis_word(self, axis: str, value: float, *, override: bool = False) -> float:
        scaled = value * self._scale()
        if override:
            return scaled
        index = _AXIS_INDEX[axis]
        offset = self._offsets[self._active_coord - 1]
        current = (self._x, self._y, self._z)[index]
        if self._absolute:
            tlo = self._tlo if axis == "Z" else 0.0
            return scaled + offset[index] + self._g92[index] + tlo
        return current + scaled

    def _move(
        self,
        words: list[tuple[str, float]],
        values: dict[str, float],
        *,
        machine_override: bool = False,
    ) -> None:
        target = [self._x, self._y, self._z]
        for axis in _AXES:
            if axis in values:
                target[_AXIS_INDEX[axis]] = self._machine_axis_word(
                    axis, values[axis], override=machine_override
                )
        self._apply_target(target)

    def _apply_target(self, target: list[float]) -> None:
        deltas = [target[i] - (self._x, self._y, self._z)[i] for i in range(3)]
        if not self._check_mode:
            blocked_axis = self._probe_down_axis(target)
            if blocked_axis is not None:
                self._send("[MSG:PROBE_EVENT axis=Z dir=-1 state=blocked]")
                self._state = "Idle"
                self._substate = None
                self._send("ok")
                return
        violation = self._soft_limit_violation(target)
        if violation is not None:
            axis, direction = violation
            self._latch_limit(axis, 0, pin=False)
            self._send(self._limit_event_text(axis, direction, "soft_cancelled"))
            self._state = "Idle"
            self._substate = None
            self._send("ok")
            return
        if self._check_mode:
            self._send("ok")
            return
        pending = self._limit_event_next
        if pending is not None:
            axis, direction, state = pending
            index = _AXIS_INDEX[axis]
            delta = deltas[index]
            if (delta > 0 and direction > 0) or (delta < 0 and direction < 0):
                self._limit_event_next = None
                self._latch_limit(axis, direction)
                self._state = "Idle"
                self._substate = None
                self._send(self._limit_event_text(axis, direction, state))
                self._send("ok")
                return
        if self._move_blocked_by_pin(deltas):
            self._send("ok")
            return
        old = (self._x, self._y, self._z)
        self._x, self._y, self._z = target[0], target[1], target[2]
        if self._x != old[0]:
            self.xy_steps.append(("X", self._x - old[0]))
        if self._y != old[1]:
            self.xy_steps.append(("Y", self._y - old[1]))
        self._clear_probe_after_retract()
        self._begin_delayed_completion()
        self._send("ok")

    def _probe_down_axis(self, target: list[float]) -> str | None:
        if not (self._probe_pin_active or "P" in self.pins):
            return None
        if target[2] < self._z:
            return "Z"
        return None

    def _soft_limit_violation(self, target: list[float]) -> tuple[str, int] | None:
        if self._settings.get(20, 0) != 1:
            return None
        for index, axis in enumerate(_AXES):
            travel = self._settings.get(130 + index, 0.0)
            if travel <= 0:
                continue
            if target[index] > 0.0 or target[index] < -travel:
                return axis, 1 if target[index] > 0.0 else -1
        return None

    def _move_blocked_by_pin(self, deltas: list[float]) -> bool:
        for axis, direction in self._limit_blocked:
            delta = deltas[_AXIS_INDEX[axis]]
            if (delta > 0 and direction > 0) or (delta < 0 and direction < 0):
                return True
        return False

    def _clear_probe_after_retract(self) -> None:
        if self._probe_pin_active and self._z > self._probe_surface(self._x, self._y):
            self._probe_pin_active = False

    def _settings_lines(self) -> tuple[str, ...]:
        lines: list[str] = []
        for key in sorted(self._settings):
            value = self._settings[key]
            rendered = str(int(value)) if value.is_integer() else _mm(value)
            lines.append(f"${key}={rendered}")
        return tuple(lines)

    def _jog(self, line: str) -> None:
        if self._state not in {"Idle", "Jog"}:
            self._send("error:8")
            return
        parsed = self._parse_jog(line[3:])
        if parsed is None:
            return
        relative, values = parsed
        target = self._jog_target_position(values, relative)
        deltas = [target[i] - (self._x, self._y, self._z)[i] for i in range(3)]
        if self._move_blocked_by_pin(deltas):
            self._send("ok")
            return
        if self._probe_down_axis(target) is not None:
            self._send("[MSG:PROBE_EVENT axis=Z dir=-1 state=blocked]")
            self._state = "Idle"
            self._substate = None
            self._send("ok")
            return
        violation = self._soft_limit_violation(target)
        if violation is not None:
            axis, direction = violation
            self._limit_lock = True
            self._send(self._limit_event_text(axis, direction, "soft_cancelled"))
            self._state = "Idle"
            self._substate = None
            self._send("error:15")
            return
        self._jog_target = (target[0], target[1], target[2])
        self._jog_polls = 0
        self._state = "Jog"
        self._substate = None
        self._send("ok")

    def _parse_jog(self, text: str) -> tuple[bool, dict[str, float]] | None:
        words = _parse_words(text)
        if words is None:
            self._send("error:16")
            return None
        relative = False
        values: dict[str, float] = {}
        has_feed = False
        for letter, value in words:
            if letter == "G":
                if value not in {90, 91}:
                    self._send("error:16")
                    return None
                relative = value == 91
            elif letter == "F":
                if value < 0:
                    self._send("error:4")
                    return None
                has_feed = True
            elif letter in _AXES:
                values[letter] = value
            else:
                self._send("error:16")
                return None
        if not has_feed:
            self._send("error:22")
            return None
        if not values:
            self._send("error:16")
            return None
        return relative, values

    def _jog_target_position(self, values: dict[str, float], relative: bool) -> list[float]:
        target = [self._x, self._y, self._z]
        offset = self._offsets[self._active_coord - 1]
        for axis, value in values.items():
            index = _AXIS_INDEX[axis]
            scaled = value * self._scale()
            if relative:
                target[index] += scaled
            else:
                tlo = self._tlo if axis == "Z" else 0.0
                target[index] = scaled + offset[index] + self._g92[index] + tlo
        return target

    def _jog_cancel(self) -> None:
        if self._state == "Jog":
            self._state = "Idle"
            self._substate = None
            self._jog_target = None
            self._jog_polls = 0

    def _g10(self, values: dict[str, float]) -> None:
        if "L" not in values or "P" not in values:
            self._send("error:20")
            return
        level = int(values["L"])
        point = int(values["P"])
        if level not in {2, 20} or not 0 <= point <= 6:
            self._send("error:20")
            return
        index = self._active_coord - 1 if point == 0 else point - 1
        offset = list(self._offsets[index])
        machine = (self._x, self._y, self._z)
        has_axis = False
        for axis in _AXES:
            if axis not in values:
                continue
            has_axis = True
            position = _AXIS_INDEX[axis]
            programmed = values[axis] * self._scale()
            if level == 20:
                tlo = self._tlo if axis == "Z" else 0.0
                offset[position] = machine[position] - self._g92[position] - tlo - programmed
            else:
                offset[position] = programmed
        if not has_axis:
            self._send("error:20")
            return
        self._offsets[index] = (offset[0], offset[1], offset[2])
        self._flag_wco_change()
        self._send("ok")

    def _g92_command(self, values: dict[str, float]) -> None:
        offset = list(self._g92)
        wcs = self._offsets[self._active_coord - 1]
        machine = (self._x, self._y, self._z)
        for axis in _AXES:
            if axis not in values:
                continue
            position = _AXIS_INDEX[axis]
            programmed = values[axis] * self._scale()
            tlo = self._tlo if axis == "Z" else 0.0
            offset[position] = machine[position] - wcs[position] - tlo - programmed
        self._g92 = (offset[0], offset[1], offset[2])
        self._flag_wco_change()
        self._send("ok")

    def _homing(self, line: str) -> None:
        if self._homing_reset_alarm is not None:
            number = self._homing_reset_alarm
            self._homing_reset_alarm = None
            self._homing_reset_silent = True
            self._state = "Alarm"
            self._substate = None
            self._send(f"ALARM:{number}")
            self._send("ok")
            self._send("Grbl 1.1f ['$' for help]")
            return
        probe_active = self._probe_pin_active or "P" in self._pins
        pulloff_mm = self._settings.get(27, 1.0)
        steps_per_mm = self._settings.get(102, 800.0)
        self.homing_pulloff_z_steps = max(1, round(pulloff_mm * steps_per_mm))
        self.homing_pulloff_probe_active = probe_active
        self._limit_pins = ""
        self._probe_pin_active = False
        self._remaining_polls = 0
        self._jog_target = None
        self._jog_polls = 0
        self._limit_blocked = set()
        if line == "$H":
            self._x = 0.0
            self._y = 0.0
        self._z = 0.0
        self._state = "Idle"
        self._substate = None
        self._send("ok")

    def _pauses(self, line: str) -> bool:
        return any(token in {"M0", "M00"} for token in line.split())

    def _parameters(self) -> None:
        for index, name in enumerate(("G54", "G55", "G56", "G57", "G58", "G59")):
            x, y, z = self._offsets[index]
            self._send(f"[{name}:{_mm(x)},{_mm(y)},{_mm(z)}]")
        for name in ("G28", "G30"):
            self._send(f"[{name}:0.000,0.000,0.000]")
        x, y, z = self._g92
        self._send(f"[G92:{_mm(x)},{_mm(y)},{_mm(z)}]")
        self._send(f"[TLO:{_mm(self._tlo)}]")
        self._send(self._prb_line())
        self._send("ok")

    def _prb_line(self) -> str:
        x, y, z, success = self._last_prb
        return f"[PRB:{_mm(x)},{_mm(y)},{_mm(z)}:{success}]"

    def _probe_command(self, line: str) -> None:
        words = _parse_words(line)
        if words is None:
            self._send("error:2")
            return
        values = {letter: value for letter, value in words if letter not in {"G", "M"}}
        self._probe(values)

    def _probe(self, values: dict[str, float]) -> None:
        self._probe_pin_active = False
        if self._check_mode:
            self._send("ok")
            return
        if self._probe_initial_trigger:
            self._state = "Alarm"
            self._substate = None
            self._send("ALARM:4")
            return
        target = self._z
        if "Z" in values:
            target = self._machine_axis_word("Z", values["Z"])
        surface = self._probe_surface(self._x, self._y)
        if surface < target:
            self._z = target
            self._last_prb = (self._x, self._y, target, 0)
            self._send(self._prb_line())
            self._state = "Alarm"
            self._substate = None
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
