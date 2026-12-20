from __future__ import annotations

from pathlib import Path

import pytest

from harness.common.gcode_contract import load_grbl_responses
from tools.cnc_sender.protocol import (
    MAX_PENDING_COMMANDS,
    Ack,
    CommandTracker,
    ErrorResponse,
    GrblProtocol,
    GrblSettings,
    LimitEvent,
    Message,
    ModalState,
    ProbeGuardEvent,
    ProtocolError,
    StatusReport,
    VersionInfo,
    is_comment_or_empty,
    load_firmware_events,
    load_probe_events,
    parse_status,
)

REPO_ROOT = Path(__file__).parents[2]


def _protocol() -> GrblProtocol:
    return GrblProtocol(load_grbl_responses(REPO_ROOT), load_firmware_events(REPO_ROOT))


def _all_events_protocol() -> GrblProtocol:
    return GrblProtocol(
        load_grbl_responses(REPO_ROOT),
        load_firmware_events(REPO_ROOT),
        load_probe_events(REPO_ROOT),
    )


def test_ok_correlates_to_the_oldest_sent_line() -> None:
    protocol = _protocol()
    protocol.push_sent("c1", "G4 P0")
    protocol.push_sent("c2", "G0 X1")
    first = protocol.consume("ok")
    second = protocol.consume("ok")
    assert first == Ack(corr_id="c1", line="G4 P0")
    assert second == Ack(corr_id="c2", line="G0 X1")
    assert len(protocol.tracker) == 0


def test_comments_and_empty_lines_are_tracked_and_acked() -> None:
    protocol = _protocol()
    protocol.push_sent("c1", "(comment)")
    protocol.push_sent("c2", "")
    assert is_comment_or_empty("(comment)")
    assert is_comment_or_empty("; comment")
    assert is_comment_or_empty("")
    assert protocol.consume("ok") == Ack(corr_id="c1", line="(comment)")
    assert protocol.consume("ok") == Ack(corr_id="c2", line="")


def test_error_is_classified_and_correlated() -> None:
    protocol = _protocol()
    protocol.push_sent("c1", "M6")
    parsed = protocol.consume("error:20")
    assert isinstance(parsed, ErrorResponse)
    assert parsed.code == "error:20"
    assert parsed.known is True
    assert parsed.corr_id == "c1"
    assert parsed.line == "M6"
    assert parsed.diagnostic is not None
    assert "unsupported" in parsed.diagnostic.cause


def test_unknown_error_code_is_not_guessed() -> None:
    protocol = _protocol()
    protocol.push_sent("c1", "G0 X1")
    parsed = protocol.consume("error:99")
    assert isinstance(parsed, ErrorResponse)
    assert parsed.code == "error:99"
    assert parsed.known is False
    assert parsed.diagnostic is None
    assert parsed.corr_id == "c1"


def test_alarm_codes_are_classified() -> None:
    protocol = _protocol()
    for number in (4, 5):
        protocol.push_sent(f"c{number}", "G38.2 Z-1")
        parsed = protocol.consume(f"ALARM:{number}")
        assert isinstance(parsed, ErrorResponse)
        assert parsed.kind == "ALARM"
        assert parsed.known is True
        assert parsed.diagnostic is not None
        checks = " ".join(parsed.diagnostic.checks)
        assert "probe" in parsed.diagnostic.cause.lower()
        if number == 4:
            assert "$6" in checks
        else:
            assert "search depth" in checks


def test_status_report_parses_position_buffer_pins_and_overrides() -> None:
    status = parse_status(
        "<Run|MPos:1.000,2.000,3.000|Bf:12,110|FS:500,1000|Pn:PX|"
        "Ov:100,90,80|WCO:-1.000,-2.000,-3.000>"
    )
    assert status.state == "Run"
    assert status.substate is None
    assert status.position_kind == "MPos"
    assert status.position == (1.0, 2.0, 3.0)
    assert status.wco == (-1.0, -2.0, -3.0)
    assert status.buffer is not None
    assert status.buffer.blocks_available == 12
    assert status.buffer.rx_bytes_available == 110
    assert status.pins == frozenset({"P", "X"})
    assert status.probe_triggered is True
    assert status.overrides is not None
    assert status.overrides.feed == 100
    assert status.feed == 500.0
    assert status.spindle == 1000.0


def test_status_report_parses_wpos_and_substate() -> None:
    status = parse_status("<Hold:0|WPos:-1.000,0.000,2.000|FS:0,0>")
    assert status.state == "Hold"
    assert status.substate == 0
    assert status.position_kind == "WPos"
    assert status.position == (-1.0, 0.0, 2.0)
    assert status.probe_triggered is False


def test_settings_select_position_and_probe_polarity() -> None:
    protocol = _protocol()
    for line in ("$6=1", "$10=2", "$20=1", "$22=1"):
        protocol.consume(line)
    settings = protocol.settings
    assert settings.position_kind == "WPos"
    assert settings.reports_buffer is True
    assert settings.probe_inverted is True
    assert settings.soft_limits_enabled is True
    assert settings.homing_enabled is True
    protocol.consume("$10=1")
    assert protocol.settings.position_kind == "MPos"
    assert protocol.settings.reports_buffer is False


def test_settings_can_be_loaded_from_a_printout() -> None:
    settings = GrblSettings.from_lines(["$6=0", "$10=1", "ok", "not a setting"])
    assert settings.get_int(6) == 0
    assert settings.get_int(10) == 1


def test_message_version_and_modal_lines_parse() -> None:
    protocol = _protocol()
    assert protocol.consume("[MSG:Caution: Unlocked]") == Message("Caution: Unlocked")
    assert protocol.consume("[VER:1.1f.20170801:]") == VersionInfo(
        version="1.1f.20170801:", options=None
    )
    assert protocol.consume("[OPT:V,15,128]") == VersionInfo(version=None, options="V,15,128")
    assert protocol.consume("[GC:G0 G54 G17]") == ModalState(words=("G0", "G54", "G17"))


def test_status_can_be_completed_without_an_ok() -> None:
    protocol = _protocol()
    protocol.push_sent("c1", "?")
    parsed = protocol.consume("<Idle|MPos:0.000,0.000,0.000|FS:0,0>")
    assert isinstance(parsed, StatusReport)
    pending = protocol.complete("c1")
    assert pending is not None
    assert pending.line == "?"
    assert len(protocol.tracker) == 0


def test_malformed_status_fails_closed() -> None:
    with pytest.raises(ProtocolError, match="Bf"):
        parse_status("<Idle|MPos:0,0,0|Bf:x,1>")
    with pytest.raises(ProtocolError, match="status report"):
        parse_status("<Idle|MPos:0,0,0")


def test_unrecognized_line_returns_none() -> None:
    protocol = _protocol()
    assert protocol.consume("Grbl 1.1f ['$' for help]") is None


@pytest.mark.parametrize(
    ("line", "axis", "direction", "state"),
    [
        ("[MSG:LIMIT_EVENT axis=X dir=+1 state=cancelled]", "X", 1, "cancelled"),
        ("[MSG:LIMIT_EVENT axis=Y dir=-1 state=cancelled]", "Y", -1, "cancelled"),
        ("[MSG:LIMIT_EVENT axis=Z dir=-1 state=soft_cancelled]", "Z", -1, "soft_cancelled"),
        ("[MSG:LIMIT_EVENT axis=X dir=0 state=idle]", "X", 0, "idle"),
    ],
)
def test_limit_event_parses_with_the_contract(
    line: str, axis: str, direction: int, state: str
) -> None:
    parsed = _protocol().consume(line)
    assert parsed == LimitEvent(
        axis=axis,
        direction=direction,
        state=state,
        raw=line[len("[MSG:") : -1],
    )


def test_non_limit_message_stays_a_message() -> None:
    assert _protocol().consume("[MSG:Caution: Unlocked]") == Message("Caution: Unlocked")


def test_limit_event_fails_closed_on_a_bad_field() -> None:
    with pytest.raises(ProtocolError, match="axis"):
        _protocol().consume("[MSG:LIMIT_EVENT axis=Q dir=+1 state=cancelled]")
    with pytest.raises(ProtocolError, match="direction"):
        _protocol().consume("[MSG:LIMIT_EVENT axis=X dir=+2 state=cancelled]")


@pytest.mark.parametrize(
    ("line", "state"),
    [
        ("[MSG:PROBE_EVENT axis=Z dir=-1 state=stopped]", "stopped"),
        ("[MSG:PROBE_EVENT axis=Z dir=-1 state=blocked]", "blocked"),
    ],
)
def test_probe_guard_event_parses_with_the_contract(line: str, state: str) -> None:
    parsed = _all_events_protocol().consume(line)
    assert parsed == ProbeGuardEvent(
        axis="Z",
        direction=-1,
        state=state,
        raw=line[len("[MSG:") : -1],
    )


def test_probe_guard_event_fails_closed_on_a_malformed_field() -> None:
    with pytest.raises(ProtocolError, match="field"):
        _all_events_protocol().consume("[MSG:PROBE_EVENT axis=Z dir=-1 state]")
    with pytest.raises(ProtocolError, match="fields"):
        _all_events_protocol().consume("[MSG:PROBE_EVENT axis=Z dir=-1]")


@pytest.mark.parametrize(
    ("line", "match"),
    [
        ("[MSG:PROBE_EVENT axis=X dir=-1 state=stopped]", "axis"),
        ("[MSG:PROBE_EVENT axis=Z dir=+1 state=stopped]", "direction"),
        ("[MSG:PROBE_EVENT axis=Z dir=-1 state=cancelled]", "state"),
    ],
)
def test_probe_guard_event_fails_closed_on_a_wrong_value(line: str, match: str) -> None:
    with pytest.raises(ProtocolError, match=match):
        _all_events_protocol().consume(line)


def test_limit_event_control_line_still_parses_with_probe_events_loaded() -> None:
    line = "[MSG:LIMIT_EVENT axis=X dir=+1 state=cancelled]"
    assert _all_events_protocol().consume(line) == LimitEvent(
        axis="X",
        direction=1,
        state="cancelled",
        raw=line[len("[MSG:") : -1],
    )


def test_probe_event_contract_missing_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(ProtocolError, match="probe-event contract"):
        load_probe_events(tmp_path)


def test_reset_banner_is_detected() -> None:
    from tools.cnc_sender.protocol import is_reset_banner

    assert is_reset_banner("Grbl 1.1h ['$' for help]")
    assert is_reset_banner("Grbl 1.1f ['$' for help]\r")
    assert not is_reset_banner("ok")
    assert not is_reset_banner("Grbl")


def test_protocol_reset_clears_tracker_and_settings() -> None:
    protocol = _protocol()
    protocol.consume("$6=1")
    assert protocol.settings.get_int(6) == 1
    protocol.push_sent("c1", "G4 P0")
    protocol.reset()
    assert len(protocol.tracker) == 0
    assert protocol.settings.get_int(6) is None


@pytest.mark.parametrize(
    "line",
    [
        "<Idle|MPos:nan,0.000,0.000|FS:0,0>",
        "<Idle|MPos:inf,0.000,0.000|FS:0,0>",
        "<Idle|WPos:0.000,-inf,0.000|FS:0,0>",
        "<Idle|MPos:0.000,0.000,0.000|WCO:nan,0.000,0.000>",
        "<Idle|MPos:0.000,0.000,0.000|FS:nan,0>",
        "<Idle|MPos:0.000,0.000,0.000|FS:0,inf>",
        "<Idle|MPos:0.000,0.000,0.000|F:nan>",
    ],
)
def test_non_finite_status_values_fail_closed(line: str) -> None:
    with pytest.raises(ProtocolError, match="non-finite"):
        parse_status(line)


@pytest.mark.parametrize("line", ["$100=nan", "$101=inf", "$102=-inf", "$103=NaN"])
def test_non_finite_setting_values_fail_closed(line: str) -> None:
    with pytest.raises(ProtocolError, match="not finite"):
        _protocol().consume(line)


@pytest.mark.parametrize(
    "line", ["error:", "error:abc", "error:-1", "ALARM:", "ALARM:x", "ALARM:4x"]
)
def test_malformed_error_and_alarm_lines_fail_closed(line: str) -> None:
    with pytest.raises(ProtocolError, match="malformed error"):
        _protocol().consume(line)


@pytest.mark.parametrize(
    "line",
    ["<Idle|MPos:0,0,0>trailing", "<Idle|MPos:0,0,0", "<Idle|Bogus>"],
)
def test_malformed_status_lines_fail_closed(line: str) -> None:
    with pytest.raises(ProtocolError):
        _protocol().consume(line)


def test_valid_control_lines_still_parse_after_hardening() -> None:
    protocol = _all_events_protocol()
    assert protocol.consume("ok") == Ack(corr_id=None, line=None)
    assert isinstance(protocol.consume("error:20"), ErrorResponse)
    assert isinstance(protocol.consume("ALARM:4"), ErrorResponse)
    assert isinstance(protocol.consume("<Idle|MPos:1,2,3|FS:500,0>"), StatusReport)
    assert protocol.consume("[MSG:Caution: Unlocked]") == Message("Caution: Unlocked")
    assert isinstance(protocol.consume("[GC:G0 G54]"), ModalState)
    assert protocol.consume("$100=800.5").value == 800.5


def test_command_tracker_enforces_its_cap() -> None:
    tracker = CommandTracker(max_pending=2)
    tracker.push("c1", "G0 X1")
    tracker.push("c2", "G0 X2")
    with pytest.raises(ProtocolError, match="full"):
        tracker.push("c3", "G0 X3")
    assert len(tracker) == 2
    assert tracker.max_pending == 2


def test_protocol_tracker_is_bounded_by_default() -> None:
    protocol = _protocol()
    for index in range(MAX_PENDING_COMMANDS):
        protocol.push_sent(f"c{index}", "G4 P0")
    with pytest.raises(ProtocolError, match="full"):
        protocol.push_sent("overflow", "G4 P0")
    assert len(protocol.tracker) == MAX_PENDING_COMMANDS
    protocol.reset()
    assert len(protocol.tracker) == 0
