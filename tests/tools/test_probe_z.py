from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.probe import ProbeError, probe_z
from tools.cnc_sender.probe_config import ProbeConfig, load_probe_config
from tools.cnc_sender.session import Session

REPO_ROOT = Path(__file__).parents[2]
FIXTURE = Path(__file__).parent / "fixtures" / "probing" / "probing.yaml"
FIXED_TS = "2026-12-14T00:00:00+00:00"


def _config() -> ProbeConfig:
    return load_probe_config(FIXTURE)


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
    contact = probe_z(session, _config())
    assert contact == pytest.approx(2.0)
    lines = _lines(fake)
    probe_line = next(line for line in lines if line.startswith("G38.2"))
    assert probe_line == "G38.2 Z-1.000 F50.000"
    safe_line = "G1 Z5.000 F50.000"
    first_safe = lines.index(safe_line)
    probe_index = lines.index(probe_line)
    g92_index = lines.index("G92 Z0")
    retract = max(index for index, line in enumerate(lines) if line == safe_line)
    assert first_safe < probe_index < g92_index < retract
    assert not [line for line in lines if line.startswith("G0 Z")]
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


def test_failed_contact_leaves_no_z0_and_no_map(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)
    fake.set_probe_surface(lambda x, y: -2.0)
    with pytest.raises(ProbeError, match="ALARM:5"):
        probe_z(session, _config())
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
        probe_z(session, _config())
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
        probe_z(session, _config())
    session.release()
    assert not [event for event in read_events(journal) if event.type == "z_probe_start"]
