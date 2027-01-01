from __future__ import annotations

from pathlib import Path

import pytest

from harness.common.gcode_contract import load_grbl_responses
from tools.cnc_sender.events import Event, read_events
from tools.cnc_sender.limits_config import load_limits_config
from tools.cnc_sender.session import MachineResetError, Session
from tools.cnc_sender.state import (
    BASELINE_COMMANDS,
    MachineState,
    parse_work_coordinates,
    project_events,
)
from tools.cnc_sender.transcript import TranscriptTransport, read_transcript

REPO_ROOT = Path(__file__).parents[2]
FIXTURES = Path(__file__).parent / "fixtures" / "protocol"
JOB_FIXTURE = Path(__file__).parent / "fixtures" / "events" / "job.jsonl"
FIXED_TS = "2026-12-14T00:00:00+00:00"
RESPONSES = load_grbl_responses(REPO_ROOT)
LIMITS = load_limits_config(REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml")
Action = tuple[str, str | bytes]


def _run(
    tmp_path: Path,
    name: str,
    actions: list[Action],
    *,
    baseline: str = "baseline.jsonl",
) -> tuple[MachineState, list[Event]]:
    records = (
        *read_transcript(FIXTURES / baseline),
        *read_transcript(FIXTURES / f"{name}.jsonl"),
    )
    transport = TranscriptTransport(records)
    journal = tmp_path / f"{name}.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("transcript")
    for kind, value in actions:
        if kind == "cmd":
            assert isinstance(value, str)
            session.command(value, actor="test")
        else:
            assert isinstance(value, bytes)
            session.realtime(value, actor="test")
    session.release()
    events = list(read_events(journal))
    return project_events(events, responses=RESPONSES), events


def _states(events: list[Event]) -> list[str]:
    return [
        project_events(events[:index], responses=RESPONSES).state
        for index in range(len(events) + 1)
    ]


def _sent(events: list[Event], line: str) -> Event:
    return next(
        event for event in events if event.type == "line_sent" and event.payload.get("line") == line
    )


def test_comment_only_transcript_ends_idle(tmp_path: Path) -> None:
    machine, events = _run(tmp_path, "comment_only", [("cmd", "(note)")])
    assert machine.state == "Idle"
    assert machine.known is True
    assert machine.errors == 0
    assert machine.last_error is None
    assert set(machine.baseline) == BASELINE_COMMANDS
    sent = _sent(events, "(note)")
    assert sent.corr_id is not None
    assert any(event.type == "ack" and event.corr_id == sent.corr_id for event in events)


def test_msg_comment_and_m0_pause(tmp_path: Path) -> None:
    machine, events = _run(
        tmp_path,
        "msg_pause",
        [("cmd", "(MSG, pause before tool change)"), ("cmd", "M0"), ("cmd", "?")],
    )
    assert machine.state == "Hold"
    assert machine.substate == 0
    _sent(events, "(MSG, pause before tool change)")
    _sent(events, "M0")


def test_hold_resume_state_history(tmp_path: Path) -> None:
    _machine, events = _run(
        tmp_path,
        "hold_resume",
        [("rt", b"!"), ("cmd", "?"), ("rt", b"~"), ("cmd", "?"), ("cmd", "?")],
    )
    history = _states(events)
    assert "Hold" in history
    assert "Run" in history
    assert history.index("Hold") < history.index("Run")
    assert history[-1] == "Idle"


def test_mid_file_error_correlates_the_exact_line(tmp_path: Path) -> None:
    machine, events = _run(
        tmp_path,
        "mid_file_error",
        [("cmd", "G1 X10"), ("cmd", "?")],
    )
    assert machine.errors == 1
    error = machine.last_error
    assert error is not None
    assert error.code == "error:20"
    assert error.line == "G1 X10"
    assert error.known is True
    assert error.checks
    assert error.corr_id == _sent(events, "G1 X10").corr_id


@pytest.mark.parametrize(("name", "code"), [("alarm4", "ALARM:4"), ("alarm5", "ALARM:5")])
def test_probe_alarms_are_classified_and_remain_latched(
    tmp_path: Path, name: str, code: str
) -> None:
    machine, events = _run(tmp_path, name, [("cmd", "G38.2 Z-1")])
    assert machine.state == "Alarm"
    assert machine.alarms == (code,)
    error = machine.last_error
    assert error is not None
    assert error.code == code
    assert error.known is True
    assert error.checks
    assert _sent(events, "G38.2 Z-1").corr_id == error.corr_id
    assert not any(
        event.type == "line_sent" and event.payload.get("line") == "$X" for event in events
    )


def test_generic_alarm_requires_operator_unlock_and_records_the_cause(tmp_path: Path) -> None:
    machine, events = _run(tmp_path, "alarm_unlock", [("cmd", "G38.2 Z-1")])
    assert machine.state == "Alarm"
    assert machine.alarms == ("ALARM:4",)
    assert "Caution: Unlocked" not in machine.messages
    assert machine.last_error is not None
    assert machine.last_error.code == "ALARM:4"
    history = _states(events)
    assert "Alarm" in history
    assert history[-1] == "Alarm"
    assert not any(
        event.type == "line_sent" and event.payload.get("line") == "$X" for event in events
    )


def test_soft_reset_marks_state_unknown_until_a_baseline(tmp_path: Path) -> None:
    records = (
        *read_transcript(FIXTURES / "baseline.jsonl"),
        *read_transcript(FIXTURES / "soft_reset.jsonl"),
    )
    transport = TranscriptTransport(records)
    journal = tmp_path / "soft_reset.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("transcript")
    try:
        session.realtime(b"\x18", actor="test")
        with pytest.raises(MachineResetError, match="reset"):
            session.command("?", actor="test")
        machine = session.machine
        assert machine.state == "Unknown"
        assert machine.gap_pending is True
        assert set(machine.baseline) == set()
    finally:
        session.release()
    events = list(read_events(journal))
    gaps = [event for event in events if event.type == "gap"]
    assert [event.payload.get("reason") for event in gaps] == ["reset_banner"]
    assert not any(
        event.type == "line_sent" and event.payload.get("line") == "$X" for event in events
    )


def test_settings_variant_selects_wpos_buffer_and_probe_polarity(tmp_path: Path) -> None:
    machine, events = _run(
        tmp_path,
        "settings_wpos",
        [("cmd", "?")],
        baseline="baseline_wpos.jsonl",
    )
    assert machine.state == "Idle"
    assert machine.settings.position_kind == "WPos"
    assert machine.settings.reports_buffer is True
    assert machine.settings.probe_inverted is True
    assert machine.settings.soft_limits_enabled is True
    assert machine.settings.homing_enabled is True
    assert machine.position_kind == "WPos"
    assert machine.buffer is not None
    assert machine.overrides is not None
    assert machine.probe_triggered is True
    accounting = [event for event in events if event.type == "buffer_accounting"]
    assert accounting
    assert accounting[-1].payload.get("blocks_available") == 15
    assert accounting[-1].payload.get("rx_bytes_available") == 128


def test_default_baseline_selects_mpos_without_a_buffer_field(tmp_path: Path) -> None:
    machine, _events = _run(tmp_path, "comment_only", [("cmd", "(note)")])
    assert machine.settings.position_kind == "MPos"
    assert machine.settings.reports_buffer is False
    assert machine.position_kind == "MPos"
    assert machine.buffer is None


def test_work_coordinates_parse_the_g54_line() -> None:
    lines = (
        "[G55:1.000,2.000,3.000]",
        "[G54:10.000,-5.500,0.250]",
        "[G92:0.000,0.000,2.000]",
    )
    assert parse_work_coordinates(lines) == (10.0, -5.5, 0.25)
    assert parse_work_coordinates(("[G55:1.000,2.000,3.000]",)) is None


def test_job_fixture_projects_pause_alert_and_completion() -> None:
    events = list(read_events(JOB_FIXTURE))
    machine = project_events(events, responses=RESPONSES)
    assert machine.preflight_ok is True
    assert machine.preflight is not None
    assert [check.name for check in machine.preflight] == ["idle", "baseline"]
    assert machine.job.status == "completed"
    assert machine.job.file_sha256 == "abc"
    assert machine.job.line_count == 4
    assert machine.job.line_no == 4
    assert machine.job.lines_sent == 2
    assert machine.job.lines_skipped == 2
    assert machine.job.outcome == "completed"
    assert machine.alerts[0].text == "install the 0.4 mm drill"
    assert machine.alerts[0].source == "file"
    assert machine.alerts[0].line_no == 2


def test_job_state_transitions_from_the_fixture() -> None:
    events = list(read_events(JOB_FIXTURE))
    statuses = [
        project_events(events[:index], responses=RESPONSES).job.status
        for index in range(len(events) + 1)
    ]
    assert "running" in statuses
    assert "paused" in statuses
    assert statuses.index("paused") < statuses.index("completed")


def test_line_sent_outside_the_job_does_not_advance_the_job() -> None:
    start = next(event for event in read_events(JOB_FIXTURE) if event.type == "job_start")
    sent = Event(
        seq=2,
        ts=FIXED_TS,
        actor="cli",
        type="line_sent",
        subsystem="stream",
        payload={"line": "G21", "line_no": 9},
        corr_id="c9",
    )
    machine = project_events([start, sent], responses=RESPONSES)
    assert machine.job.line_no == 0
    assert machine.job.lines_sent == 0
    assert machine.lines_sent == 1


def test_job_fixture_projects_probe_map_and_transform() -> None:
    events = list(read_events(JOB_FIXTURE))
    machine = project_events(events, responses=RESPONSES)
    assert machine.probe.status == "failed"
    assert machine.probe.runs == 2
    assert machine.probe.failures == 1
    assert machine.probe.points_done == 1
    assert machine.probe.reason
    assert machine.map.sha256 == "probe-map-sha256"
    assert machine.map.path == "heightmap.map"
    assert machine.map.grid_x == 3
    assert machine.map.grid_y == 2
    assert machine.map.points_done == 7
    assert machine.map.points_total == 7
    assert machine.transform.original_sha256 == "orig-sha256"
    assert machine.transform.map_sha256 == "map-sha256"
    assert machine.transform.original_line_count == 4
    assert machine.transform.transformed_line_count == 9
    assert machine.transform.segments == 3
    assert machine.transform.uncorrected_z_moves == 1


def test_probe_projection_reaches_running_then_completed() -> None:
    events = list(read_events(JOB_FIXTURE))
    statuses = [
        project_events(events[:index], responses=RESPONSES).probe.status
        for index in range(len(events) + 1)
    ]
    assert "running" in statuses
    assert "completed" in statuses
    assert statuses.index("running") < statuses.index("completed")
    assert statuses[-1] == "failed"


def _motion_event(seq: int, event_type: str, payload: dict[str, object]) -> Event:
    return Event(
        seq=seq,
        ts=FIXED_TS,
        actor="motion",
        type=event_type,
        subsystem="motion",
        payload=payload,
    )


def test_limit_event_keeps_axis_direction_and_state() -> None:
    event = _motion_event(
        1,
        "limit_hit",
        {
            "axis": "X",
            "direction": -1,
            "state": "soft_cancelled",
            "code": None,
            "position": [1.0, 2.0, 3.0],
        },
    )
    machine = project_events([event], responses=RESPONSES)
    limit = machine.motion.limit
    assert machine.motion.limit_hits == 1
    assert limit is not None
    assert limit.axis == "X"
    assert limit.direction == -1
    assert limit.state == "soft_cancelled"
    assert limit.position == (1.0, 2.0, 3.0)


def _status_ack(seq: int, status_line: str) -> Event:
    return Event(
        seq=seq,
        ts=FIXED_TS,
        actor="sender",
        type="ack",
        subsystem="stream",
        corr_id=f"c{seq}",
        payload={"line": "?", "response": [status_line]},
    )


def test_limit_hit_snaps_the_axis_to_the_extreme_with_pulloff() -> None:
    events = [
        _status_ack(1, "<Idle|MPos:284.600,10.000,5.000|FS:0,0>"),
        _motion_event(2, "limit_hit", {"axis": "X", "direction": 1, "state": "cancelled"}),
        _status_ack(3, "<Idle|MPos:284.869,10.000,5.000|FS:0,0>"),
    ]
    machine = project_events(events, responses=RESPONSES, limits=LIMITS)
    assert machine.position is not None
    assert machine.position[0] == pytest.approx(-LIMITS.limit_pulloff_mm)
    assert machine.position[1:] == (10.0, 5.0)
    assert machine.motion.limit is not None
    assert machine.motion.limit.position is not None
    assert machine.motion.limit.position[0] == pytest.approx(-LIMITS.limit_pulloff_mm)


def test_position_correction_persists_on_later_status_reports() -> None:
    events = [
        _status_ack(1, "<Idle|MPos:284.600,0.000,0.000|FS:0,0>"),
        _motion_event(2, "limit_hit", {"axis": "X", "direction": 1, "state": "cancelled"}),
        _status_ack(3, "<Idle|MPos:284.869,0.000,0.000|FS:0,0>"),
        _status_ack(4, "<Idle|MPos:285.000,0.000,0.000|FS:0,0>"),
    ]
    machine = project_events(events, responses=RESPONSES, limits=LIMITS)
    assert machine.position is not None
    assert machine.position[0] == pytest.approx(-1.869)


def test_negative_limit_hit_snaps_to_the_negative_extreme() -> None:
    travel = LIMITS.travel_x_mm
    assert travel is not None
    events = [
        _status_ack(1, "<Idle|MPos:-282.000,0.000,0.000|FS:0,0>"),
        _motion_event(2, "limit_hit", {"axis": "X", "direction": -1, "state": "cancelled"}),
        _status_ack(3, "<Idle|MPos:-284.869,0.000,0.000|FS:0,0>"),
    ]
    machine = project_events(events, responses=RESPONSES, limits=LIMITS)
    assert machine.position is not None
    assert machine.position[0] == pytest.approx(-travel + LIMITS.limit_pulloff_mm)


def test_soft_limit_and_unknown_direction_do_not_snap() -> None:
    for payload in (
        {"axis": "X", "direction": -1, "state": "soft_cancelled"},
        {"axis": "X", "direction": -1, "code": "ALARM:2"},
        {"axis": "X", "direction": 0, "state": "idle"},
    ):
        events = [
            _status_ack(1, "<Idle|MPos:10.000,20.000,30.000|FS:0,0>"),
            _motion_event(2, "limit_hit", payload),
            _status_ack(3, "<Idle|MPos:10.000,20.000,30.000|FS:0,0>"),
        ]
        machine = project_events(events, responses=RESPONSES, limits=LIMITS)
        assert machine.position == (10.0, 20.0, 30.0)


def test_homing_clears_the_position_correction() -> None:
    events = [
        _status_ack(1, "<Idle|MPos:284.869,0.000,0.000|FS:0,0>"),
        _motion_event(2, "limit_hit", {"axis": "X", "direction": 1, "state": "cancelled"}),
        _status_ack(3, "<Idle|MPos:284.869,0.000,0.000|FS:0,0>"),
        _motion_event(4, "home_end", {"position": [0.0, 0.0, 0.0]}),
        _status_ack(5, "<Idle|MPos:1.000,0.000,0.000|FS:0,0>"),
    ]
    machine = project_events(events, responses=RESPONSES, limits=LIMITS)
    assert machine.position is not None
    assert machine.position[0] == pytest.approx(1.0)


def test_motion_events_project_into_motion_state() -> None:
    events = [
        _motion_event(1, "jog_start", {"axis": "X", "direction": 1, "step": 1.0, "feed": 200}),
        _motion_event(
            2,
            "jog_end",
            {"outcome": "completed", "position": [1.0, 0.0, 0.0], "state": "Idle"},
        ),
        _motion_event(3, "work_zero", {"old_g54_x": 0.0, "new_g54_x": 1.0}),
        _motion_event(4, "goto_work_start", {"safe_z": 3.0, "position": [1.0, 0.0, 0.0]}),
        _motion_event(5, "goto_work_end", {"outcome": "completed", "position": [0.0, 0.0, 3.0]}),
        _motion_event(6, "z_probe_start", {"safe_z_mm": 5.0}),
        _motion_event(
            7,
            "z_probe_end",
            {"contact": [0.0, 0.0, 2.0], "g92": "[G92:0.000,0.000,2.000]"},
        ),
        _motion_event(8, "home_start", {"position": [0.0, 0.0, 3.0], "wco": [0.0, 0.0, 0.0]}),
        _motion_event(
            9,
            "home_end",
            {"duration_s": 1.5, "position": [0.0, 0.0, 0.0], "wco": [0.0, 0.0, 0.0]},
        ),
        _motion_event(10, "limit_hit", {"axis": "Z", "direction": 1, "code": "ALARM:1"}),
        _motion_event(11, "home_fail", {"code": "ALARM:1", "reason": "homing alarm"}),
        _motion_event(12, "z_probe_fail", {"reason": "no contact"}),
    ]
    machine = project_events(events, responses=RESPONSES)
    motion = machine.motion
    assert motion.jogs == 1
    assert motion.homes == 1
    assert motion.probes == 1
    assert motion.limit_hits == 1
    assert motion.failures == 2
    assert motion.action == "probe-z"
    assert motion.status == "failed"
    assert motion.limit is not None
    assert motion.limit.axis == "Z"
    assert motion.limit.code == "ALARM:1"
    assert motion.code == "ALARM:1"
    assert motion.contact == (0.0, 0.0, 2.0)
    assert motion.g92 == "[G92:0.000,0.000,2.000]"
    after_home = project_events(events[:9], responses=RESPONSES).motion
    assert after_home.action == "home"
    assert after_home.duration_s == 1.5
    assert after_home.homes == 1


def test_unknown_status_state_maps_to_fail_closed_unknown() -> None:
    event = Event(
        seq=1,
        ts=FIXED_TS,
        actor="sender",
        type="ack",
        subsystem="stream",
        payload={
            "line": "?",
            "response": ["<Bogus:7|MPos:1.000,2.000,3.000|FS:0,0>"],
        },
    )
    machine = project_events([event], responses=RESPONSES)
    assert machine.state == "Unknown"
    assert machine.known is False
    assert machine.substate is None
    assert machine.position == (1.0, 2.0, 3.0)


def test_status_fs_spindle_speed_is_projected_into_the_machine_state() -> None:
    events = [
        _status_ack(1, "<Idle|MPos:0.000,0.000,0.000|FS:0,0>"),
        _status_ack(2, "<Run|MPos:0.000,0.000,0.000|FS:300,6000>"),
    ]
    machine = project_events(events, responses=RESPONSES)
    assert machine.spindle_rpm == 6000.0

    stopped = project_events(
        [*events, _status_ack(3, "<Idle|MPos:0.000,0.000,0.000|FS:0,0>")],
        responses=RESPONSES,
    )
    assert stopped.spindle_rpm == 0.0
