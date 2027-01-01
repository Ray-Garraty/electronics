from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from tools.cnc_sender import probe as probe_module
from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.limits_config import LimitsConfig, load_limits_config
from tools.cnc_sender.probe import ProbeError, probe_z
from tools.cnc_sender.probe_config import (
    ProbeConfig,
    ProbeConfigError,
    load_probe_config,
)
from tools.cnc_sender.protocol import StatusReport
from tools.cnc_sender.session import Session

REPO_ROOT = Path(__file__).parents[2]
FIXTURE = Path(__file__).parent / "fixtures" / "probing" / "probing.yaml"
LIMITS = REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml"
FIXED_TS = "2026-12-14T00:00:00+00:00"


def _config() -> ProbeConfig:
    return load_probe_config(FIXTURE)


def _limits() -> LimitsConfig:
    return load_limits_config(LIMITS)


def _has_xy(line: str) -> bool:
    return any(token[:1].upper() in {"X", "Y"} for token in line.split() if token[:1].isalpha())


def _open(tmp_path: Path, name: str = "probe_z") -> tuple[Session, Path, FakeGrbl]:
    fake = FakeGrbl()
    journal = tmp_path / f"{name}.jsonl"
    session = Session(
        journal,
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: fake,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    return session, journal, fake


def _lines(fake: FakeGrbl) -> list[str]:
    return [line for line in fake.written if line != "?"]


def test_successful_probe_sets_temporary_z0_and_retracts(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)
    fake.set_probe_surface(lambda x, y: 2.0)
    session.command("G0 Z4.000", actor="test", subsystem="motion")
    before = len(fake.written)
    contact = probe_z(session, _config(), limits=_limits())
    assert contact == pytest.approx(2.0)
    lines = [line for line in fake.written[before:] if line != "?"]
    probe_line = next(line for line in lines if line.startswith("G38.2"))
    assert probe_line == "G38.2 Z-1.000 F20.000"
    assert fake.written.count("$P=1") == 1
    assert fake.written.count("$P=0") == 1
    assert not [line for line in lines if _has_xy(line)]
    probe_index = lines.index(probe_line)
    g92_index = lines.index("G92 Z0")
    retract = lines.index("G0 Z5.000")
    assert probe_index < g92_index < retract
    assert lines.count("G0 Z5.000") == 1
    assert not [line for line in lines[:probe_index] if line.startswith(("G0", "G1"))]
    assert not [line for line in lines if line.startswith("G1 Z")]
    assert "[G92:0.000,0.000,2.000]" in session.machine.baseline["$#"]
    session.release()
    events = list(read_events(journal))
    types = [event.type for event in events]
    assert types.count("z_probe_start") == 1
    assert types.count("z_probe_end") == 1
    assert "z_probe_fail" not in types
    end = next(event for event in events if event.type == "z_probe_end")
    assert end.payload.get("contact") == [0.0, 0.0, 2.0]
    assert end.payload.get("g92") == "[G92:0.000,0.000,2.000]"


@pytest.mark.parametrize("z", [-1.0, -2.0])
def test_probe_z_rejects_start_at_or_below_probe_depth_before_wire(
    tmp_path: Path, z: float
) -> None:
    session, journal, fake = _open(tmp_path, f"depth_{z}")
    session.command(f"G0 Z{z:.3f}", actor="test", subsystem="motion")
    before = len(fake.written)
    with pytest.raises(ProbeError, match="probe_depth_mm"):
        probe_z(session, _config(), limits=_limits())
    session.release()
    sent = [line for line in fake.written[before:] if line != "?"]
    assert not [line for line in sent if line.startswith(("G0", "G1", "G38.2", "G92", "$P="))]
    assert not [event for event in read_events(journal) if event.type == "z_probe_start"]


def test_failed_contact_leaves_no_z0_and_no_map(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)
    fake.set_probe_surface(lambda x, y: -2.0)
    with pytest.raises(ProbeError, match="ALARM:5"):
        probe_z(session, _config(), limits=_limits())
    projection = session.projection
    session.release()
    assert projection.state == "Idle"
    assert "G92 Z0" not in _lines(fake)
    assert list(tmp_path.glob("*.map")) == []
    types = [event.type for event in read_events(journal)]
    assert "z_probe_fail" in types
    assert "z_probe_end" not in types


def test_missing_probe_report_leaves_no_z0(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)
    fake.set_probe_surface(lambda x, y: 2.0)
    fake.suppress_probe_replies(True)
    with pytest.raises(ProbeError, match=r"\[PRB:\]"):
        probe_z(session, _config(), limits=_limits())
    session.release()
    assert "G92 Z0" not in _lines(fake)
    assert list(tmp_path.glob("*.map")) == []
    types = [event.type for event in read_events(journal)]
    assert "z_probe_fail" in types
    assert "z_probe_end" not in types


def test_probe_z_rejects_a_non_idle_machine(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)
    fake.set_state("Hold")
    with pytest.raises(ProbeError, match="Idle"):
        probe_z(session, _config(), limits=_limits())
    session.release()
    assert not [event for event in read_events(journal) if event.type == "z_probe_start"]


def test_single_probe_holds_lock_through_retract_and_has_zero_xy_wire(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path, "lock_single")
    fake.set_probe_surface(lambda x, y: 2.0)
    probe_z(session, _config(), limits=_limits())
    session.release()

    written = [line for line in fake.written if line != "?"]
    assert not [line for line in written if _has_xy(line)]
    assert fake.xy_steps == []
    assert fake.refused_xy_lines == []
    acquire = written.index("$P=1")
    release = written.index("$P=0")
    first_motion = next(
        index for index, line in enumerate(written) if line.startswith(("G1 Z", "G38.2"))
    )
    last_retract = max(index for index, line in enumerate(written) if line == "G0 Z5.000")
    assert acquire < first_motion
    assert last_retract < release
    locked = False
    for line in fake.written:
        if line == "$P=1":
            locked = True
        elif line == "$P=0":
            locked = False
        elif locked and line != "?":
            assert line == "$P=1" or line.startswith(("G0 Z", "G38.2 Z", "G92 Z")) or line == "$#"

    events = list(read_events(journal))
    telemetry = [event for event in events if event.type == "probe_telemetry"]
    assert telemetry
    stamps = [float(event.payload["monotonic_s"]) for event in telemetry]
    assert all(stamps[i] <= stamps[i + 1] for i in range(len(stamps) - 1))
    end = next(event for event in events if event.type == "z_probe_end")
    assert end.payload["telemetry_count"] == len(telemetry)
    assert end.payload["last_inactive_seq"] < end.payload["first_activated_seq"]
    assert end.payload["first_activated_seq"] <= end.payload["stop_seq"]


def test_probe_z_feed_above_cap_is_rejected_before_wire(tmp_path: Path) -> None:
    session, _journal, fake = _open(tmp_path, "feed_cap")
    config = replace(_config(), probe_feed_mm_min=21.0)
    before = len(fake.written)
    with pytest.raises(ProbeConfigError, match="max_probe_feed_z_mm_min"):
        probe_z(session, config, limits=_limits())
    session.release()
    assert len(fake.written) == before
    assert "$P=1" not in fake.written
    assert "G92 Z0" not in fake.written


def test_probe_z_rejects_an_active_probe_pin_before_any_motion(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path, "active_pin")
    fake.set_pins("P")
    before = len(fake.written)
    with pytest.raises(ProbeError, match="probe pin"):
        probe_z(session, _config(), limits=_limits())
    session.release()
    assert not [
        line for line in fake.written[before:] if line.startswith(("G0", "G1", "G38.2", "$P="))
    ]
    assert not [event for event in read_events(journal) if event.type == "z_probe_start"]


def test_probe_z_guard_aborts_with_no_g92_no_x_unlock_and_no_retry(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path, "guard_z")
    fake.set_probe_surface(lambda x, y: 2.0)
    fake.emit_probe_guard_next("blocked", on="G38.2")
    with pytest.raises(ProbeError, match="guard"):
        probe_z(session, _config(), limits=_limits())
    projection = session.projection
    session.release()
    assert projection.state == "Idle"
    assert "G92 Z0" not in fake.written
    assert "$X" not in fake.written
    assert sum(1 for line in fake.written if line.startswith("G38.2")) == 1
    assert fake.probe_lock is False
    events = list(read_events(journal))
    types = [event.type for event in events]
    assert "z_probe_fail" in types
    assert "z_probe_end" not in types
    failure = next(event for event in events if event.type == "z_probe_fail")
    assert failure.payload["telemetry_count"] > 0
    assert "last_inactive_seq" in failure.payload
    assert "first_activated_seq" in failure.payload
    assert "stop_seq" in failure.payload


def _idle_status(z: float, *, wco: tuple[float, ...] | None = None) -> StatusReport:
    return StatusReport(
        raw=f"<Idle|MPos:0.000,0.000,{z:.3f}>",
        state="Idle",
        substate=None,
        position_kind="MPos",
        position=(0.0, 0.0, z),
        wco=wco,
        buffer=None,
        pins=frozenset(),
        overrides=None,
        feed=None,
        spindle=None,
        fields={},
    )


def test_safe_z_check_uses_work_coordinates_after_g92_contact_zero(tmp_path: Path) -> None:
    session, _journal, _fake = _open(tmp_path, "work_z")
    executor = probe_module._ProbeExecutor(
        session,
        _config(),
        _limits(),
        operation="probe-z",
        actor="probe",
        allow_xy=False,
    )
    executor._last_wco = (0.0, 0.0, -0.016)
    executor._last_status = _idle_status(4.983)
    executor.require_safe_status("probe lock release")
    executor._last_status = _idle_status(4.983, wco=(0.0, 0.0, -0.016))
    executor.require_safe_status("probe lock release")
    executor._last_status = _idle_status(4.983, wco=(0.0, 0.0, 0.0))
    with pytest.raises(ProbeError, match="safe_z_mm"):
        executor.require_safe_status("probe lock release")
    session.release()
