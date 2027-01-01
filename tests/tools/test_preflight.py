from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.limits_config import load_limits_config
from tools.cnc_sender.preflight import PreflightReport, evaluate, refresh, run
from tools.cnc_sender.probe_config import load_probe_config
from tools.cnc_sender.profiles import active_profile_hashes, locate
from tools.cnc_sender.protocol import GrblSettings
from tools.cnc_sender.serial_config import load_serial_config
from tools.cnc_sender.session import Session
from tools.cnc_sender.state import BASELINE_COMMANDS, MachineState

REPO_ROOT = Path(__file__).parents[2]
FIXED_TS = "2026-12-14T00:00:00+00:00"
GOOD_VALUES: dict[int, float] = {
    6: 0.0,
    10: 1.0,
    20: 0.0,
    22: 1.0,
    130: 200.0,
    131: 200.0,
    132: 200.0,
}


def _baseline(version: str = "1.1f.20170801") -> dict[str, tuple[str, ...]]:
    baseline = dict.fromkeys(BASELINE_COMMANDS, ("ok",))
    baseline["$I"] = (f"[VER:{version}:]", "[OPT:V,15,128]", "ok")
    baseline["$#"] = ("[G54:0.000,0.000,0.000]",)
    return baseline


def _machine(
    *,
    state: str = "Idle",
    values: dict[int, float] | None = None,
    baseline: dict[str, tuple[str, ...]] | None = None,
    pins: frozenset[str] = frozenset(),
    gap_pending: bool = False,
    position: tuple[float, ...] | None = (0.0, 0.0, 0.0),
    wco: tuple[float, ...] | None = (0.0, 0.0, 0.0),
) -> MachineState:
    settings = GrblSettings(GOOD_VALUES if values is None else values)
    return MachineState(
        state=state,
        settings=settings,
        baseline=_baseline() if baseline is None else baseline,
        pins=pins,
        gap_pending=gap_pending,
        position=position,
        wco=wco,
    )


def _check(report: PreflightReport, name: str) -> bool:
    return next(check.ok for check in report.checks if check.name == name)


def test_healthy_machine_passes_every_check() -> None:
    baseline = _baseline(version="1.1f.abc12345")
    report = evaluate(_machine(baseline=baseline), expected_firmware="1.1f.abc12345")
    assert report.ok is True
    assert report.failed == ()
    assert report.warnings == ()
    assert {check.name for check in report.checks} == {
        "connection",
        "baseline",
        "position",
        "wco",
        "g54",
        "idle",
        "homing",
        "soft_limits",
        "numeric_parameters",
        "firmware",
    }


def test_unknown_state_fails_closed() -> None:
    report = evaluate(_machine(state="Unknown"))
    assert report.ok is False
    assert _check(report, "connection") is False
    assert _check(report, "idle") is False


def test_pending_gap_fails_closed() -> None:
    report = evaluate(_machine(gap_pending=True))
    assert report.ok is False
    assert _check(report, "connection") is False
    assert _check(report, "baseline") is False


def test_missing_baseline_fails_closed() -> None:
    baseline = _baseline()
    del baseline["$G"]
    report = evaluate(_machine(baseline=baseline))
    assert report.ok is False
    assert _check(report, "baseline") is False


def test_run_state_fails_the_idle_check() -> None:
    report = evaluate(_machine(state="Run"))
    assert report.ok is False
    assert _check(report, "idle") is False


def test_homing_disabled_fails() -> None:
    values = {**GOOD_VALUES, 22: 0.0}
    report = evaluate(_machine(values=values))
    assert report.ok is False
    assert _check(report, "homing") is False


def test_soft_limits_without_homing_fails() -> None:
    values = {**GOOD_VALUES, 20: 1.0, 22: 0.0}
    report = evaluate(_machine(values=values))
    assert report.ok is False
    assert _check(report, "soft_limits") is False


def test_soft_limits_disabled_passes_with_hard_limits() -> None:
    values = {**GOOD_VALUES, 20: 0.0, 22: 1.0}
    report = evaluate(_machine(values=values))
    assert report.ok is True
    assert _check(report, "soft_limits") is True


def test_active_probe_pin_does_not_fail_preflight() -> None:
    report = evaluate(_machine(pins=frozenset({"P"})))
    assert report.ok is True
    assert "probe_pin" not in {check.name for check in report.checks}


def test_missing_numeric_parameter_fails() -> None:
    values = {key: value for key, value in GOOD_VALUES.items() if key != 130}
    report = evaluate(_machine(values=values))
    assert report.ok is False
    assert _check(report, "numeric_parameters") is False


def test_out_of_range_numeric_parameter_fails() -> None:
    values = {**GOOD_VALUES, 6: 2.0}
    report = evaluate(_machine(values=values))
    assert report.ok is False
    assert _check(report, "numeric_parameters") is False


def _session(tmp_path: Path) -> tuple[Session, Path]:
    journal = tmp_path / "events.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: FakeGrbl(),
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    return session, journal


def _wco_session(tmp_path: Path) -> tuple[Session, Path, FakeGrbl]:
    journal = tmp_path / "events.jsonl"
    fake = FakeGrbl()
    fake.set_wco((0.0, 0.0, 0.0))
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    return session, journal, fake


def test_refresh_query_is_not_recorded(tmp_path: Path) -> None:
    session, journal = _session(tmp_path)
    session.open("fake")
    machine = refresh(session, actor="preflight")
    session.release()
    assert machine.state == "Idle"
    events = list(read_events(journal))
    queries = [
        event for event in events if event.type == "line_sent" and event.payload.get("line") == "?"
    ]
    assert all(event.actor != "preflight" for event in queries)
    assert all(event.subsystem != "preflight" for event in queries)


def test_run_passes_on_a_healthy_session(tmp_path: Path) -> None:
    session, _journal, _fake = _wco_session(tmp_path)
    session.open("fake")
    report = run(session)
    session.release()
    assert report.ok is True


def test_alarm_state_is_cleared_before_evaluation(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_wco((0.0, 0.0, 0.0))
    fake.set_state("Alarm")
    journal = tmp_path / "events.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    assert session.machine.state == "Alarm"
    start = len(fake.written)
    report = run(session, actor="preflight")
    added = fake.written[start:]
    session.release()
    assert report.ok is True
    assert _check(report, "idle") is True
    assert added == ["?", "$X", "?"]
    events = list(read_events(journal))
    sent = [
        event
        for event in events
        if event.type == "line_sent"
        and event.actor == "preflight"
        and event.payload.get("line") == "$X"
    ]
    assert len(sent) == 1
    assert sent[0].payload.get("reason") == "preflight_alarm_clear"


def test_non_alarm_state_failure_is_not_unlocked(tmp_path: Path) -> None:
    fake = FakeGrbl()
    fake.set_wco((0.0, 0.0, 0.0))
    session = Session(
        tmp_path / "events.jsonl",
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    fake.set_state("Run")
    start = len(fake.written)
    report = run(session)
    added = fake.written[start:]
    session.release()
    assert report.ok is False
    assert _check(report, "idle") is False
    assert "$X" not in added
    assert added == ["?"]


def test_fake_grbl_preflight_fails_closed_without_wco(tmp_path: Path) -> None:
    session, _journal = _session(tmp_path)
    session.open("fake")
    report = run(session)
    session.release()
    assert report.ok is False
    assert _check(report, "wco") is False
    assert session.machine  # projection remains inspectable without assuming a WCO


def test_run_fails_closed_when_the_session_is_closed(tmp_path: Path) -> None:
    session, _journal = _session(tmp_path)
    report = run(session)
    assert report.ok is False
    assert report.checks[0].name == "connection"


def test_firmware_check_warns_for_legacy_build_without_failing_preflight() -> None:
    report = evaluate(_machine(), expected_firmware="1.1f.abc12345")
    assert report.ok is True
    assert report.failed == ()
    firmware = next(check for check in report.checks if check.name == "firmware")
    assert firmware.ok is True
    assert firmware.warning is True
    assert "1.1f.20170801" in firmware.detail
    assert "1.1f.abc12345" in firmware.detail
    assert [check.name for check in report.warnings] == ["firmware"]


def test_firmware_check_warns_when_latest_build_is_unavailable() -> None:
    report = evaluate(_machine())
    assert report.ok is True
    firmware = next(check for check in report.checks if check.name == "firmware")
    assert firmware.warning is True
    assert "unavailable" in firmware.detail


def test_firmware_check_passes_without_warning_for_matching_build() -> None:
    baseline = _baseline(version="1.1f.abc12345")
    report = evaluate(_machine(baseline=baseline), expected_firmware="1.1f.abc12345")
    firmware = next(check for check in report.checks if check.name == "firmware")
    assert firmware.ok is True
    assert firmware.warning is False
    assert "matches" in firmware.detail


def test_run_records_a_firmware_warning_in_the_preflight_event(tmp_path: Path) -> None:
    session, journal, _fake = _wco_session(tmp_path)
    session.open("fake")
    report = run(session, actor="preflight")
    session.release()
    assert report.ok is True
    assert [check.name for check in report.warnings] == ["firmware"]
    events = list(read_events(journal))
    recorded = [event for event in events if event.type == "preflight"]
    assert len(recorded) == 1
    payload = recorded[0].payload
    assert payload.get("ok") is True
    checks = payload.get("checks")
    assert isinstance(checks, list)
    firmware = next(
        item for item in checks if isinstance(item, dict) and item.get("name") == "firmware"
    )
    assert firmware.get("ok") is True
    assert firmware.get("warning") is True
    warnings = payload.get("warnings")
    assert isinstance(warnings, list)
    assert warnings[0]["name"] == "firmware"


def test_run_records_a_preflight_event(tmp_path: Path) -> None:
    session, journal, _fake = _wco_session(tmp_path)
    session.open("fake")
    report = run(session, actor="preflight")
    session.release()
    assert report.ok is True
    events = list(read_events(journal))
    recorded = [event for event in events if event.type == "preflight"]
    assert len(recorded) == 1
    assert recorded[0].actor == "preflight"
    assert recorded[0].subsystem == "preflight"
    assert recorded[0].payload.get("ok") is True
    checks = recorded[0].payload.get("checks")
    assert isinstance(checks, list)
    names = {check["name"] for check in checks}
    assert {"position", "wco", "g54"} <= names


def test_preflight_emits_no_motion_or_homing(tmp_path: Path) -> None:
    session, _journal, fake = _wco_session(tmp_path)
    session.open("fake")
    start = len(fake.written)
    report = run(session)
    added = fake.written[start:]
    session.release()
    assert report.ok is True
    assert added == ["?"]
    assert not any(line.startswith(("$H", "$J", "G0", "G1", "G10", "G92")) for line in added)


@pytest.mark.parametrize(
    ("kwargs", "failed_check"),
    [
        ({"position": None}, "position"),
        ({"position": (0.0, float("nan"), 0.0)}, "position"),
        ({"position": (0.0, float("inf"), 0.0)}, "position"),
        ({"wco": None}, "wco"),
        ({"wco": (0.0, float("nan"), 0.0)}, "wco"),
        ({"wco": (0.0, float("inf"), 0.0)}, "wco"),
        ({"position": None, "wco": None}, "position"),
        ({"position": None, "wco": None}, "wco"),
    ],
)
def test_position_and_wco_fail_closed(kwargs: dict[str, object], failed_check: str) -> None:
    report = evaluate(_machine(**kwargs))  # type: ignore[arg-type]
    assert report.ok is False
    assert _check(report, failed_check) is False


def test_missing_or_nonfinite_g54_fails_closed() -> None:
    missing = _baseline()
    missing["$#"] = ("ok",)
    report = evaluate(_machine(baseline=missing))
    assert report.ok is False
    assert _check(report, "g54") is False

    baseline = _baseline()
    baseline["$#"] = ("[G54:nan,0.000,0.000]",)
    report = evaluate(_machine(baseline=baseline))
    assert report.ok is False
    assert _check(report, "g54") is False


def test_gap_pending_unknown_and_run_fail_position_and_frame_checks() -> None:
    for machine in (
        _machine(gap_pending=True),
        _machine(state="Unknown"),
        _machine(state="Run"),
    ):
        report = evaluate(machine)
        assert report.ok is False
        assert _check(report, "position") is True
        assert _check(report, "wco") is True


def test_session_and_preflight_events_carry_active_profile_hashes(tmp_path: Path) -> None:
    session, journal, _fake = _wco_session(tmp_path)
    session.open("fake")
    report = run(session, actor="preflight")
    session.release()
    assert report.ok is True
    profile = locate(REPO_ROOT)
    expected = {
        "limits": load_limits_config(profile.limits_path).sha256,
        "probing": load_probe_config(profile.probing_path).sha256,
        "serial": load_serial_config(profile.serial_path).sha256,
    }
    assert expected == active_profile_hashes(REPO_ROOT)
    events = list(read_events(journal))
    starts = [event for event in events if event.type == "session_start"]
    preflights = [event for event in events if event.type == "preflight"]
    assert len(starts) == 1
    assert len(preflights) == 1
    for event in (starts[0], preflights[0]):
        payload = event.payload
        assert payload.get("profiles") == expected
        assert payload.get("limits_sha256") == expected["limits"]
        assert payload.get("probing_sha256") == expected["probing"]
        assert payload.get("serial_sha256") == expected["serial"]
    assert active_profile_hashes(REPO_ROOT) == expected


@pytest.mark.parametrize("state", ["Check", "Home", "Hold", "Door", "Sleep", "Alarm"])
def test_every_non_idle_state_fails_the_idle_check(state: str) -> None:
    report = evaluate(_machine(state=state))
    assert report.ok is False
    assert _check(report, "idle") is False
