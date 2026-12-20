"""Host-side model of the limit-as-event contract (plan 008 TASK-5).

The model is the executable version of `firmware/grbl_cnc3020/design.md`: it
tracks the controller projection and the sender reaction, not stepper physics.
Each test maps to one row of the scenario table in that design.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

import pytest

AXES = ("X", "Y", "Z")
PULLOFF_MM = 2.0
PULLOFF_FEED = 50.0
TRAVEL_MM = 200.0


class State(StrEnum):
    IDLE = "Idle"
    JOG = "Jog"
    RAISE_Z = "RaiseZ"
    JOB = "Job"
    HOMING = "Home"


class EventState(StrEnum):
    CANCELLED = "cancelled"
    SOFT_CANCELLED = "soft_cancelled"
    IDLE = "idle"


def _signed(value: int) -> str:
    return f"{value:+d}" if value else "0"


@dataclass(frozen=True)
class LimitEvent:
    axis: str
    direction: int
    state: EventState

    @property
    def text(self) -> str:
        return (
            f"[MSG:LIMIT_EVENT axis={self.axis} "
            f"dir={_signed(self.direction)} state={self.state.value}]"
        )


@dataclass
class Controller:
    soft_limits: bool = False
    state: State = State.IDLE
    homing: bool = False
    position: dict[str, float] = field(default_factory=lambda: dict.fromkeys(AXES, 0.0))
    work_zero: dict[str, float] = field(default_factory=lambda: dict.fromkeys(AXES, -50.0))
    pins: set[str] = field(default_factory=set)
    blocked: set[tuple[str, int]] = field(default_factory=set)
    locked: bool = False
    reset_count: int = 0
    active: tuple[str, int] | None = None
    position_at_limit: dict[str, float] | None = None
    last_pulloff: tuple[str, float, float] | None = None
    jobs_started: int = 0
    jobs_cancelled: int = 0
    last_event: LimitEvent | None = None

    def start_job(self) -> None:
        self.jobs_started += 1
        self.state = State.JOB

    def begin_move(self, axis: str, direction: int, *, state: State = State.JOG) -> str:
        if (axis, direction) in self.blocked:
            return "blocked"
        self.active = (axis, direction)
        self.state = state
        return "ok"

    def trigger_hard_limit(self, axis: str) -> LimitEvent | None:
        if self.homing:
            return None
        self.position_at_limit = dict(self.position)
        direction = self.active[1] if self.active and self.active[0] == axis else 0
        if direction:
            self.blocked.add((axis, direction))
            self.position[axis] -= direction * PULLOFF_MM
            self.last_pulloff = (axis, PULLOFF_MM, PULLOFF_FEED)
        self.pins.add(axis)
        if self.state is State.JOB:
            self.jobs_cancelled += 1
        self.state = State.IDLE
        self.active = None
        self.locked = True
        self.last_event = LimitEvent(
            axis, direction, EventState.CANCELLED if direction else EventState.IDLE
        )
        return self.last_event

    def exceeds_soft_limit(self, axis: str, direction: int, distance: float) -> bool:
        target = self.position[axis] + direction * distance
        return target > 0.0 or target < -TRAVEL_MM

    def trigger_soft_limit(self, axis: str, direction: int) -> LimitEvent:
        if not self.soft_limits:
            raise RuntimeError("soft-limit path is disabled ($20=0)")
        self.position_at_limit = dict(self.position)
        if self.state is State.JOB:
            self.jobs_cancelled += 1
        self.state = State.IDLE
        self.active = None
        self.locked = True
        self.last_event = LimitEvent(axis, direction, EventState.SOFT_CANCELLED)
        return self.last_event

    def pin_clear(self, axis: str) -> None:
        self.pins.discard(axis)
        self.blocked = {item for item in self.blocked if item[0] != axis}

    def send_x(self) -> None:
        self.locked = False

    def gcode(self, line: str) -> str:
        return "error:9" if self.locked else "ok"

    def pn(self) -> str:
        return "".join(sorted(self.pins))

    def status_query(self) -> str:
        return self.state.value


@dataclass
class Sender:
    controller: Controller
    job_active: bool = False
    limit_hits: int = 0
    alerts: int = 0
    x_sent: int = 0
    reconnects: int = 0
    resent_blocks: int = 0

    def handle(self, event: LimitEvent | None) -> None:
        if event is None:
            return
        self.limit_hits += 1
        self.alerts += 1
        self.job_active = False
        if self.controller.locked:
            self.controller.send_x()
            self.x_sent += 1


def _jog_hit(axis: str = "X", direction: int = 1, state: State = State.JOG) -> tuple:
    controller = Controller()
    assert controller.begin_move(axis, direction, state=state) == "ok"
    return controller, controller.trigger_hard_limit(axis)


def test_limit_in_jog_stops_pulls_off_and_blocks_direction() -> None:
    controller = Controller()
    start = dict(controller.position)
    zero = dict(controller.work_zero)
    assert controller.begin_move("X", 1) == "ok"

    event = controller.trigger_hard_limit("X")

    assert event == LimitEvent("X", 1, EventState.CANCELLED)
    assert event.text == "[MSG:LIMIT_EVENT axis=X dir=+1 state=cancelled]"
    assert controller.state is State.IDLE
    assert controller.position["X"] == pytest.approx(start["X"] - PULLOFF_MM)
    assert controller.work_zero == zero
    assert ("X", 1) in controller.blocked
    assert controller.pins == {"X"}
    assert controller.last_pulloff == ("X", 2.0, 50.0)
    assert controller.locked


def test_limit_in_raise_z_pulls_off_down() -> None:
    controller, event = _jog_hit("Z", 1, State.RAISE_Z)

    assert event == LimitEvent("Z", 1, EventState.CANCELLED)
    assert controller.position["Z"] == pytest.approx(-PULLOFF_MM)
    assert ("Z", 1) in controller.blocked
    assert controller.state is State.IDLE


def test_limit_mid_job_cancels_once_and_is_not_resumed() -> None:
    controller = Controller()
    sender = Sender(controller=controller, job_active=True)
    controller.start_job()
    assert controller.begin_move("X", -1, state=State.JOB) == "ok"

    event = controller.trigger_hard_limit("X")
    sender.handle(event)

    assert event == LimitEvent("X", -1, EventState.CANCELLED)
    assert controller.jobs_started == 1
    assert controller.jobs_cancelled == 1
    assert sender.job_active is False
    assert sender.limit_hits == 1
    assert sender.alerts == 1
    assert sender.x_sent == 1
    assert sender.reconnects == 0
    assert sender.resent_blocks == 0
    assert controller.locked is False


def test_opposite_direction_and_other_axes_proceed() -> None:
    controller, _ = _jog_hit("X", 1)

    assert controller.begin_move("X", -1) == "ok"
    assert controller.begin_move("Y", 1) == "ok"


def test_pin_clear_releases_the_block() -> None:
    controller, _ = _jog_hit("X", 1)

    controller.pin_clear("X")

    assert controller.blocked == set()
    assert controller.pins == set()
    assert controller.begin_move("X", 1) == "ok"


def test_no_reset_and_no_alarm_on_a_limit() -> None:
    for axis, direction in (("X", 1), ("Y", -1), ("Z", 1)):
        controller, _ = _jog_hit(axis, direction)
        assert controller.reset_count == 0
        assert controller.state is State.IDLE
        assert "Alarm" not in controller.status_query()


def test_machine_position_is_exact_and_work_zero_is_unchanged() -> None:
    controller = Controller()
    start = dict(controller.position)
    zero = dict(controller.work_zero)
    assert controller.begin_move("X", -1) == "ok"

    controller.trigger_hard_limit("X")

    assert controller.position_at_limit == start
    assert controller.work_zero == zero
    assert controller.position["X"] == pytest.approx(start["X"] + PULLOFF_MM)


def test_status_is_idle_after_pull_off() -> None:
    controller, _ = _jog_hit()

    assert controller.status_query() == "Idle"
    assert "X" in controller.pn()


def test_soft_limit_rejects_before_motion() -> None:
    controller = Controller(soft_limits=True)
    controller.position["X"] = -199.5
    start = dict(controller.position)
    assert controller.begin_move("X", -1) == "ok"
    assert controller.exceeds_soft_limit("X", -1, 1.0)

    event = controller.trigger_soft_limit("X", -1)

    assert event == LimitEvent("X", -1, EventState.SOFT_CANCELLED)
    assert event.text == "[MSG:LIMIT_EVENT axis=X dir=-1 state=soft_cancelled]"
    assert controller.position == start
    assert controller.position_at_limit == start
    assert controller.pins == set()
    assert controller.blocked == set()
    assert controller.last_pulloff is None
    assert controller.locked
    assert controller.state is State.IDLE


def test_soft_limit_cancels_a_job() -> None:
    controller = Controller(soft_limits=True)
    controller.start_job()
    assert controller.begin_move("X", -1, state=State.JOB) == "ok"

    controller.trigger_soft_limit("X", -1)

    assert controller.jobs_cancelled == 1
    assert controller.state is State.IDLE


def test_soft_limit_path_is_not_exercised_when_disabled() -> None:
    controller = Controller(soft_limits=False)

    with pytest.raises(RuntimeError):
        controller.trigger_soft_limit("X", -1)


def test_idle_engaged_pin_reports_unknown_direction() -> None:
    controller = Controller()
    controller.pins.add("X")
    start = dict(controller.position)

    event = controller.trigger_hard_limit("X")

    assert event == LimitEvent("X", 0, EventState.IDLE)
    assert event.text == "[MSG:LIMIT_EVENT axis=X dir=0 state=idle]"
    assert controller.position == start
    assert controller.last_pulloff is None
    assert controller.blocked == set()
    assert controller.locked
    assert controller.state is State.IDLE


def test_shared_pin_uses_the_active_block_direction() -> None:
    plus = Controller()
    assert plus.begin_move("X", 1) == "ok"
    plus_event = plus.trigger_hard_limit("X")

    minus = Controller()
    assert minus.begin_move("X", -1) == "ok"
    minus_event = minus.trigger_hard_limit("X")

    assert plus.pins == {"X"}
    assert minus.pins == {"X"}
    assert plus_event == LimitEvent("X", 1, EventState.CANCELLED)
    assert minus_event == LimitEvent("X", -1, EventState.CANCELLED)


def test_error_9_lock_clears_with_dollar_x() -> None:
    controller, _ = _jog_hit()

    assert controller.gcode("G0 X1") == "error:9"
    assert controller.status_query() == "Idle"
    controller.send_x()
    assert controller.gcode("G0 X1") == "ok"


def test_dollar_x_does_not_release_an_engaged_block() -> None:
    controller, _ = _jog_hit()

    controller.send_x()

    assert controller.locked is False
    assert ("X", 1) in controller.blocked
    assert controller.begin_move("X", 1) == "blocked"
    controller.pin_clear("X")
    assert controller.begin_move("X", 1) == "ok"


@pytest.mark.parametrize(
    ("event", "text"),
    [
        (
            LimitEvent("X", 1, EventState.CANCELLED),
            "[MSG:LIMIT_EVENT axis=X dir=+1 state=cancelled]",
        ),
        (
            LimitEvent("Y", -1, EventState.CANCELLED),
            "[MSG:LIMIT_EVENT axis=Y dir=-1 state=cancelled]",
        ),
        (
            LimitEvent("Z", -1, EventState.SOFT_CANCELLED),
            "[MSG:LIMIT_EVENT axis=Z dir=-1 state=soft_cancelled]",
        ),
        (
            LimitEvent("X", 0, EventState.IDLE),
            "[MSG:LIMIT_EVENT axis=X dir=0 state=idle]",
        ),
    ],
)
def test_event_text_contract(event: LimitEvent, text: str) -> None:
    assert event.text == text


def test_homing_is_unchanged() -> None:
    controller = Controller(homing=True)
    assert controller.begin_move("X", 1) == "ok"

    event = controller.trigger_hard_limit("X")

    assert event is None
    assert controller.locked is False
    assert controller.pins == set()
    assert controller.reset_count == 0


def test_sender_records_limit_hit_and_sends_one_dollar_x() -> None:
    controller, event = _jog_hit()
    sender = Sender(controller=controller, job_active=True)

    sender.handle(event)
    sender.handle(event)

    assert sender.limit_hits == 2
    assert sender.x_sent == 1
    assert controller.locked is False
    assert sender.reconnects == 0
    assert sender.resent_blocks == 0


def test_pull_off_comes_from_the_limits_contract() -> None:
    controller, _ = _jog_hit()

    assert controller.last_pulloff == ("X", PULLOFF_MM, PULLOFF_FEED)


def test_fake_grbl_emits_the_same_limit_event_text_and_lock_semantics() -> None:
    from tools.cnc_sender.fake_grbl import FakeGrbl

    fake = FakeGrbl()
    fake.limit_event_next("X", 1, "cancelled")
    fake.write(b"G1 X5 F100\n")
    reply = fake.read().decode("utf-8")
    assert LimitEvent("X", 1, EventState.CANCELLED).text in reply
    assert fake.limit_lock is True
    assert "|Pn:X" in (fake.write(b"?\n") or fake.read().decode("utf-8"))
    assert "|Pn:X" in (fake.write(b"?\n") or fake.read().decode("utf-8"))
    fake.write(b"G0 X-1\n")
    assert "error:9" in fake.read().decode("utf-8")
    fake.write(b"$X\n")
    assert "ok" in fake.read().decode("utf-8")
    assert fake.limit_lock is False
    assert "|Pn:X" in (fake.write(b"?\n") or fake.read().decode("utf-8"))

    soft = FakeGrbl()
    soft.set_setting(20, 1)
    soft.set_travel(200, 200, 200)
    soft.write(b"G1 X-201 F100\n")
    soft_reply = soft.read().decode("utf-8")
    assert LimitEvent("X", -1, EventState.SOFT_CANCELLED).text in soft_reply
    assert soft.position == (0.0, 0.0, 0.0)
    assert "|Pn:" not in soft.read().decode("utf-8")

    idle = FakeGrbl()
    idle.engage_limit_pin("Y")
    idle_reply = idle.read().decode("utf-8")
    assert LimitEvent("Y", 0, EventState.IDLE).text in idle_reply
    assert idle.limit_lock is True
