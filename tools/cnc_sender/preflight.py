"""Fail-closed preflight checks for probe and motion actions.

Every check reads the projected machine state; no check moves the machine or
invents a missing value. The active variant refreshes one status report through
the single session owner, so the query is recorded in the same event journal as
the rest of the session.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol, cast

from tools.cnc_sender.profiles import profile_event_payload
from tools.cnc_sender.state import BASELINE_COMMANDS, MachineState, parse_work_coordinates

REQUIRED_BASELINE = BASELINE_COMMANDS
_REQUIRED_SETTINGS: Mapping[int, tuple[int | None, int | None]] = {
    6: (0, 1),
    10: (0, 255),
    20: (0, 1),
    22: (0, 1),
    130: (1, None),
    131: (1, None),
    132: (1, None),
}


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class PreflightReport:
    checks: tuple[CheckResult, ...]

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    @property
    def failed(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if not check.ok)


class PreflightSession(Protocol):
    def command(
        self,
        text: str,
        *,
        actor: str | None = None,
        subsystem: str = "stream",
        metadata: Mapping[str, object] | None = None,
    ) -> tuple[str, ...]: ...

    def record(
        self,
        event_type: str,
        *,
        subsystem: str,
        payload: Mapping[str, object],
        actor: str | None = None,
        corr_id: str | None = None,
    ) -> None: ...

    @property
    def machine(self) -> MachineState: ...


def _int_setting(machine: MachineState, key: int) -> int | None:
    value = machine.settings.values.get(key)
    if value is None or not float(value).is_integer():
        return None
    return int(value)


def _connection(machine: MachineState) -> CheckResult:
    ok = machine.known and not machine.gap_pending
    if not machine.known:
        detail = "machine state is Unknown; reconnect or re-baseline first"
    elif machine.gap_pending:
        detail = "a transport gap is not followed by a complete baseline"
    else:
        detail = f"state is {machine.state}"
    return CheckResult("connection", ok, detail)


def _baseline(machine: MachineState) -> CheckResult:
    missing = sorted(REQUIRED_BASELINE - set(machine.baseline))
    ok = not missing and not machine.gap_pending
    if missing:
        detail = "missing baseline: " + ", ".join(missing)
    elif machine.gap_pending:
        detail = "baseline was cleared by a gap and has not been restored"
    else:
        detail = "session baseline is complete"
    return CheckResult("baseline", ok, detail)


def _finite_triplet(value: tuple[float, ...] | None) -> bool:
    return (
        value is not None
        and len(value) >= 3
        and all(math.isfinite(float(item)) for item in value[:3])
    )


def _position(machine: MachineState) -> CheckResult:
    if machine.position is None:
        return CheckResult("position", False, "position is missing from status reports")
    if not _finite_triplet(machine.position):
        return CheckResult("position", False, "position is non-finite or incomplete")
    return CheckResult(
        "position", True, f"position is {[float(item) for item in machine.position[:3]]}"
    )


def _wco(machine: MachineState) -> CheckResult:
    if machine.wco is None:
        return CheckResult("wco", False, "WCO is missing from status reports")
    if not _finite_triplet(machine.wco):
        return CheckResult("wco", False, "WCO is non-finite or incomplete")
    return CheckResult("wco", True, f"WCO is {[float(item) for item in machine.wco[:3]]}")


def _g54(machine: MachineState) -> CheckResult:
    coordinates = parse_work_coordinates(machine.baseline.get("$#", ()))
    if coordinates is None:
        return CheckResult("g54", False, "$# did not report the G54 offset")
    if not _finite_triplet(coordinates):
        return CheckResult("g54", False, "G54 offset is non-finite")
    return CheckResult("g54", True, f"G54 offset is {list(coordinates)}")


def _idle(machine: MachineState) -> CheckResult:
    ok = machine.state == "Idle"
    return CheckResult("idle", ok, f"state is {machine.state}; expected Idle")


def _homing(machine: MachineState) -> CheckResult:
    homing = _int_setting(machine, 22)
    ok = homing == 1
    return CheckResult("homing", ok, f"$22 is {homing}; homing must be enabled")


def _soft_limits(machine: MachineState) -> CheckResult:
    soft = _int_setting(machine, 20)
    homing = _int_setting(machine, 22)
    if soft is None:
        return CheckResult("soft_limits", False, "$20 is missing or not numeric")
    if soft == 1 and homing != 1:
        return CheckResult("soft_limits", False, "$20=1 requires $22=1")
    detail = "$20=1 with homing enabled" if soft == 1 else "$20=0; hard limits only"
    return CheckResult("soft_limits", True, detail)


def _probe_pin(machine: MachineState) -> CheckResult:
    polarity = _int_setting(machine, 6)
    if polarity is None:
        return CheckResult("probe_pin", False, "$6 is missing or not numeric")
    if not machine.known:
        return CheckResult("probe_pin", False, "no fresh status report for Pn")
    if machine.probe_triggered:
        return CheckResult(
            "probe_pin",
            False,
            "probe is already triggered; expected the initial (inactive) state",
        )
    mode = "inverted" if polarity else "normal"
    return CheckResult("probe_pin", True, f"probe is inactive; $6={polarity} ({mode})")


def _numeric_parameters(machine: MachineState) -> CheckResult:
    missing: list[str] = []
    invalid: list[str] = []
    for key, (low, high) in _REQUIRED_SETTINGS.items():
        value = _int_setting(machine, key)
        if value is None:
            missing.append(f"${key}")
            continue
        if (low is not None and value < low) or (high is not None and value > high):
            invalid.append(f"${key}={value}")
    if missing or invalid:
        parts: list[str] = []
        if missing:
            parts.append("missing " + ", ".join(missing))
        if invalid:
            parts.append("out of range " + ", ".join(invalid))
        return CheckResult("numeric_parameters", False, "; ".join(parts))
    return CheckResult("numeric_parameters", True, "required settings are numeric and in range")


_CHECKS = (
    _connection,
    _baseline,
    _position,
    _wco,
    _g54,
    _idle,
    _homing,
    _soft_limits,
    _probe_pin,
    _numeric_parameters,
)


def evaluate(machine: MachineState) -> PreflightReport:
    return PreflightReport(tuple(check(machine) for check in _CHECKS))


def refresh(session: PreflightSession, *, actor: str = "preflight") -> MachineState:
    session.command("?", actor=actor, subsystem="preflight")
    return session.machine


def clear_alarm(session: PreflightSession, *, actor: str = "preflight") -> MachineState:
    session.command(
        "$X",
        actor=actor,
        subsystem="preflight",
        metadata={"reason": "preflight_alarm_clear"},
    )
    return refresh(session, actor=actor)


def run(session: PreflightSession, *, actor: str = "preflight") -> PreflightReport:
    try:
        machine = refresh(session, actor=actor)
        if machine.state == "Alarm":
            machine = clear_alarm(session, actor=actor)
        report = evaluate(machine)
    except Exception as exc:
        report = PreflightReport((CheckResult("connection", False, f"cannot query status: {exc}"),))
    _record(session, report, actor)
    return report


def _record(session: PreflightSession, report: PreflightReport, actor: str) -> None:
    payload: dict[str, object] = {
        "ok": report.ok,
        "checks": [
            {"name": check.name, "ok": check.ok, "detail": check.detail} for check in report.checks
        ],
    }
    hashes = getattr(session, "profile_hashes", None)
    if isinstance(hashes, Mapping):
        payload.update(profile_event_payload(cast(Mapping[str, str], hashes)))
    try:
        session.record("preflight", subsystem="preflight", payload=payload, actor=actor)
    except Exception:
        return


__all__ = [
    "REQUIRED_BASELINE",
    "CheckResult",
    "PreflightReport",
    "PreflightSession",
    "evaluate",
    "refresh",
    "run",
]
