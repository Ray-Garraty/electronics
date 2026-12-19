from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.job import JobPlan
from tools.cnc_sender.mapfile import load_map
from tools.cnc_sender.probe import (
    Border,
    ProbeError,
    border_from_job,
    build_probe_plan,
    run_probe,
)
from tools.cnc_sender.probe_config import ProbeConfig, load_probe_config
from tools.cnc_sender.session import Session

REPO_ROOT = Path(__file__).parents[2]
FIXTURE = Path(__file__).parent / "fixtures" / "probing" / "probing.yaml"
FIXED_TS = "2026-12-14T00:00:00+00:00"
BORDER = Border(x=0.0, y=0.0, width=20.0, height=10.0)


def _config() -> ProbeConfig:
    return load_probe_config(FIXTURE)


def _open(tmp_path: Path, name: str = "probe") -> tuple[Session, Path, FakeGrbl]:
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


def _surface(x: float, y: float) -> float:
    return 0.1 * x - 0.05 * y + 0.3


def test_reference_is_probed_before_a_serpentine_grid() -> None:
    plan = build_probe_plan(_config(), BORDER)
    assert plan.reference.kind == "reference"
    assert plan.reference.index == 0
    ordered = [(point.row, point.column, point.x, point.y) for point in plan.points]
    assert ordered == [
        (None, None, 0.0, 0.0),
        (0, 0, 0.0, 0.0),
        (0, 1, 10.0, 0.0),
        (0, 2, 20.0, 0.0),
        (1, 2, 20.0, 10.0),
        (1, 1, 10.0, 10.0),
        (1, 0, 0.0, 10.0),
    ]
    assert [point.index for point in plan.points] == list(range(7))


def test_probe_writes_the_expected_delta_map(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)
    fake.set_probe_surface(_surface)
    map_path = tmp_path / "heightmap.map"
    try:
        result = run_probe(session, build_probe_plan(_config(), BORDER), map_path=map_path)
    finally:
        session.release()
    heightmap = load_map(map_path)
    assert heightmap.grid_x == 3
    assert heightmap.grid_y == 2
    assert heightmap.origin_x == 0.0
    assert heightmap.origin_y == 0.0
    assert heightmap.border_width == 20.0
    assert heightmap.border_height == 10.0
    assert heightmap.values[0] == pytest.approx((0.0, 1.0, 2.0))
    assert heightmap.values[1] == pytest.approx((-0.5, 0.5, 1.5))
    assert heightmap.values[0][0] == pytest.approx(0.0)
    assert result.points_done == 7
    assert result.points_total == 7
    assert sum(1 for line in fake.written if line.startswith("G38.2")) == 7
    assert not [line for line in fake.written if line.startswith("G0 Z")]
    assert [line for line in fake.written if line.startswith("G1 Z")] == ["G1 Z5.000 F50.000"] * 8
    events = list(read_events(journal))
    types = [event.type for event in events]
    assert types.count("probe_point") == 7
    assert types.count("probe_start") == 1
    assert types.count("probe_end") == 1
    assert "probe_fail" not in types
    start = next(event for event in events if event.type == "probe_start")
    end = next(event for event in events if event.type == "probe_end")
    assert start.payload["grid"] == [3, 2]
    assert end.payload["points_done"] == 7
    assert end.payload["map_sha256"] == result.sha256


def test_failed_point_writes_no_map_and_emits_probe_fail(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)

    def surface(x: float, y: float) -> float:
        if (x, y) == (10.0, 10.0):
            return -2.0
        return _surface(x, y)

    fake.set_probe_surface(surface)
    map_path = tmp_path / "heightmap.map"
    with pytest.raises(ProbeError, match="ALARM:5"):
        run_probe(session, build_probe_plan(_config(), BORDER), map_path=map_path)
    projection = session.projection
    session.release()
    assert not map_path.exists()
    assert not map_path.with_name(map_path.name + ".tmp").exists()
    assert projection.state == "Idle"
    types = [event.type for event in read_events(journal)]
    assert "probe_fail" in types
    assert "probe_end" not in types


def test_initial_trigger_alarm_is_cleared_and_rebaselined(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)
    fake.set_probe_initial_trigger(True)
    map_path = tmp_path / "heightmap.map"
    with pytest.raises(ProbeError, match="ALARM:4"):
        run_probe(session, build_probe_plan(_config(), BORDER), map_path=map_path)
    projection = session.projection
    session.release()
    assert projection.state == "Idle"
    assert not map_path.exists()
    events = list(read_events(journal))
    assert any(event.type == "probe_fail" for event in events)
    lines = [event.payload.get("line") for event in events if event.type == "line_sent"]
    assert "$X" in lines
    fail_index = next(index for index, event in enumerate(events) if event.type == "probe_fail")
    assert any(
        event.type == "line_sent" and event.payload.get("line") == "$I"
        for event in events[fail_index:]
    )


def test_missing_probe_report_falls_back_to_parameters(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)
    fake.set_probe_surface(_surface)
    fake.suppress_probe_replies(True)
    map_path = tmp_path / "heightmap.map"
    try:
        run_probe(session, build_probe_plan(_config(), BORDER), map_path=map_path)
    finally:
        session.release()
    heightmap = load_map(map_path)
    assert heightmap.values[0] == pytest.approx((0.0, 1.0, 2.0))
    assert heightmap.values[1] == pytest.approx((-0.5, 0.5, 1.5))
    lines = [
        event.payload.get("line") for event in read_events(journal) if event.type == "line_sent"
    ]
    assert "$#" in lines


def test_two_runs_over_one_surface_are_byte_identical(tmp_path: Path) -> None:
    def run(name: str) -> bytes:
        session, _journal, fake = _open(tmp_path, name)
        fake.set_probe_surface(_surface)
        map_path = tmp_path / f"{name}.map"
        try:
            run_probe(session, build_probe_plan(_config(), BORDER), map_path=map_path)
        finally:
            session.release()
        return map_path.read_bytes()

    assert run("first") == run("second")


def test_a_zero_size_border_is_rejected() -> None:
    with pytest.raises(ProbeError, match="positive"):
        build_probe_plan(_config(), Border(x=0.0, y=0.0, width=0.0, height=10.0))


def test_probe_progress_reports_every_probed_point(tmp_path: Path) -> None:
    session, _journal, fake = _open(tmp_path)
    fake.set_probe_surface(_surface)
    seen: list[tuple[int, int]] = []
    try:
        result = run_probe(
            session,
            build_probe_plan(_config(), BORDER),
            map_path=tmp_path / "progress.map",
            progress=lambda done, total: seen.append((done, total)),
        )
    finally:
        session.release()
    assert result.points_done == result.points_total == 7
    assert [done for done, _ in seen] == list(range(1, 8))
    assert {total for _, total in seen} == {7}
    assert seen[-1] == (7, 7)


def test_border_from_job_covers_every_move_and_the_margin(tmp_path: Path) -> None:
    jobs = Path(__file__).parent / "fixtures" / "jobs"
    plan = JobPlan.from_path(jobs / "heightmap_linear.nc", repo_root=REPO_ROOT)
    border = border_from_job(plan, 2.0)
    assert border == Border(x=-2.0, y=-2.0, width=24.0, height=4.0)
