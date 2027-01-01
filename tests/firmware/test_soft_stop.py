"""Host-side model and patch checks for the firmware soft-stop byte (0x87)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import pytest

PATCH = (
    Path(__file__).resolve().parents[2]
    / "firmware"
    / "grbl_cnc3020"
    / "patches"
    / "0007-soft-stop.patch"
)
AXES = ("X", "Y", "Z")


class State(StrEnum):
    IDLE = "Idle"
    CYCLE = "Cycle"
    JOG = "Jog"
    HOLD = "Hold"
    HOME = "Home"
    ALARM = "Alarm"


@dataclass
class Controller:
    state: State = State.IDLE
    spindle_on: bool = True
    position: dict[str, float] = field(default_factory=lambda: dict.fromkeys(AXES, -10.0))
    work_zero: dict[str, float] = field(default_factory=lambda: dict.fromkeys(AXES, -50.0))
    alarm: bool = False
    reset_count: int = 0
    flushes: int = 0
    homed: bool = False
    probe_cycle: bool = False

    def soft_stop(self) -> None:
        self.spindle_on = False
        if self.state in {State.CYCLE, State.JOG, State.HOLD, State.HOME}:
            self.state = State.IDLE
            self.flushes += 1
            self.probe_cycle = False

    def status(self) -> str:
        return self.state.value


def test_patch_defines_wire_byte_and_hooks() -> None:
    text = PATCH.read_text(encoding="utf-8")
    assert "CMD_SOFT_STOP 0x87" in text
    assert "limits_handle_soft_stop" in text
    assert "sys_rt_exec_soft_stop" in text
    assert "probe_aborted" in text
    assert "limits_flush_sync" in text
    assert "serial_reset_read_buffer" in text
    assert "sys.soft_stop" in text
    assert "spindle_stop();" in text
    handler = text.split("void limits_handle_soft_stop")[1].split("uint8_t limits_is_locked")[0]
    assert "spindle_stop();" in handler
    assert "mc_reset" not in handler
    assert "EXEC_RESET" not in handler
    assert "EXEC_ALARM" not in handler


@pytest.mark.parametrize("state", [State.CYCLE, State.JOG, State.HOLD, State.HOME])
def test_soft_stop_stops_to_idle_without_reset_alarm_or_position_loss(state: State) -> None:
    controller = Controller(state=state, probe_cycle=True)
    before = dict(controller.position)
    controller.soft_stop()
    assert controller.state is State.IDLE
    assert controller.spindle_on is False
    assert controller.position == before
    assert controller.work_zero == dict.fromkeys(AXES, -50.0)
    assert controller.alarm is False
    assert controller.reset_count == 0
    assert controller.flushes == 1
    assert controller.probe_cycle is False


def test_soft_stop_does_not_clear_an_alarm() -> None:
    controller = Controller(state=State.ALARM, alarm=True)
    controller.soft_stop()
    assert controller.state is State.ALARM
    assert controller.alarm is True
    assert controller.spindle_on is False
    assert controller.flushes == 0
