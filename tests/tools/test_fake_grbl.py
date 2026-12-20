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
    assert "error:20" in _drive(fake, "G10 L3 P1 X1")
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


def test_active_probe_pin_allows_xy_and_homing_without_lock() -> None:
    fake = FakeGrbl()
    fake.set_pins("P")
    assert "ok" in _drive(fake, "G0 X1 Y1")
    assert fake.position[:2] == (1.0, 1.0)
    assert fake.xy_steps == [("X", 1.0), ("Y", 1.0)]
    assert "ok" in _drive(fake, "$H")
    assert fake.position == (0.0, 0.0, 0.0)


def test_active_probe_pin_still_blocks_z_down() -> None:
    fake = FakeGrbl()
    fake.set_pins("P")
    reply = _drive(fake, "G1 Z-1 F20")
    assert "[MSG:PROBE_EVENT axis=Z dir=-1 state=blocked]" in reply
    assert fake.position == (0.0, 0.0, 0.0)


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


def _lines(fake: FakeGrbl, line: str) -> list[str]:
    return [item for item in _drive(fake, line).splitlines() if item]


def test_pinned_identity_and_default_settings_match_the_capture() -> None:
    fake = FakeGrbl()
    info = _lines(fake, "$I")
    assert info == ["[VER:1.1f.20170801:]", "[OPT:V,15,128]", "ok"]
    settings = _drive(fake, "$$")
    for expected in (
        "$6=0",
        "$10=1",
        "$20=0",
        "$22=1",
        "$11=0.010",
        "$130=200",
        "$131=200",
        "$132=200",
    ):
        assert expected in settings
    fake.write(b"\x18")
    assert "Grbl 1.1f ['$' for help]" in fake.read().decode("utf-8")


def test_check_mode_requires_idle_and_toggling_off_resets_with_a_banner() -> None:
    fake = FakeGrbl()
    assert _drive(fake, "$C").splitlines() == ["[MSG:Enabled]", "ok"]
    assert fake.state == "Check"
    reply = _drive(fake, "$C")
    assert reply.splitlines() == ["[MSG:Disabled]", "ok", "Grbl 1.1f ['$' for help]"]
    assert fake.state == "Idle"
    fake.set_state("Alarm")
    assert "error:8" in _drive(fake, "$C")
    fake.set_state("Run")
    assert "error:8" in _drive(fake, "$C")


def test_check_mode_never_updates_position_or_motion_state() -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 1.0)
    assert "ok" in _drive(fake, "$C")
    assert "ok" in _drive(fake, "G0 X5 Y6 Z7")
    assert "ok" in _drive(fake, "G1 X2 F100")
    assert "ok" in _drive(fake, "G38.2 Z-1 F20")
    assert "ok" in _drive(fake, "M0")
    assert fake.position == (0.0, 0.0, 0.0)
    assert fake.xy_steps == []
    assert fake.state == "Check"
    assert "error:8" in _drive(fake, "$J=G91 X1 F100")
    assert "error:8" in _drive(fake, "$H")
    assert "error:8" in _drive(fake, "$#")
    assert "error:8" in _drive(fake, "$I")
    assert "ok" in _drive(fake, "$G")
    assert fake.position == (0.0, 0.0, 0.0)


def test_reset_from_run_emits_banner_message_alarm_order_and_clears_g92() -> None:
    fake = FakeGrbl()
    assert "ok" in _drive(fake, "G0 Z5")
    assert "ok" in _drive(fake, "G92 Z0")
    assert "[G92:0.000,0.000,5.000]" in _drive(fake, "$#")
    assert "ok" in _drive(fake, "G43.1 Z2")
    fake.set_state("Run")
    fake.write(b"\x18")
    lines = fake.read().decode("utf-8").splitlines()
    assert lines == [
        "Grbl 1.1f ['$' for help]",
        "[MSG:Reset while running]",
        "ALARM:3",
    ]
    assert fake.state == "Alarm"
    assert "ok" in _drive(fake, "$X")
    assert "ok" in _drive(fake, "G0 Z0")
    params = _drive(fake, "$#")
    assert "[G92:0.000,0.000,0.000]" in params
    assert "[TLO:0.000]" in params


def test_idle_reset_has_only_the_banner_and_clears_g92_and_tlo() -> None:
    fake = FakeGrbl()
    _drive(fake, "G0 Z5")
    _drive(fake, "G92 Z0")
    _drive(fake, "G43.1 Z1")
    fake.write(b"\x18")
    lines = _drive(fake, "$I").splitlines()
    assert lines[0] == "Grbl 1.1f ['$' for help]"
    assert not any(line.startswith("ALARM:") for line in lines)
    assert lines[1:] == ["[VER:1.1f.20170801:]", "[OPT:V,15,128]", "ok"]
    params = _drive(fake, "$#")
    assert "[G92:0.000,0.000,0.000]" in params
    assert "[TLO:0.000]" in params


def test_g10_l2_l20_g54_selection_g92_and_tlo_coordinate_math() -> None:
    fake = FakeGrbl()
    fake.set_wco((0.0, 0.0, 0.0))
    assert "ok" in _drive(fake, "G0 X10 Y20 Z30")
    assert "ok" in _drive(fake, "G10 L20 P1 X0 Y0")
    params = _drive(fake, "$#")
    assert "[G54:10.000,20.000,0.000]" in params
    assert "ok" in _drive(fake, "G0 X0 Y0 Z0")
    assert fake.position == (10.0, 20.0, 0.0)
    assert "ok" in _drive(fake, "G10 L2 P2 X1 Y2 Z3")
    assert "ok" in _drive(fake, "G55")
    assert "ok" in _drive(fake, "G0 X0 Y0 Z0")
    assert fake.position == (1.0, 2.0, 3.0)
    assert "[G55:1.000,2.000,3.000]" in _drive(fake, "$#")
    assert "ok" in _drive(fake, "G0 X2")
    assert fake.position == (3.0, 2.0, 3.0)
    assert "ok" in _drive(fake, "G92 X0")
    assert "[G92:2.000,0.000,0.000]" in _drive(fake, "$#")
    assert "|WCO:3.000,2.000,3.000" in _drive(fake, "?")
    assert "ok" in _drive(fake, "G0 X1")
    assert fake.position == (4.0, 2.0, 3.0)
    assert "ok" in _drive(fake, "G43.1 Z4")
    assert "[TLO:4.000]" in _drive(fake, "$#")
    assert "ok" in _drive(fake, "G0 Z0")
    assert fake.position == (4.0, 2.0, 7.0)
    assert "ok" in _drive(fake, "G49")
    assert "[TLO:0.000]" in _drive(fake, "$#")
    assert "ok" in _drive(fake, "G92.1")
    assert "[G92:0.000,0.000,0.000]" in _drive(fake, "$#")


def test_hard_limit_latches_pn_and_blocks_gcode_until_dollar_x() -> None:
    fake = FakeGrbl()
    fake.limit_event_next("X", 1, "cancelled")
    reply = _drive(fake, "G1 X5 F100")
    assert "[MSG:LIMIT_EVENT axis=X dir=+1 state=cancelled]" in reply
    assert "ok" in reply
    assert fake.position == (0.0, 0.0, 0.0)
    assert fake.limit_lock is True
    assert "|Pn:X" in _drive(fake, "?")
    assert "|Pn:X" in _drive(fake, "?")
    assert "error:9" in _drive(fake, "G0 X-1")
    assert "ok" in _drive(fake, "$J=G91 X-1 F100")
    _drive(fake, "?")
    _drive(fake, "?")
    assert fake.position == (-1.0, 0.0, 0.0)
    assert "ok" in _drive(fake, "$X")
    assert fake.limit_lock is False
    assert "|Pn:X" in _drive(fake, "?")
    assert "ok" in _drive(fake, "G0 X0")
    assert fake.position == (-1.0, 0.0, 0.0)
    fake.release_limit_pin("X")
    assert "ok" in _drive(fake, "G0 X0")
    assert fake.position == (0.0, 0.0, 0.0)


def test_soft_limit_event_and_idle_engaged_pin_events() -> None:
    fake = FakeGrbl()
    fake.set_setting(20, 1)
    fake.set_travel(200, 200, 200)
    reply = _drive(fake, "G1 X-201 F100")
    assert "[MSG:LIMIT_EVENT axis=X dir=-1 state=soft_cancelled]" in reply
    assert "ok" in reply
    assert fake.position == (0.0, 0.0, 0.0)
    assert "|Pn:" not in _drive(fake, "?")
    assert fake.limit_lock is True
    assert "error:9" in _drive(fake, "G0 X-1")
    assert "ok" in _drive(fake, "$X")
    reply = _drive(fake, "$J=G91 X-201 F100")
    assert "[MSG:LIMIT_EVENT axis=X dir=-1 state=soft_cancelled]" in reply
    assert "error:15" in reply
    assert fake.position == (0.0, 0.0, 0.0)

    idle = FakeGrbl()
    idle.engage_limit_pin("Y")
    assert idle.read().decode("utf-8").splitlines() == ["[MSG:LIMIT_EVENT axis=Y dir=0 state=idle]"]
    assert idle.limit_lock is True
    assert "|Pn:Y" in _drive(idle, "?")
    assert "error:9" in _drive(idle, "G0 X1")
    assert "ok" in _drive(idle, "$X")
    assert idle.limit_lock is False
    assert "ok" in _drive(idle, "G0 X1")
    assert idle.position == (1.0, 0.0, 0.0)
    assert "|Pn:Y" in _drive(idle, "?")


def test_probe_guard_blocks_z_down_and_g38_is_exempt() -> None:
    fake = FakeGrbl()
    fake.set_probe_surface(lambda x, y: 1.0)
    contact = _drive(fake, "G38.2 Z-1 F20")
    assert "[PRB:0.000,0.000,1.000:1]" in contact
    assert "ok" in contact
    assert "PROBE_EVENT" not in contact
    assert "|Pn:P" in _drive(fake, "?")
    blocked = _drive(fake, "G1 Z0 F20")
    assert "[MSG:PROBE_EVENT axis=Z dir=-1 state=blocked]" in blocked
    assert "ok" in blocked
    assert fake.position[2] == 1.0
    assert fake.state == "Idle"
    assert fake.limit_lock is False
    assert "|Pn:P" in _drive(fake, "?")
    assert "ok" in _drive(fake, "G0 Z5")
    assert fake.position[2] == 5.0
    assert "|Pn:" not in _drive(fake, "?")


def test_injected_probe_stopped_event_and_homing_allowed_with_active_pin() -> None:
    fake = FakeGrbl()
    fake.emit_probe_guard_next("stopped", on="G1")
    reply = _drive(fake, "G1 Z-1 F20")
    assert "[MSG:PROBE_EVENT axis=Z dir=-1 state=stopped]" in reply
    assert "ok" in reply
    assert fake.state == "Idle"
    assert fake.position == (0.0, 0.0, 0.0)

    homing = FakeGrbl()
    homing.set_probe_surface(lambda x, y: 0.0)
    homing.set_probe_initial_trigger(True)
    assert "ALARM:4" in _drive(homing, "G38.2 Z-1 F20")
    assert "error:9" in _drive(homing, "G38.2 Z-1 F20")
    assert "ok" in _drive(homing, "$X")
    homing.set_probe_initial_trigger(False)
    homing.set_probe_surface(lambda x, y: 1.0)
    _drive(homing, "G38.2 Z-1 F20")
    _drive(homing, "G0 Z5")
    homing.set_pins("P")
    reply = _drive(homing, "$H")
    assert "PROBE_EVENT" not in reply
    assert "ok" in reply
    assert homing.state == "Idle"


def test_feed_hold_resume_and_home_door_sleep_states() -> None:
    fake = FakeGrbl()
    fake.set_state("Run")
    fake.write(b"!")
    assert fake.state == "Hold"
    assert "<Hold" in _drive(fake, "?")
    fake.write(b"~")
    assert fake.state == "Run"
    fake.set_state("Home")
    assert "<Home|" in _drive(fake, "?")
    assert "error:8" in _drive(fake, "$J=G91 X1 F100")
    fake.write(b"\x18")
    lines = fake.read().decode("utf-8").splitlines()
    assert lines == [
        "Grbl 1.1f ['$' for help]",
        "[MSG:Reset while running]",
        "ALARM:6",
    ]
    assert fake.state == "Alarm"

    door = FakeGrbl()
    _drive(door, "G0 X1")
    door.set_door_ajar(True)
    assert door.read().decode("utf-8").splitlines() == ["[MSG:Check Door]"]
    assert door.state == "Door"
    assert "<Door:1|" in _drive(door, "?")
    assert "error:8" in _drive(door, "$J=G91 X1 F100")
    door.write(b"~")
    assert door.state == "Door"
    door.set_door_ajar(False)
    assert "<Door:0|" in _drive(door, "?")
    door.write(b"~")
    assert door.state == "Idle"

    sleep = FakeGrbl()
    reply = _drive(sleep, "$SLP")
    assert reply.splitlines() == ["[MSG:Sleeping]", "ok"]
    assert sleep.state == "Sleep"
    assert "<Sleep|" in _drive(sleep, "?")
    sleep.write(b"\x18")
    lines = sleep.read().decode("utf-8").splitlines()
    assert lines == [
        "Grbl 1.1f ['$' for help]",
        "[MSG:'$H'|'$X' to unlock]",
    ]
    assert sleep.state == "Alarm"


def test_jog_and_check_state_rejection_matches_real_grbl() -> None:
    fake = FakeGrbl()
    fake.set_state("Alarm")
    assert "error:8" in _drive(fake, "$J=G91 X1 F100")
    assert "error:8" in _drive(fake, "$C")
    assert "error:9" in _drive(fake, "G0 X1")
    assert "ok" in _drive(fake, "$X")
    assert "ok" in _drive(fake, "$J=G91 X1 F100")
    assert "ok" in _drive(fake, "$J=G91 X1 F100")
    assert "error:8" in _drive(fake, "$C")
    fake.set_state("Check")
    assert "error:8" in _drive(fake, "$J=G91 X1 F100")
    fake.set_state("Idle")
    assert "ok" in _drive(fake, "$J=G91 X1 F100")


def test_serial_framing_crlf_cr_only_partial_overlong_and_invalid_utf8() -> None:
    fake = FakeGrbl()
    fake.write(b"G0 X1")
    assert fake.read() == b""
    fake.write(b" Y2\r")
    assert "ok" in fake.read().decode("utf-8")
    assert fake.position == (1.0, 2.0, 0.0)
    fake.write(b"G0 X3\r\nG0 X4\r\n")
    assert fake.read().decode("utf-8").count("ok") == 2
    assert fake.position == (4.0, 2.0, 0.0)
    fake.write(b"g0 x5 ; trailing comment\n")
    assert "ok" in fake.read().decode("utf-8")
    assert fake.position == (5.0, 2.0, 0.0)
    fake.write(b"(comment)G0 X6\n")
    assert "ok" in fake.read().decode("utf-8")
    assert fake.position == (6.0, 2.0, 0.0)
    fake.write(b"G0 X" + b"1" * 100 + b"\n")
    assert "error:11" in fake.read().decode("utf-8")
    assert fake.position == (6.0, 2.0, 0.0)
    fake.write(b"G1 Xabc\n")
    assert "error:2" in fake.read().decode("utf-8")
    assert fake.position == (6.0, 2.0, 0.0)
    fake.write(b"G0 X7\xff\n")
    assert "error:3" in fake.read().decode("utf-8")
    assert fake.position == (6.0, 2.0, 0.0)
    fake.write(b"G1 Q1\n")
    assert "error:20" in fake.read().decode("utf-8")
    assert fake.position == (6.0, 2.0, 0.0)


def test_queued_lines_are_acked_in_order_and_partial_framing_is_retained() -> None:
    fake = FakeGrbl()
    fake.write(b"G0 X1\nG0 X2\nG0 Xbad\nG0 X3\n")
    assert fake.read().decode("utf-8").splitlines() == ["ok", "ok", "error:2", "ok"]
    assert fake.position == (3.0, 0.0, 0.0)
    assert fake.written == ["G0 X1", "G0 X2", "G0 Xbad", "G0 X3"]
