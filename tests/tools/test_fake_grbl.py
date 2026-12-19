from __future__ import annotations

import pytest

from tools.cnc_sender.fake_grbl import FakeGrbl


def _drive(fake: FakeGrbl, line: str) -> str:
    fake.write((line + "\n").encode("utf-8"))
    return fake.read().decode("utf-8")


def test_jog_moves_and_completes() -> None:
    fake = FakeGrbl()
    assert "ok" in _drive(fake, "$J=G91 X1.000 F100")
    assert fake.state == "Jog"
    first = _drive(fake, "?")
    assert "<Jog|MPos:1.000,0.000,0.000" in first
    assert fake.state == "Jog"
    second = _drive(fake, "?")
    assert "<Idle|MPos:1.000,0.000,0.000" in second
    assert fake.state == "Idle"


def test_jog_cancel_returns_to_idle_without_the_target() -> None:
    fake = FakeGrbl()
    _drive(fake, "$J=G91 X5.000 F100")
    assert fake.state == "Jog"
    fake.write(b"\x85")
    assert fake.state == "Idle"
    assert fake.position == (0.0, 0.0, 0.0)
    assert "<Idle|MPos:0.000,0.000,0.000" in _drive(fake, "?")


def test_jog_rejects_a_command_without_an_axis_word() -> None:
    fake = FakeGrbl()
    assert "error:16" in _drive(fake, "$J=G91 F100")
    assert fake.state == "Idle"


def test_full_homing_resets_all_axes() -> None:
    fake = FakeGrbl()
    _drive(fake, "G0 X10 Y5 Z2")
    assert "ok" in _drive(fake, "$H")
    assert fake.state == "Idle"
    assert fake.position == (0.0, 0.0, 0.0)


def test_single_axis_homing_requires_the_option() -> None:
    fake = FakeGrbl()
    assert "error:3" in _drive(fake, "$HZ")
    assert fake.position == (0.0, 0.0, 0.0)
    fake.set_single_axis_homing(True)
    _drive(fake, "G0 X10 Y5 Z2")
    assert "ok" in _drive(fake, "$HZ")
    assert fake.position == (10.0, 5.0, 0.0)


def test_homing_rejects_a_disabled_setting() -> None:
    fake = FakeGrbl()
    fake.set_setting(22, 0)
    assert "error:5" in _drive(fake, "$H")


def test_g10_l20_sets_and_persists_the_work_offset() -> None:
    fake = FakeGrbl()
    _drive(fake, "G0 X1 Y1")
    assert "ok" in _drive(fake, "G10 L20 P2 X0 Y0")
    assert "[G55:1.000,1.000,0.000]" in _drive(fake, "$#")
    fake.write(b"\x18")
    fake.read()
    assert "[G55:1.000,1.000,0.000]" in _drive(fake, "$#")


def test_g10_rejects_a_malformed_form() -> None:
    fake = FakeGrbl()
    assert "error:20" in _drive(fake, "G10 L2 P1 X1")
    assert "error:20" in _drive(fake, "G10 L20 P9 X1")


def test_g92_is_temporary_and_cleared_by_reset() -> None:
    fake = FakeGrbl()
    _drive(fake, "G0 Z5")
    assert "ok" in _drive(fake, "G92 Z0")
    assert "[G92:0.000,0.000,5.000]" in _drive(fake, "$#")
    fake.write(b"\x18")
    fake.read()
    assert "[G92:0.000,0.000,0.000]" in _drive(fake, "$#")


@pytest.mark.parametrize("number", [1, 2])
def test_alarm_during_jog_is_reported_and_unlocked(number: int) -> None:
    fake = FakeGrbl()
    fake.alarm_next(number)
    assert f"ALARM:{number}" in _drive(fake, "$J=G91 X1 F100")
    assert fake.state == "Alarm"
    assert "ok" in _drive(fake, "$X")
    assert fake.state == "Idle"


def test_pins_and_travel_are_reported() -> None:
    fake = FakeGrbl()
    fake.set_pins("Z")
    assert "|Pn:Z" in _drive(fake, "?")
    fake.set_travel(100, 80, 50)
    settings = _drive(fake, "$$")
    assert "$130=100" in settings
    assert "$131=80" in settings
    assert "$132=50" in settings


def test_probe_lock_requires_idle_and_rejects_malformed_commands() -> None:
    fake = FakeGrbl()
    assert "error:9" not in _drive(fake, "$P=1")
    assert fake.probe_lock is True
    fake.set_state("Run")
    assert "error:9" in _drive(fake, "$P=0")
    assert fake.probe_lock is True
    fake.set_state("Idle")
    assert "ok" in _drive(fake, "$P=0")
    assert fake.probe_lock is False
    assert "error:3" in _drive(fake, "$P=2")
    assert "error:3" in _drive(fake, "$P")


def test_locked_xy_is_refused_with_error9_and_zero_xy_steps() -> None:
    fake = FakeGrbl()
    assert "ok" in _drive(fake, "$P=1")
    reply = fake.inject_xy_bug("G0 X1 Y1")
    assert "error:9" in reply
    assert fake.position == (0.0, 0.0, 0.0)
    assert fake.xy_steps == []
    assert fake.refused_xy_lines == ["G0 X1 Y1"]
    assert "error:9" in _drive(fake, "$J=G91 X1 F100")
    assert "error:9" in _drive(fake, "$H")
    assert "ok" in _drive(fake, "G1 Z2 F20")
    assert fake.position[2] == 2.0
    assert fake.xy_steps == []


def test_active_probe_pin_blocks_xy_without_lock() -> None:
    fake = FakeGrbl()
    fake.set_pins("P")
    assert "error:9" in _drive(fake, "G0 X1 Y1")
    assert fake.position == (0.0, 0.0, 0.0)
    assert fake.xy_steps == []
    assert fake.refused_xy_lines == ["G0 X1 Y1"]


def test_reset_clears_probe_lock_and_allows_xy() -> None:
    fake = FakeGrbl()
    assert "ok" in _drive(fake, "$P=1")
    fake.write(b"\x18")
    fake.read()
    assert fake.probe_lock is False
    assert "ok" in _drive(fake, "G0 X1 Y1")
    assert fake.position[:2] == (1.0, 1.0)
    assert fake.xy_steps == [("X", 1.0), ("Y", 1.0)]


def test_delayed_completion_stays_run_after_ok_until_polls_finish() -> None:
    fake = FakeGrbl()
    fake.set_delayed_completion(2)
    reply = _drive(fake, "G1 Z2 F20")
    assert "ok" in reply
    assert fake.state == "Run"
    first = _drive(fake, "?")
    assert "<Run|" in first
    assert fake.state == "Run"
    second = _drive(fake, "?")
    assert "<Idle|" in second
    assert fake.state == "Idle"


def test_probe_contact_activates_pin_and_safe_retract_clears_it() -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 1.0)
    assert "ok" in _drive(fake, "$P=1")
    _drive(fake, "G38.2 Z-1 F20")
    assert "|Pn:P" in _drive(fake, "?")
    _drive(fake, "G1 Z5 F20")
    assert "|Pn:" not in _drive(fake, "?")
