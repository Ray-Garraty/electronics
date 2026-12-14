from __future__ import annotations

from pathlib import Path

import pytest

from harness.common.gcode_contract import load_grbl_responses
from tools.cnc_sender.events import Event, read_events
from tools.cnc_sender.session import Session
from tools.cnc_sender.state import BASELINE_COMMANDS, MachineState, project_events
from tools.cnc_sender.transcript import TranscriptTransport, read_transcript

REPO_ROOT = Path(__file__).parents[2]
FIXTURES = Path(__file__).parent / "fixtures" / "protocol"
FIXED_TS = "2026-12-14T00:00:00+00:00"
RESPONSES = load_grbl_responses(REPO_ROOT)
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
def test_probe_alarms_are_classified_and_cleared(tmp_path: Path, name: str, code: str) -> None:
    machine, events = _run(tmp_path, name, [("cmd", "G38.2 Z-1")])
    assert machine.state == "Idle"
    assert machine.alarms == (code,)
    error = machine.last_error
    assert error is not None
    assert error.code == code
    assert error.known is True
    assert error.checks
    assert _sent(events, "G38.2 Z-1").corr_id == error.corr_id
    assert _sent(events, "$X").actor == "sender"


def test_alarm_unlock_is_automatic_and_records_the_cause(tmp_path: Path) -> None:
    machine, events = _run(tmp_path, "alarm_unlock", [("cmd", "G38.2 Z-1")])
    assert machine.state == "Idle"
    assert machine.alarms == ("ALARM:4",)
    assert "Caution: Unlocked" in machine.messages
    assert machine.last_error is not None
    assert machine.last_error.code == "ALARM:4"
    history = _states(events)
    assert "Alarm" in history
    assert history.index("Alarm") < len(history) - 1
    unlock = _sent(events, "$X")
    assert unlock.payload.get("reason") == "auto_unlock"
    assert unlock.payload.get("alarm_code") == "ALARM:4"
    assert unlock.payload.get("alarm_cause") == machine.last_error.cause


def test_soft_reset_marks_state_unknown_until_a_baseline(tmp_path: Path) -> None:
    machine, events = _run(
        tmp_path,
        "soft_reset",
        [("rt", b"\x18"), ("cmd", "?")],
    )
    history = _states(events)
    assert "Unknown" in history
    assert "Alarm" in history
    assert machine.state == "Idle"
    assert any("to unlock" in message for message in machine.messages)
    assert "Caution: Unlocked" in machine.messages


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
