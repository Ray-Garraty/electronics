from __future__ import annotations

import math
import threading
from pathlib import Path

import pytest

from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.limits_config import LimitsConfig, load_limits_config
from tools.cnc_sender.motion import (
    MotionCancelledError,
    MotionError,
    cancel_jog,
    goto_work_xy,
    home,
    jog,
    jog_to_limit,
    raise_z,
    set_work_xy_zero,
    wait_idle,
)
from tools.cnc_sender.session import ProbeGuardError, Session, SessionError

REPO_ROOT = Path(__file__).parents[2]
LIMITS = load_limits_config(REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml")
FIXED_TS = "2026-12-14T00:00:00+00:00"


def _session(tmp_path: Path, fake: FakeGrbl | None = None) -> tuple[Session, Path, FakeGrbl]:
    transport = fake if fake is not None else FakeGrbl()
    journal = tmp_path / "motion.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    return session, journal, transport


def _lines(fake: FakeGrbl) -> list[str]:
    return list(fake.written)


def test_jog_accepts_any_step_in_the_linear_range(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    for step in (0.01, 0.1, 0.5, 1.0, 3.47, 5.0, 10.0):
        before = len(fake.written)
        jog(session, "X", 1, step, None, LIMITS)
        expected = f"$J=G91 X+{step:.3f} F200"
        assert expected in fake.written[before:]
    session.release()


@pytest.mark.parametrize("step", [0.001, 10.5, -1.0, float("nan")])
def test_jog_rejects_a_step_outside_the_range(tmp_path: Path, step: float) -> None:
    session, _journal, _fake = _session(tmp_path)
    with pytest.raises(MotionError, match="step"):
        jog(session, "X", 1, step, None, LIMITS)
    session.release()


def test_jog_rejects_an_unknown_axis_or_direction(tmp_path: Path) -> None:
    session, _journal, _fake = _session(tmp_path)
    with pytest.raises(MotionError, match="axis"):
        jog(session, "A", 1, 1.0, None, LIMITS)
    with pytest.raises(MotionError, match="direction"):
        jog(session, "X", 0, 1.0, None, LIMITS)
    session.release()


def test_feed_is_capped_only_for_xy_and_downward_z(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    with pytest.raises(MotionError, match="feed"):
        jog(session, "X", 1, 1.0, LIMITS.max_feed_xy + 1, LIMITS)
    with pytest.raises(MotionError, match="feed"):
        jog(session, "Z", -1, 1.0, LIMITS.max_feed_z + 1, LIMITS)
    with pytest.raises(MotionError, match="feed"):
        jog(session, "X", 1, 1.0, 0, LIMITS)
    jog(session, "Z", -1, 1.0, LIMITS.max_feed_z, LIMITS)
    fast_up = LIMITS.max_feed_z + 100
    before = len(fake.written)
    jog(session, "Z", 1, 1.0, fast_up, LIMITS)
    assert f"$J=G91 Z+1.000 F{fast_up:g}" in fake.written[before:]
    session.release()


def test_second_jog_is_refused_while_one_is_active(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    session.command("$J=G91 X1.000 F100", actor="manual")
    assert fake.state == "Jog"
    with pytest.raises(MotionError, match="Idle"):
        jog(session, "X", 1, 1.0, None, LIMITS)
    session.release()


def test_cancel_jog_sends_the_realtime_byte(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    session.command("$J=G91 X5.000 F100", actor="manual")
    assert fake.state == "Jog"
    cancel_jog(session)
    assert fake.state == "Idle"
    session.release()
    events = list(read_events(journal))
    realtime = [event for event in events if event.type == "realtime_cmd"]
    assert [event.payload.get("byte") for event in realtime] == ["85"]
    assert any(event.type == "jog_cancel" for event in events)


def test_limit_hit_unlocks_once_and_blocks_only_the_hitting_direction(
    tmp_path: Path,
) -> None:
    session, journal, fake = _session(tmp_path)
    fake.alarm_next(1)
    jog(session, "X", 1, 1.0, None, LIMITS)
    events = list(read_events(journal))
    hits = [event for event in events if event.type == "limit_hit"]
    assert len(hits) == 1
    assert hits[0].payload.get("axis") == "X"
    assert hits[0].payload.get("direction") == 1
    assert hits[0].payload.get("code") == "ALARM:1"
    assert not any(
        event.type == "line_sent" and event.payload.get("line") == "$X" for event in events
    )
    assert session.machine.state == "Alarm"
    session.command("$X", actor="operator")
    session.poll_status(actor="operator")
    events = list(read_events(journal))
    unlocks = [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]
    assert len(unlocks) == 1
    assert unlocks[0].actor == "operator"
    assert not any(
        event.type == "line_sent" and event.payload.get("line") == "$H" for event in events
    )
    fake.set_pins("X")
    with pytest.raises(MotionError, match="direction"):
        jog(session, "X", 1, 1.0, None, LIMITS)
    jog(session, "X", -1, 1.0, None, LIMITS)
    session.release()


def test_pin_clear_releases_the_blocked_direction(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    fake.limit_event_next("X", 1, "cancelled")
    jog(session, "X", 1, 1.0, None, LIMITS)
    events = list(read_events(journal))
    unlocks = [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]
    assert len(unlocks) == 1
    fake.set_pins("X")
    with pytest.raises(MotionError, match="direction"):
        jog(session, "X", 1, 1.0, None, LIMITS)
    fake.set_pins("")
    jog(session, "X", 1, 1.0, None, LIMITS)
    session.release()


def test_jog_never_emits_a_modal_g91(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    jog(session, "Y", -1, 1.0, None, LIMITS)
    session.release()
    for line in _lines(fake):
        if "G91" in line:
            assert line.startswith("$J=G91 ")
    assert "G91" not in [line.strip() for line in fake.written]


def test_jog_records_start_and_end_events(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    jog(session, "X", 1, 1.0, None, LIMITS)
    session.release()
    events = list(read_events(journal))
    starts = [event for event in events if event.type == "jog_start"]
    ends = [event for event in events if event.type == "jog_end"]
    assert len(starts) == 1
    assert starts[0].payload.get("line") == "$J=G91 X+1.000 F200"
    assert len(ends) == 1
    assert ends[0].payload.get("outcome") == "completed"


class _StuckFake(FakeGrbl):
    def _status(self) -> None:
        self._send("<Jog|MPos:0.000,0.000,0.000>")


def test_jog_to_limit_sends_one_travel_jog_and_stops_on_the_limit(tmp_path: Path) -> None:
    travel = LIMITS.travel_x_mm
    assert travel is not None
    session, journal, fake = _session(tmp_path)
    fake.limit_event_next("X", 1, "cancelled")
    result = jog_to_limit(session, "X", 1, 50.0, LIMITS)
    session.release()
    assert result == "limit"
    jogs = [line for line in fake.written if line.startswith("$J=G91 X")]
    assert jogs == [f"$J=G91 X+{travel:.3f} F50"]
    events = list(read_events(journal))
    hits = [event for event in events if event.type == "limit_hit"]
    assert len(hits) == 1
    assert hits[0].payload.get("axis") == "X"
    unlocks = [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]
    assert len(unlocks) == 1


def test_jog_to_limit_uses_the_axis_travel_and_direction(tmp_path: Path) -> None:
    travel = LIMITS.travel_z_mm
    assert travel is not None
    session, _journal, fake = _session(tmp_path)
    fake.limit_event_next("Z", -1, "cancelled")
    result = jog_to_limit(session, "Z", -1, None, LIMITS)
    session.release()
    assert result == "limit"
    assert f"$J=G91 Z-{travel:.3f} F200" in fake.written


def test_jog_to_limit_requires_the_axis_travel(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    example = load_limits_config(REPO_ROOT / "lib" / "machine" / "example" / "limits.yaml")
    with pytest.raises(MotionError, match="travel"):
        jog_to_limit(session, "X", 1, 200.0, example)
    session.release()
    assert not any(line.startswith("$J=") for line in fake.written)


def test_jog_to_limit_fails_closed_at_the_travel_bound(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    with pytest.raises(MotionError, match="bound"):
        jog_to_limit(session, "X", 1, 200.0, LIMITS)
    session.release()
    ends = [event for event in read_events(journal) if event.type == "jog_end"]
    assert ends[-1].payload.get("outcome") == "completed"


def test_wait_idle_can_be_cancelled_without_a_timeout(tmp_path: Path) -> None:
    session, _journal, _fake = _session(tmp_path, _StuckFake())
    with pytest.raises(MotionCancelledError):
        wait_idle(session, cancel=lambda: True)
    session.release()


def test_limits_are_a_valid_limits_config() -> None:
    assert isinstance(LIMITS, LimitsConfig)


def _g54_lines(session: Session) -> list[str]:
    return [line for line in session.command("$#", actor="manual") if line.startswith("[G54:")]


def test_work_zero_changes_only_g54_xy(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    session.command("G0 X10 Y5 Z2", actor="manual")
    session.command("G10 L20 P1 Z0", actor="manual")
    assert _g54_lines(session) == ["[G54:0.000,0.000,2.000]"]
    start = len(fake.written)
    set_work_xy_zero(session)
    g10 = [line for line in fake.written[start:] if line.startswith("G10")]
    assert g10 == ["G10 L20 P1 X0 Y0"]
    assert _g54_lines(session) == ["[G54:10.000,5.000,2.000]"]
    assert "[G54:10.000,5.000,2.000]" in session.machine.baseline["$#"]
    session.release()
    events = list(read_events(journal))
    zeros = [event for event in events if event.type == "work_zero"]
    assert len(zeros) == 1
    payload = zeros[0].payload
    assert payload.get("old_g54_x") == 0.0
    assert payload.get("old_g54_y") == 0.0
    assert payload.get("new_g54_x") == 10.0
    assert payload.get("new_g54_y") == 5.0


def test_work_zero_sets_only_xy_without_g92_reference(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path, _NoG92Fake())
    start = len(fake.written)
    set_work_xy_zero(session)
    g10 = [line for line in fake.written[start:] if line.startswith("G10")]
    session.release()
    assert g10 == ["G10 L20 P1 X0 Y0"]
    assert not any("Z" in line for line in g10)


def test_work_zero_rejects_a_non_idle_machine(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    fake.set_state("Hold")
    with pytest.raises(MotionError, match="Idle"):
        set_work_xy_zero(session)
    session.release()


def test_goto_work_moves_only_xy_without_z(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    start = len(fake.written)
    goto_work_xy(session, LIMITS)
    lines = [line for line in fake.written[start:] if line != "?"]
    assert lines == ["G21 G90 G94", "G1 X0 Y0 F200"]
    assert not any("Z" in line for line in lines)
    assert _g54_lines(session) == ["[G54:0.000,0.000,0.000]"]
    session.release()
    events = list(read_events(journal))
    starts = [event for event in events if event.type == "goto_work_start"]
    ends = [event for event in events if event.type == "goto_work_end"]
    assert len(starts) == 1
    assert len(ends) == 1
    assert ends[0].payload.get("outcome") == "completed"
    assert ends[0].payload.get("position") == [0.0, 0.0, 0.0]


def test_goto_work_uses_the_requested_feed_and_rejects_over_cap(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    start = len(fake.written)
    goto_work_xy(session, LIMITS, feed=85.0)
    lines = [line for line in fake.written[start:] if line != "?"]
    assert lines == ["G21 G90 G94", "G1 X0 Y0 F85"]
    with pytest.raises(MotionError, match="exceeds"):
        goto_work_xy(session, LIMITS, feed=LIMITS.max_feed_xy + 1)
    session.release()
    events = list(read_events(journal))
    starts = [event for event in events if event.type == "goto_work_start"]
    assert starts[0].payload.get("feed") == 85.0


def test_goto_work_rejects_a_non_idle_machine(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    fake.set_state("Hold")
    with pytest.raises(MotionError, match="Idle"):
        goto_work_xy(session, LIMITS)
    session.release()


def test_home_requires_the_setting_and_never_sends_h_on_a_refusal(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    fake.set_setting(22, 0)
    with pytest.raises(MotionError, match="22"):
        home(session)
    session.release()
    assert "$H" not in fake.written
    assert not any("HZ" in line for line in fake.written)


def test_home_runs_one_cycle_and_records_success(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    home(session)
    session.release()
    assert fake.written.count("$H") == 1
    assert not any("HZ" in line for line in fake.written)
    events = list(read_events(journal))
    starts = [event for event in events if event.type == "home_start"]
    ends = [event for event in events if event.type == "home_end"]
    assert len(starts) == 1
    assert len(ends) == 1
    assert "home_fail" not in [event.type for event in events]
    assert ends[0].payload.get("position") == [0.0, 0.0, 0.0]
    assert ends[0].payload.get("duration_s") is not None


def test_home_returns_after_alarm8_reset_banner_on_a_silent_controller(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.homing_alarm_then_reset(8)
    journal = tmp_path / "home_reset.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
    )
    session.open("fake")
    cancel = threading.Event()
    session.bind_cancel_event(cancel)
    errors: list[BaseException] = []

    def run() -> None:
        try:
            home(session)
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(2.0)
    try:
        assert not worker.is_alive(), "home() blocked on a silent controller after reset"
        assert len(errors) == 1
        assert isinstance(errors[0], MotionError)
        assert "reset" in str(errors[0])
        assert session.position_homed is False
        assert fake.written.count("$I") == 1
        session.flush()
        events = list(read_events(journal))
        assert any(
            event.type == "line_error" and event.payload.get("code") == "ALARM:8"
            for event in events
        )
        gap = [event for event in events if event.type == "gap"]
        assert [event.payload.get("reason") for event in gap] == ["reset_banner"]
        fail = [event for event in events if event.type == "home_fail"]
        assert len(fail) == 1
        assert "reset" in str(fail[0].payload.get("reason"))
        assert "home_end" not in [event.type for event in events]
    finally:
        cancel.set()
        worker.join(1.0)
        session.release()


class _HomeAlarmFake(FakeGrbl):
    def _homing(self, line: str) -> None:
        self._state = "Alarm"
        self._send("ALARM:1")


def test_home_failure_records_the_alarm_without_a_retry(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path, _HomeAlarmFake())
    with pytest.raises(MotionError, match="ALARM:1"):
        home(session)
    projection = session.projection
    session.release()
    assert projection.state == "Alarm"
    assert fake.written.count("$H") == 1
    assert not any("HZ" in line for line in fake.written)
    events = list(read_events(journal))
    fails = [event for event in events if event.type == "home_fail"]
    assert len(fails) == 1
    assert fails[0].payload.get("code") == "ALARM:1"
    assert "home_end" not in [event.type for event in events]


class _RecordingHomeSession(Session):
    def __init__(self, *args: object, **kwargs: object) -> None:
        self.homing_timeouts: list[float | None] = []
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]

    def command(self, text: str, **kwargs: object) -> tuple[str, ...]:
        if text == "$H":
            timeout = kwargs.get("timeout")
            self.homing_timeouts.append(timeout if isinstance(timeout, float) else None)
        return super().command(text, **kwargs)  # type: ignore[arg-type]


def test_home_sends_no_autonomous_timeout(tmp_path: Path) -> None:
    fake = FakeGrbl()
    session = _RecordingHomeSession(
        tmp_path / "home.jsonl",
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
    )
    session.open("fake")
    home(session)
    session.release()
    assert session.homing_timeouts == [None]


def test_other_actions_never_home(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    jog(session, "X", 1, 1.0, None, LIMITS)
    set_work_xy_zero(session)
    goto_work_xy(session, LIMITS)
    cancel_jog(session)
    session.release()
    assert "$H" not in fake.written
    assert not any("HZ" in line for line in fake.written)


@pytest.mark.parametrize("number", [1, 2])
def test_raise_z_stops_on_a_limit_alarm(tmp_path: Path, number: int) -> None:
    session, journal, fake = _session(tmp_path)
    fake.alarm_next(number)
    raise_z(session, LIMITS)
    assert session.machine.state == "Alarm"
    events = list(read_events(journal))
    assert not any(
        event.type == "line_sent" and event.payload.get("line") == "$X" for event in events
    )
    session.command("$X", actor="operator")
    session.poll_status(actor="operator")
    fake.set_pins("Z")
    with pytest.raises(MotionError, match="direction"):
        jog(session, "Z", 1, 1.0, None, LIMITS)
    jog(session, "Z", -1, 1.0, None, LIMITS)
    fake.set_pins("")
    jog(session, "Z", 1, 1.0, None, LIMITS)
    session.release()
    events = list(read_events(journal))
    hits = [event for event in events if event.type == "limit_hit"]
    assert len(hits) == 1
    assert hits[0].payload.get("axis") == "Z"
    assert hits[0].payload.get("direction") == 1
    assert hits[0].payload.get("code") == f"ALARM:{number}"
    assert hits[0].payload.get("position") == [0.0, 0.0, 0.0]
    unlocks = [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]
    assert len(unlocks) == 1
    assert unlocks[0].actor == "operator"
    lines = [event.payload.get("line") for event in events if event.type == "line_sent"]
    assert "$H" not in lines
    assert not any(step in fake.written for step in ("G92 Z0", "G10 L20 P1 Z0"))


def test_raise_z_stops_on_a_firmware_limit_event(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    fake.limit_event_next("Z", 1, "cancelled")
    raise_z(session, LIMITS)
    session.release()
    jogs = [line for line in fake.written if line.startswith("$J=G91 Z")]
    assert len(jogs) == 1
    events = list(read_events(journal))
    hits = [event for event in events if event.type == "limit_hit"]
    assert len(hits) == 1
    assert hits[0].payload.get("axis") == "Z"
    assert hits[0].payload.get("direction") == 1
    unlocks = [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]
    assert len(unlocks) == 1


def test_raise_z_upward_feed_is_not_capped_by_max_feed_z(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    fake.limit_event_next("Z", 1, "cancelled")
    fast_up = LIMITS.max_feed_z + 100
    raise_z(session, LIMITS, feed=fast_up)
    session.release()
    jogs = [line for line in fake.written if line.startswith("$J=G91 Z")]
    assert jogs == [f"$J=G91 Z+1.000 F{fast_up:g}"]


def test_raise_z_stops_when_pn_already_reports_z(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    fake.set_pins("Z")
    raise_z(session, LIMITS)
    session.release()
    assert not any(line.startswith("$J=G91 Z") for line in fake.written)
    events = list(read_events(journal))
    hits = [event for event in events if event.type == "limit_hit"]
    assert len(hits) == 1
    assert hits[0].payload.get("code") is None
    assert hits[0].payload.get("direction") == 1


def test_raise_z_stops_at_the_travel_bound(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_travel(100, 80, 2)
    session, _journal, _fake = _session(tmp_path, fake)
    with pytest.raises(MotionError, match="bound"):
        raise_z(session, LIMITS)
    session.release()
    jogs = [line for line in fake.written if line.startswith("$J=G91 Z")]
    assert len(jogs) == 3


def test_jog_cancel_callback_stops_the_jog_and_records_the_event(tmp_path: Path) -> None:
    session, journal, _fake = _session(tmp_path)
    result = jog(session, "Z", 1, 1.0, None, LIMITS, cancel=lambda: True)
    session.release()
    assert result == "cancelled"
    events = list(read_events(journal))
    assert any(event.type == "jog_cancel" for event in events)
    end = next(event for event in events if event.type == "jog_end")
    assert end.payload.get("outcome") == "cancelled"


class _NoG54Fake(FakeGrbl):
    def _parameters(self) -> None:
        for name in ("G55", "G56", "G57", "G58", "G59"):
            self._send(f"[{name}:0.000,0.000,0.000]")
        self._send("[G92:0.000,0.000,0.000]")
        self._send("ok")


class _NoG92Fake(FakeGrbl):
    def _parameters(self) -> None:
        for name in ("G54", "G55", "G56", "G57", "G58", "G59"):
            self._send(f"[{name}:0.000,0.000,0.000]")
        self._send("ok")


class _NaNFrameFake(FakeGrbl):
    def _parameters(self) -> None:
        self._send("[G54:nan,0.000,0.000]")
        self._send("[G92:0.000,0.000,0.000]")
        self._send("ok")


class _NaNPositionFake(FakeGrbl):
    def _status(self) -> None:
        self._send(f"<{self._state}|MPos:nan,0.000,0.000|FS:0,0>")


class _NoPositionFake(FakeGrbl):
    def _status(self) -> None:
        self._send(f"<{self._state}|FS:0,0>")


def _motion_written(fake: FakeGrbl, start: int) -> list[str]:
    return [line for line in fake.written[start:] if line not in {"?", "$#", "$$", "$G", "$I"}]


def test_goto_work_ignores_g92_z_reference(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path, _NoG92Fake())
    start = len(fake.written)
    goto_work_xy(session, LIMITS)
    lines = [line for line in fake.written[start:] if line != "?"]
    session.release()
    assert lines == ["G21 G90 G94", "G1 X0 Y0 F200"]


def test_goto_work_requires_fresh_baseline_after_gap_event(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    session.record("gap", subsystem="session", payload={"reason": "lost"})
    start = len(fake.written)

    with pytest.raises(MotionError):
        goto_work_xy(session, LIMITS)

    assert _motion_written(fake, start) == []
    session.release()


@pytest.mark.parametrize("fake_cls", [_NoG54Fake, _NaNFrameFake, _NoPositionFake])
def test_goto_work_refuses_missing_or_nonfinite_frame_or_position(
    tmp_path: Path, fake_cls: type[FakeGrbl]
) -> None:
    session, _journal, _fake = _session(tmp_path, fake_cls())

    with pytest.raises(MotionError):
        goto_work_xy(session, LIMITS)
    session.release()


def test_work_zero_refuses_missing_position(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path, _NoPositionFake())
    start = len(fake.written)

    with pytest.raises(MotionError, match=r"position|baseline|Idle"):
        set_work_xy_zero(session)

    assert not any(line.startswith("G10") for line in fake.written[start:])
    session.release()


def test_nonfinite_position_fails_closed_before_motion(tmp_path: Path) -> None:
    fake = _NaNPositionFake()
    session = Session(
        tmp_path / "motion_nan.jsonl",
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    with pytest.raises(SessionError, match="malformed protocol"):
        session.open("fake")
    assert not any(line.startswith("G10") for line in fake.written)


def test_work_zero_rejects_gap_and_emits_only_status(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    session.record("gap", subsystem="session", payload={"reason": "lost"})
    start = len(fake.written)
    before = list(fake.written)

    with pytest.raises(MotionError):
        set_work_xy_zero(session)

    added = fake.written[start:]
    assert not any(line.startswith("G10") for line in added)
    assert all(line == "?" for line in added)
    assert "?" in added or len(fake.written) >= len(before)
    session.release()


def test_goto_work_leaves_a_high_z_untouched(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    session.command("G0 Z10.000", actor="manual")
    session.poll_status(actor="manual")
    start = len(fake.written)

    goto_work_xy(session, LIMITS)

    added = fake.written[start:]
    assert "G1 X0 Y0 F200" in added
    assert not any("Z" in line for line in added if line not in {"?"})
    assert fake.position[2] == pytest.approx(10.0)
    session.release()


def test_goto_work_alarm_stops_before_next_line(tmp_path: Path) -> None:
    session, journal, fake = _session(tmp_path)
    fake.alarm_next(1)
    start = len(fake.written)

    with pytest.raises(MotionError, match="ALARM:1"):
        goto_work_xy(session, LIMITS)

    added = fake.written[start:]
    assert "G21 G90 G94" in added
    assert "G1 X0 Y0 F200" not in added
    session.release()
    ends = [event for event in read_events(journal) if event.type == "goto_work_end"]
    assert len(ends) == 1
    assert ends[0].payload.get("outcome") == "error"
    assert "ALARM:1" in str(ends[0].payload.get("reason"))


@pytest.mark.parametrize(
    "feed",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
        0,
        -1,
        LIMITS.max_feed_xy + 1,
    ],
)
def test_invalid_feeds_raise_without_any_jog_wire_write(tmp_path: Path, feed: float) -> None:
    session, _journal, fake = _session(tmp_path)
    start = len(fake.written)
    with pytest.raises(MotionError, match="feed"):
        jog(session, "X", 1, 1.0, feed, LIMITS)
    assert not any(line.startswith("$J") for line in fake.written[start:])
    assert fake.written[start:] == []
    session.release()


@pytest.mark.parametrize("feed", [LIMITS.max_feed_xy, LIMITS.max_feed_xy / 2])
def test_at_cap_and_lower_feeds_still_send_the_jog(tmp_path: Path, feed: float) -> None:
    session, _journal, fake = _session(tmp_path)
    start = len(fake.written)
    jog(session, "X", 1, 1.0, feed, LIMITS)
    added = fake.written[start:]
    assert any(line.startswith("$J=G91 X+1.000") for line in added)
    assert any(f"F{feed:g}" in line for line in added if line.startswith("$J"))
    session.release()


def test_jog_to_limit_rejects_nonfinite_feed_before_any_write(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    start = len(fake.written)
    with pytest.raises(MotionError, match="feed"):
        jog_to_limit(session, "X", 1, math.nan, LIMITS)
    assert fake.written[start:] == []
    session.release()


def test_homed_in_session_starts_false_and_turns_true_only_after_successful_home(
    tmp_path: Path,
) -> None:
    session, _journal, _fake = _session(tmp_path)
    assert session.homed_in_session is False
    home(session)
    assert session.homed_in_session is True
    assert session.position_homed is True
    session.release()


def test_homed_in_session_survives_a_reset_but_not_a_new_connection(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    home(session)
    assert session.homed_in_session is True
    fake.write(b"\x18")
    with pytest.raises(SessionError):
        session.poll_status(actor="gui")
    assert session.homed_in_session is True
    assert session.position_homed is True
    session.release()

    next_session, _journal2, _next_fake = _session(tmp_path / "next")
    assert next_session.homed_in_session is False
    next_session.release()


def test_probe_active_blocks_only_z_down_before_wire(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    fake.set_pins("P")
    before = len(fake.written)
    with pytest.raises(MotionError, match="probe is active"):
        jog(session, "Z", -1, 1.0, None, LIMITS)
    with pytest.raises(MotionError, match="probe is active"):
        jog_to_limit(session, "Z", -1, None, LIMITS)
    assert not any(line.startswith("$J") for line in fake.written[before:])

    assert jog(session, "X", 1, 1.0, None, LIMITS) == "completed"
    assert jog(session, "Y", -1, 1.0, None, LIMITS) == "completed"
    assert jog(session, "Z", 1, 1.0, None, LIMITS) == "completed"
    assert fake.state == "Idle"
    session.release()


class _GuardOnPollGrbl(FakeGrbl):
    """Emit PROBE_EVENT during the wait_idle poll, as in the live journal."""

    def __init__(self) -> None:
        super().__init__()
        self._guard_on_poll = False

    def write(self, data: bytes) -> None:
        line = data.decode("utf-8", errors="replace").strip()
        if line.startswith("$J=G91 Z-"):
            self._guard_on_poll = True
        if line == "?" and self._guard_on_poll:
            self._guard_on_poll = False
            self.set_pins("P")
            self._state = "Idle"
            self._substate = None
            self._send("[MSG:PROBE_EVENT axis=Z dir=-1 state=stopped]")
            self._send("<Idle|MPos:0.000,0.000,-28.776|Pn:P>")
            return
        super().write(data)


def _assert_z_up_after_guard(tmp_path: Path, fake: FakeGrbl) -> None:
    session, journal, _fake = _session(tmp_path, fake)
    with pytest.raises((MotionError, ProbeGuardError), match="probe guard"):
        jog(session, "Z", -1, 7.0, 500.0, LIMITS)
    result = jog(session, "Z", 1, 7.0, 500.0, LIMITS)
    session.release()
    assert result == "completed"
    assert "$J=G91 Z+7.000 F500" in fake.written
    events = list(read_events(journal))
    assert any(event.type == "probe_guard" for event in events)
    ends = [event for event in events if event.type == "jog_end"]
    assert [end.payload.get("outcome") for end in ends] == ["error", "completed"]


def test_z_up_jog_is_sent_after_a_probe_guard_stops_z_down_jog(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.emit_probe_guard_next("stopped", on="$J=G91 Z-")
    _assert_z_up_after_guard(tmp_path, fake)


def test_z_up_jog_is_sent_after_a_probe_guard_during_wait_idle(tmp_path: Path) -> None:
    _assert_z_up_after_guard(tmp_path, _GuardOnPollGrbl())
