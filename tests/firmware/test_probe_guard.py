"""Host-side model of the always-on Z-down probe guard (plan 014 TASK-4).

The model mirrors the firmware projection in `firmware/grbl_cnc3020/design.md`:
it tracks machine position in steps, the probe pin, the G38.x cycle exemption,
the homing state and the shared stop/flush primitive, not stepper physics or
electrical timing. Each test maps to one row of the probe-guard scenario table.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import pytest

AXES = ("X", "Y", "Z")
PATCH = (
    Path(__file__).resolve().parents[2]
    / "firmware"
    / "grbl_cnc3020"
    / "patches"
    / "0005-probe-guard.patch"
)


class State(StrEnum):
    IDLE = "Idle"
    CYCLE = "Cycle"
    JOG = "Jog"
    HOMING = "Home"


class EventState(StrEnum):
    STOPPED = "stopped"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class ProbeGuardEvent:
    state: EventState

    @property
    def text(self) -> str:
        return f"[MSG:PROBE_EVENT axis=Z dir=-1 state={self.state.value}]"


@dataclass
class ProbeController:
    state: State = State.IDLE
    position: dict[str, float] = field(default_factory=lambda: {"X": 0.0, "Y": 0.0, "Z": 0.0})
    work_zero: dict[str, float] = field(default_factory=lambda: {"X": -10.0, "Y": -20.0, "Z": -5.0})
    limit_pins: str = "X"
    probe_triggered: bool = False
    probe_cycle: bool = False
    probe_succeeded: bool = False
    events: list[ProbeGuardEvent] = field(default_factory=list)
    locked: bool = False
    alarm: bool = False
    reset_count: int = 0
    pulloff_count: int = 0
    dollar_x_sent: int = 0
    flushed: int = 0
    stop_and_flush_calls: int = 0
    decelerated_stops: int = 0
    homing_aborted: bool = False
    homing_coordinate_writes: int = 0
    z_moved_in_block: bool = False
    pending_guard: EventState | None = None

    def flush_sync(self) -> None:
        self.flushed += 1
        self.z_moved_in_block = False

    def stop_and_flush(self, *, decelerate: bool) -> None:
        self.stop_and_flush_calls += 1
        if decelerate and self.state in (State.CYCLE, State.JOG):
            self.decelerated_stops += 1
        self.state = State.IDLE
        self.flush_sync()

    def trigger_limit_stop(self) -> None:
        self.stop_and_flush(decelerate=True)

    def _trigger_guard(self, event_state: EventState) -> ProbeGuardEvent:
        self.pending_guard = event_state
        was_homing = self.state is State.HOMING
        if event_state is EventState.STOPPED and self.state in (State.CYCLE, State.JOG):
            self.stop_and_flush(decelerate=True)
        else:
            self.stop_and_flush(decelerate=False)
        if was_homing:
            self.homing_aborted = True
        self.pending_guard = None
        event = ProbeGuardEvent(event_state)
        self.events.append(event)
        return event

    def pn(self) -> str:
        return self.limit_pins

    def status(self) -> str:
        return self.state.value

    def run_block(
        self,
        moves: dict[str, int],
        *,
        state: State = State.CYCLE,
        trigger_after_z_steps: int | None = None,
        probe_cycle: bool = False,
    ) -> tuple[list[tuple[str, int]], ProbeGuardEvent | None]:
        self.state = state
        self.probe_cycle = probe_cycle
        self.z_moved_in_block = False
        z_down = moves.get("Z", 0) < 0
        sequence: list[tuple[str, int]] = []
        for axis in AXES:
            count = moves.get(axis, 0)
            if count:
                sequence.extend([(axis, 1 if count > 0 else -1)] * abs(count))
        executed: list[tuple[str, int]] = []
        z_steps = 0
        for axis, direction in sequence:
            if (
                not self.probe_cycle
                and self.state is not State.HOMING
                and self.probe_triggered
                and z_down
            ):
                event_state = EventState.STOPPED if self.z_moved_in_block else EventState.BLOCKED
                return executed, self._trigger_guard(event_state)
            if self.probe_cycle and self.probe_triggered and not self.probe_succeeded:
                self.probe_succeeded = True
                self.state = State.IDLE
                self.flush_sync()
                return executed, None
            self.position[axis] += float(direction)
            executed.append((axis, direction))
            if axis == "Z":
                self.z_moved_in_block = True
                if direction < 0:
                    z_steps += 1
                    if trigger_after_z_steps is not None and z_steps == trigger_after_z_steps:
                        self.probe_triggered = True
        self.state = State.IDLE
        self.probe_cycle = False
        return executed, None


@pytest.mark.parametrize("state", [State.CYCLE, State.JOG])
@pytest.mark.parametrize("mode", ["G0", "G1", "arc", "jog"])
def test_blocked_at_block_start_refuses_before_any_z_step(state: State, mode: str) -> None:
    controller = ProbeController(probe_triggered=True)
    start = dict(controller.position)
    zero = dict(controller.work_zero)

    executed, event = controller.run_block({"Z": -5}, state=state)

    assert mode  # every motion source reaches the same stepper ISR guard
    assert executed == []
    assert event == ProbeGuardEvent(EventState.BLOCKED)
    assert event is not None
    assert event.text == "[MSG:PROBE_EVENT axis=Z dir=-1 state=blocked]"
    assert controller.position == start
    assert controller.work_zero == zero
    assert controller.flushed == 1
    assert controller.decelerated_stops == 0
    assert controller.state is State.IDLE
    assert controller.locked is False
    assert controller.alarm is False
    assert controller.reset_count == 0
    assert controller.pulloff_count == 0
    assert controller.dollar_x_sent == 0


@pytest.mark.parametrize("state", [State.CYCLE, State.JOG])
def test_stopped_in_active_block_uses_shared_decelerated_stop(state: State) -> None:
    controller = ProbeController()
    start = dict(controller.position)
    zero = dict(controller.work_zero)

    executed, event = controller.run_block({"Z": -5}, state=state, trigger_after_z_steps=2)

    assert executed == [("Z", -1), ("Z", -1)]
    assert event == ProbeGuardEvent(EventState.STOPPED)
    assert event is not None
    assert event.text == "[MSG:PROBE_EVENT axis=Z dir=-1 state=stopped]"
    assert controller.position["Z"] == start["Z"] - 2.0
    assert controller.work_zero == zero
    assert controller.flushed == 1
    assert controller.decelerated_stops == 1
    assert controller.stop_and_flush_calls == 1
    assert controller.state is State.IDLE
    assert controller.locked is False
    assert controller.alarm is False
    assert controller.reset_count == 0
    assert controller.pulloff_count == 0
    assert controller.dollar_x_sent == 0


def test_z_up_is_allowed_while_probe_pin_is_active() -> None:
    controller = ProbeController(probe_triggered=True)
    start = dict(controller.position)

    executed, event = controller.run_block({"Z": 3})

    assert event is None
    assert controller.events == []
    assert executed == [("Z", 1)] * 3
    assert controller.position["Z"] == start["Z"] + 3.0
    assert controller.state is State.IDLE


def test_xy_motion_is_unaffected_while_probe_pin_is_active() -> None:
    controller = ProbeController(probe_triggered=True)
    start = dict(controller.position)

    executed, event = controller.run_block({"X": 2, "Y": -2})

    assert event is None
    assert controller.events == []
    assert executed == [("X", 1), ("X", 1), ("Y", -1), ("Y", -1)]
    assert controller.position["X"] == start["X"] + 2.0
    assert controller.position["Y"] == start["Y"] - 2.0
    assert controller.position["Z"] == start["Z"]
    assert controller.state is State.IDLE


def test_new_z_down_while_pin_active_is_blocked_again() -> None:
    controller = ProbeController(probe_triggered=True)

    _, first = controller.run_block({"Z": -1})
    _, second = controller.run_block({"Z": -1})

    assert first == second == ProbeGuardEvent(EventState.BLOCKED)
    assert [event.state for event in controller.events] == [
        EventState.BLOCKED,
        EventState.BLOCKED,
    ]


def test_g38_probe_cycle_is_exempt_and_keeps_probe_contact_path() -> None:
    controller = ProbeController()

    executed, event = controller.run_block({"Z": -4}, trigger_after_z_steps=1, probe_cycle=True)

    assert event is None
    assert controller.events == []
    assert controller.probe_succeeded is True
    assert controller.alarm is False
    assert executed == [("Z", -1)]
    assert controller.state is State.IDLE


def test_g38_post_contact_tail_emits_no_duplicate_event() -> None:
    controller = ProbeController(
        probe_triggered=True,
        probe_cycle=True,
        probe_succeeded=True,
        z_moved_in_block=True,
    )

    _, event = controller.run_block({"Z": -2}, probe_cycle=True)

    assert event is None
    assert controller.events == []
    assert controller.alarm is False


@pytest.mark.parametrize(
    ("probe_triggered", "trigger_after"),
    [
        (True, None),
        (False, 2),
    ],
)
def test_homing_z_down_is_exempt_from_the_probe_guard(
    probe_triggered: bool,
    trigger_after: int | None,
) -> None:
    controller = ProbeController(probe_triggered=probe_triggered)
    start = dict(controller.position)
    zero = dict(controller.work_zero)

    executed, event = controller.run_block(
        {"Z": -5},
        state=State.HOMING,
        trigger_after_z_steps=trigger_after,
    )

    assert event is None
    assert controller.events == []
    assert controller.homing_aborted is False
    assert executed == [("Z", -1)] * 5
    assert controller.state is State.IDLE
    assert controller.position["Z"] == start["Z"] - 5.0
    assert controller.work_zero == zero
    assert controller.alarm is False
    assert controller.locked is False
    assert controller.reset_count == 0


def test_event_text_for_both_states_is_exact() -> None:
    assert (
        ProbeGuardEvent(EventState.STOPPED).text == "[MSG:PROBE_EVENT axis=Z dir=-1 state=stopped]"
    )
    assert (
        ProbeGuardEvent(EventState.BLOCKED).text == "[MSG:PROBE_EVENT axis=Z dir=-1 state=blocked]"
    )


def test_status_and_pn_stay_responsive_after_both_events() -> None:
    blocked = ProbeController(probe_triggered=True)
    blocked.run_block({"Z": -1})
    assert blocked.status() == "Idle"
    assert blocked.pn() == "X"

    stopped = ProbeController()
    stopped.run_block({"Z": -5}, trigger_after_z_steps=1)
    assert stopped.status() == "Idle"
    assert stopped.pn() == "X"


def test_limit_and_probe_stopped_share_one_stop_primitive() -> None:
    controller = ProbeController(probe_triggered=True)
    controller.trigger_limit_stop()
    limit_calls = controller.stop_and_flush_calls
    limit_stops = controller.decelerated_stops

    controller.probe_triggered = False
    controller.run_block({"Z": -5}, trigger_after_z_steps=1)

    assert controller.stop_and_flush_calls == limit_calls + 1
    assert controller.decelerated_stops == limit_stops + 1


def test_probe_guard_patch_contract() -> None:
    text = PATCH.read_text(encoding="utf-8")
    added = "\n".join(
        line for line in text.splitlines() if line.startswith("+") and not line.startswith("+++")
    )
    assert "a/grbl/limits.c" in text
    assert "a/grbl/stepper.c" in text
    assert "a/grbl/report.c" in text
    assert "a/grbl/motion_control.c" in text
    assert "a/grbl/system.h" in text
    assert "a/grbl/protocol.c" in text
    assert "a/grbl/limits.h" in text
    assert "a/grbl/report.h" in text
    assert "static void limits_stop_and_flush()" in added
    assert added.count("limits_stop_and_flush();") >= 3
    assert "limits_handle_probe_guard" in added
    assert "report_probe_guard_event" in added
    assert "probe_get_state()" in added
    assert "sys.probe_cycle" in added
    assert "sys.state != STATE_HOMING" in added
    assert "[MSG:PROBE_EVENT axis=Z dir=-1 state=" in added
    assert "mc_reset" not in added
    assert "EXEC_ALARM" not in added
    assert "limits_pull_off(" not in added
    assert "$X" not in added
    assert "vendor/grbl" not in text


def test_fake_grbl_matches_probe_guard_contract_and_g38_exemption() -> None:
    from tools.cnc_sender.fake_grbl import FakeGrbl

    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 1.0)
    fake.write(b"G38.2 Z-1 F20\n")
    contact = fake.read().decode("utf-8")
    assert "[PRB:0.000,0.000,1.000:1]" in contact
    assert "PROBE_EVENT" not in contact
    fake.write(b"G1 Z0 F20\n")
    reply = fake.read().decode("utf-8")
    assert ProbeGuardEvent(EventState.BLOCKED).text in reply
    assert fake.position[2] == 1.0
    assert fake.state == "Idle"
    assert fake.limit_lock is False
    fake.write(b"G0 Z5\n")
    assert "ok" in fake.read().decode("utf-8")
    assert fake.position[2] == 5.0
