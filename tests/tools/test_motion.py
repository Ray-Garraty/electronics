from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.limits_config import LimitsConfig, load_limits_config
from tools.cnc_sender.motion import (
    JOG_STEPS,
    MotionError,
    cancel_jog,
    jog,
    wait_idle,
)
from tools.cnc_sender.session import Session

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


def test_jog_steps_are_the_four_discrete_values() -> None:
    assert JOG_STEPS == (0.01, 0.1, 1.0, 10.0)


def test_jog_sends_the_exact_relative_line_for_every_step(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    for step in JOG_STEPS:
        before = len(fake.written)
        jog(session, "X", 1, step, None, LIMITS)
        expected = f"$J=G91 X+{step:.3f} F200"
        assert expected in fake.written[before:]
    session.release()


def test_jog_rejects_a_step_outside_the_set(tmp_path: Path) -> None:
    session, _journal, _fake = _session(tmp_path)
    with pytest.raises(MotionError, match="step"):
        jog(session, "X", 1, 0.5, None, LIMITS)
    session.release()


def test_jog_rejects_an_unknown_axis_or_direction(tmp_path: Path) -> None:
    session, _journal, _fake = _session(tmp_path)
    with pytest.raises(MotionError, match="axis"):
        jog(session, "A", 1, 1.0, None, LIMITS)
    with pytest.raises(MotionError, match="direction"):
        jog(session, "X", 0, 1.0, None, LIMITS)
    session.release()


def test_feed_is_capped_by_the_profile_per_axis(tmp_path: Path) -> None:
    session, _journal, _fake = _session(tmp_path)
    with pytest.raises(MotionError, match="feed"):
        jog(session, "X", 1, 1.0, LIMITS.max_feed_xy + 1, LIMITS)
    with pytest.raises(MotionError, match="feed"):
        jog(session, "Z", 1, 1.0, LIMITS.max_feed_z + 1, LIMITS)
    with pytest.raises(MotionError, match="feed"):
        jog(session, "X", 1, 1.0, 0, LIMITS)
    jog(session, "Z", 1, 1.0, LIMITS.max_feed_z, LIMITS)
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
    unlocks = [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "$X"
    ]
    assert len(unlocks) == 1
    assert not any(
        event.type == "line_sent" and event.payload.get("line") == "$H" for event in events
    )
    fake.set_pins("X")
    with pytest.raises(MotionError, match="direction"):
        jog(session, "X", 1, 1.0, None, LIMITS)
    jog(session, "X", -1, 1.0, None, LIMITS)
    session.release()


def test_pin_clear_releases_the_blocked_direction(tmp_path: Path) -> None:
    session, _journal, fake = _session(tmp_path)
    fake.alarm_next(2)
    jog(session, "X", 1, 1.0, None, LIMITS)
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


def test_wait_idle_times_out_on_a_stuck_machine(tmp_path: Path) -> None:
    session, _journal, _fake = _session(tmp_path, _StuckFake())
    with pytest.raises(MotionError, match="Jog"):
        wait_idle(session, timeout=0.1)
    session.release()


def test_limits_are_a_valid_limits_config() -> None:
    assert isinstance(LIMITS, LimitsConfig)
