"""Real-firmware matrix for the operator-control contract.

Every manifest row in ``lib/sender/operator_control.yaml`` maps to exactly one
parameterized test here. Tests compile the actual patched Grbl C through the
host runner and drive it through a real ``Session`` (OC-8, OC-9, OC-10).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.firmware.host_firmware import (
    FirmwareState,
    HostFirmwareTransport,
    build_host_runner,
)
from tools.cnc_sender.session import Session
from tools.cnc_sender.transport import TransportError

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = REPO_ROOT / "lib" / "sender" / "operator_control.yaml"
JOG_CANCEL = 0x80
EXPECTED_STATES = (
    "idle",
    "cycle",
    "cycle_line_pending",
    "hold",
    "hold_suspend",
    "homing",
    "jog",
    "probe",
    "alarm",
)
EXPECTED_CASE_IDS = (
    "pause_idle",
    "pause_cycle",
    "pause_cycle_line_pending",
    "pause_hold",
    "pause_hold_suspend",
    "pause_homing",
    "pause_jog",
    "pause_probe",
    "pause_alarm",
    "resume_idle",
    "resume_cycle",
    "resume_cycle_line_pending",
    "resume_hold",
    "resume_hold_suspend",
    "resume_homing",
    "resume_jog",
    "resume_probe",
    "resume_alarm",
    "soft_stop_idle",
    "soft_stop_cycle",
    "soft_stop_cycle_line_pending",
    "soft_stop_hold",
    "soft_stop_hold_suspend",
    "soft_stop_homing",
    "soft_stop_jog",
    "soft_stop_probe",
    "soft_stop_alarm",
)
EXPECTED_KEYS = {"id", "command", "state", "expect"}


def _load_manifest() -> dict[str, Any]:
    raw = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, dict), "operator-control manifest must be a mapping"
    return raw


MANIFEST = _load_manifest()
CASES = tuple(MANIFEST["cases"])
CASE_BY_ID = {case["id"]: case for case in CASES}


@pytest.fixture(scope="module")
def runner_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_host_runner(tmp_path_factory.mktemp("operator_control_host"))


def test_manifest_and_matrix_cases_match_one_to_one() -> None:
    assert MANIFEST["contract"] == "operator_control"
    assert MANIFEST["version"] == 1
    assert MANIFEST["source"] == "docs/specs/cnc_sender_operator_control.md"
    assert MANIFEST["pause_wire_bytes_hex"] == "21"
    assert MANIFEST["resume_wire_bytes_hex"] == "7e"
    assert tuple(MANIFEST["states"]) == EXPECTED_STATES
    assert len(CASES) == len(CASE_BY_ID) == len(EXPECTED_CASE_IDS)
    assert set(CASE_BY_ID) == set(EXPECTED_CASE_IDS)
    expected_pairs = {
        (command, state)
        for command in ("pause", "resume", "soft_stop")
        for state in EXPECTED_STATES
    }
    actual_pairs = set()
    for case in CASES:
        assert set(case) == EXPECTED_KEYS, f"manifest row has wrong keys: {case}"
        actual_pairs.add((case["command"], case["state"]))
    assert actual_pairs == expected_pairs
    assert len(CASES) == len(expected_pairs) == 27


class Harness:
    """One fresh real-firmware process and real Session with a temporary journal."""

    def __init__(self, binary: Path, journal_path: Path) -> None:
        self.transport = HostFirmwareTransport(binary)
        try:
            self.transport.wait_boot()
            self.session = Session(
                journal_path,
                repo_root=REPO_ROOT,
                transport_factory=self._transport_factory,
                timeout=10.0,
            )
            self.session.open(port="host")
        except Exception:
            self.transport.close()
            raise

    def _transport_factory(self, _port: str, _baud: int) -> HostFirmwareTransport:
        return self.transport

    def close(self) -> None:
        try:
            self.session.close()
        finally:
            self.transport.close()

    def take_output(self) -> str:
        return self.transport.take_output().decode("utf-8", errors="replace")


def _advance_until(
    harness: Harness,
    predicate: Any,
    *,
    max_ticks: int = 20000,
    batch: int = 1,
    what: str = "state",
) -> FirmwareState:
    try:
        return harness.transport.wait_for(
            predicate,
            max_ticks=max_ticks,
            batch=batch,
        )
    except TransportError as exc:
        raise AssertionError(f"timed out waiting for {what}: {exc}") from exc


def _setup_idle(harness: Harness) -> FirmwareState:
    state = harness.transport.state()
    assert state.idle and not state.alarm
    return state


def _setup_cycle(harness: Harness) -> FirmwareState:
    harness.session.command("M3 S6000", subsystem="test")
    harness.session.command("G1 X100 F60", subsystem="test")
    state = _advance_until(
        harness,
        lambda st: st.cycle and not st.alarm and st.blocks > 0,
        what="cycle",
    )
    assert state.pwm == 1
    return state


def _setup_cycle_line_pending(harness: Harness) -> FirmwareState:
    _setup_cycle(harness)
    harness.session.command("G91", subsystem="test")
    state = harness.transport.state()
    while state.blocks < 15:
        harness.session.command("G1 X10 F60", subsystem="test")
        state = harness.transport.state()
        assert not state.alarm, "motion refused before planner filled"
    harness.session.send_unacked("G1 X10 F60", subsystem="test")
    state = harness.transport.advance(2)
    assert state.cycle and state.blocks >= 15 and not state.alarm
    return state


def _setup_hold(harness: Harness) -> FirmwareState:
    _setup_cycle(harness)
    harness.session.realtime(b"!")
    return _advance_until(
        harness,
        lambda st: st.hold and st.hold_complete and not st.alarm,
        what="hold_suspend",
    )


def _setup_hold_suspend(harness: Harness) -> FirmwareState:
    state = _setup_hold(harness)
    state = harness.transport.advance(1)
    assert state.hold and state.hold_complete and not state.alarm
    return state


def _setup_homing(harness: Harness) -> FirmwareState:
    harness.session.command("$22=1", subsystem="test")
    harness.session.send_unacked("$H", subsystem="test")
    return _advance_until(
        harness,
        lambda st: st.homing and st.z > 0 and not st.alarm,
        what="homing",
    )


def _setup_jog(harness: Harness) -> FirmwareState:
    harness.session.command("M3 S6000", subsystem="test")
    harness.session.command("$J=G91 X100 F500", subsystem="test")
    return _advance_until(
        harness,
        lambda st: st.jog and not st.alarm,
        what="jog",
    )


def _setup_probe(harness: Harness) -> FirmwareState:
    harness.session.command("M3 S6000", subsystem="test")
    harness.session.send_unacked("G38.2 Z-10 F20", subsystem="test")
    return _advance_until(
        harness,
        lambda st: st.cycle and st.probe_cycle and st.blocks > 0 and not st.alarm,
        what="probe",
    )


def _setup_alarm(harness: Harness) -> FirmwareState:
    harness.session.send_unacked("G38.2 Z-1 F500", subsystem="test")
    return _advance_until(
        harness,
        lambda st: st.alarm,
        max_ticks=10000,
        batch=100,
        what="alarm",
    )


STATE_SETUP = {
    "idle": _setup_idle,
    "cycle": _setup_cycle,
    "cycle_line_pending": _setup_cycle_line_pending,
    "hold": _setup_hold,
    "hold_suspend": _setup_hold_suspend,
    "homing": _setup_homing,
    "jog": _setup_jog,
    "probe": _setup_probe,
    "alarm": _setup_alarm,
}


def _advance_some(harness: Harness, ticks: int = 40) -> FirmwareState:
    return harness.transport.advance(ticks)


def _assert_no_reset_output(harness: Harness, *, allow_alarm: bool = False) -> None:
    output = harness.take_output()
    assert "Grbl 1.1f" not in output, f"unexpected reset banner in {output!r}"
    if not allow_alarm:
        assert "ALARM:" not in output, f"unexpected alarm in {output!r}"


def _assert_idle_unchanged(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_some(harness)
    assert final.idle and final.suspend == 0 and not final.alarm
    assert final.position == setup.position
    _assert_no_reset_output(harness)
    report = harness.session.poll_status_report()
    assert report.state == "Idle"


def _assert_hold_suspend(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_until(
        harness,
        lambda st: st.hold and st.hold_complete and not st.alarm,
        what="hold_suspend after pause",
    )
    assert final.suspend == 1
    assert final.position != (0, 0, 0)
    if setup.x > 0:
        assert final.x >= setup.x
    _assert_no_reset_output(harness)


def _assert_hold_suspend_idempotent(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_some(harness)
    assert final.hold and final.hold_complete and not final.alarm
    assert final.suspend == 1
    assert final.position == setup.position
    _assert_no_reset_output(harness)


def _assert_homing_safe(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_some(harness)
    assert final.homing and not final.alarm and final.suspend == 0
    assert final.z >= setup.z
    assert final.z > 0


def _assert_jog_hold_suspend(harness: Harness, setup: FirmwareState) -> None:
    saw_cancel = False
    final = harness.transport.state()
    for _ in range(5000):
        final = harness.transport.advance(1)
        if final.jog and final.suspend & JOG_CANCEL:
            saw_cancel = True
        if final.idle:
            break
    assert saw_cancel, "pause during jog did not enter suspend jog-cancel"
    assert final.idle and final.suspend == 0 and not final.alarm
    assert final.blocks == 0
    assert final.x >= setup.x
    _assert_no_reset_output(harness)


def _assert_probe_hold_suspend(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_until(
        harness,
        lambda st: st.hold and st.hold_complete and not st.alarm,
        what="probe hold_suspend",
    )
    assert final.probe_cycle == 1
    assert final.suspend == 1
    assert final.z <= setup.z
    _assert_no_reset_output(harness)


def _assert_alarm_unchanged(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_some(harness)
    assert final.alarm and final.suspend == 0
    assert final.position == setup.position
    assert final.blocks == setup.blocks


def _assert_cycle_unchanged(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_until(
        harness,
        lambda st: st.cycle and st.x > setup.x and not st.alarm,
        max_ticks=500,
        what="cycle continuation",
    )
    assert final.suspend == 0
    _assert_no_reset_output(harness)


def _assert_cycle_resumes(harness: Harness, setup: FirmwareState) -> None:
    state = _advance_until(
        harness,
        lambda st: st.cycle and st.suspend == 0 and not st.alarm,
        what="cycle resume",
    )
    assert state.position == setup.position or state.cycle
    final = _advance_until(
        harness,
        lambda st: st.cycle and st.x > setup.x and not st.alarm,
        max_ticks=500,
        what="resumed motion",
    )
    assert final.suspend == 0
    _assert_no_reset_output(harness)


def _assert_jog_continues(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_until(
        harness,
        lambda st: st.jog and st.x > setup.x and not st.alarm,
        max_ticks=500,
        what="jog continuation",
    )
    assert final.suspend == 0
    _assert_no_reset_output(harness)


def _assert_probe_continues(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_until(
        harness,
        lambda st: st.probe_cycle and st.z < setup.z and not st.alarm,
        max_ticks=500,
        what="probe continuation",
    )
    assert final.cycle and final.probe_cycle == 1
    _assert_no_reset_output(harness)


def _assert_stopped_idle_spindle_off(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_until(
        harness,
        lambda st: st.idle and not st.alarm,
        max_ticks=5000,
        what="idle after soft stop",
    )
    assert final.state == 0 and final.suspend == 0
    assert final.pwm == 0 and final.blocks == 0
    assert final.position != (0, 0, 0)
    if setup.x > 0:
        assert final.x >= setup.x
    _assert_no_reset_output(harness)


def _assert_homing_stopped(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_until(
        harness,
        lambda st: st.idle and not st.alarm,
        max_ticks=5000,
        what="idle after homing soft stop",
    )
    assert final.suspend == 0 and final.pwm == 0 and final.blocks == 0
    assert final.z >= setup.z and final.z > 0
    _assert_no_reset_output(harness)


def _assert_probe_stopped(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_until(
        harness,
        lambda st: st.idle and not st.alarm,
        max_ticks=5000,
        what="idle after probe soft stop",
    )
    assert final.suspend == 0 and final.pwm == 0 and final.blocks == 0
    assert final.probe_cycle == 0
    assert final.z <= setup.z and final.position != (0, 0, 0)
    _assert_no_reset_output(harness)


def _assert_alarm_safe(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_some(harness)
    assert final.alarm and final.suspend == 0
    assert final.position == setup.position
    assert final.blocks == setup.blocks


def _assert_idle_safe(harness: Harness, setup: FirmwareState) -> None:
    final = _advance_some(harness)
    assert final.idle and final.suspend == 0 and not final.alarm
    assert final.position == setup.position
    assert final.blocks == 0
    _assert_no_reset_output(harness)
    report = harness.session.poll_status_report()
    assert report.state == "Idle"


ASSERTIONS = {
    "idle_unchanged": _assert_idle_unchanged,
    "hold_suspend": _assert_hold_suspend,
    "hold_suspend_idempotent": _assert_hold_suspend_idempotent,
    "homing_safe": _assert_homing_safe,
    "jog_hold_suspend": _assert_jog_hold_suspend,
    "probe_hold_suspend": _assert_probe_hold_suspend,
    "alarm_unchanged": _assert_alarm_unchanged,
    "cycle_unchanged": _assert_cycle_unchanged,
    "cycle_resumes": _assert_cycle_resumes,
    "jog_continues": _assert_jog_continues,
    "probe_continues": _assert_probe_continues,
    "idle_safe": _assert_idle_safe,
    "stopped_idle_spindle_off": _assert_stopped_idle_spindle_off,
    "homing_stopped_idle_no_alarm": _assert_homing_stopped,
    "probe_stopped_idle_no_alarm": _assert_probe_stopped,
    "alarm_safe": _assert_alarm_safe,
}


@pytest.mark.parametrize("case_id", EXPECTED_CASE_IDS)
def test_operator_control_case(
    runner_binary: Path,
    tmp_path: Path,
    case_id: str,
) -> None:
    case = CASE_BY_ID[case_id]
    harness = Harness(runner_binary, tmp_path / f"{case_id}.jsonl")
    try:
        setup = STATE_SETUP[case["state"]](harness)
        command = case["command"]
        pause_byte = bytes.fromhex(MANIFEST["pause_wire_bytes_hex"])
        resume_byte = bytes.fromhex(MANIFEST["resume_wire_bytes_hex"])
        if command == "pause":
            # OC-6: a Pause press while not running dispatches nothing.
            if case["state"] != "idle":
                harness.session.realtime(pause_byte)
        elif command == "resume":
            harness.session.realtime(resume_byte)
        elif command == "soft_stop":
            harness.session.soft_stop()
        else:
            raise AssertionError(f"unknown manifest command: {command}")
        ASSERTIONS[case["expect"]](harness, setup)
        sys.stdout.write(
            "OPERATOR_CONTROL_CASE "
            + json.dumps(
                {
                    "command": command,
                    "expect": case["expect"],
                    "id": case_id,
                    "result": "pass",
                    "state": case["state"],
                },
                sort_keys=True,
            )
            + "\n"
        )
    finally:
        harness.close()
