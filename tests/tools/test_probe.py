from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from tools.cnc_sender import probe as probe_module
from tools.cnc_sender.events import read_events
from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.job import JobPlan
from tools.cnc_sender.limits_config import LimitsConfig, load_limits_config
from tools.cnc_sender.mapfile import load_map
from tools.cnc_sender.probe import (
    Border,
    ProbeError,
    border_from_job,
    build_probe_plan,
    probe_z,
    run_probe,
)
from tools.cnc_sender.probe_config import (
    ProbeConfig,
    ProbeConfigError,
    load_probe_config,
)
from tools.cnc_sender.session import Session

REPO_ROOT = Path(__file__).parents[2]
FIXTURE = Path(__file__).parent / "fixtures" / "probing" / "probing.yaml"
LIMITS = REPO_ROOT / "lib" / "machine" / "cnc3020" / "limits.yaml"
FIXED_TS = "2026-12-14T00:00:00+00:00"
BORDER = Border(x=0.0, y=0.0, width=20.0, height=10.0)


def _config() -> ProbeConfig:
    return load_probe_config(FIXTURE)


def _limits() -> LimitsConfig:
    return load_limits_config(LIMITS)


def _has_xy(line: str) -> bool:
    return any(token[:1].upper() in {"X", "Y"} for token in line.split() if token[:1].isalpha())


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


def test_reference_is_the_first_grid_corner_before_a_serpentine_grid() -> None:
    plan = build_probe_plan(_config(), BORDER)
    assert plan.reference.kind == "reference"
    assert plan.reference.index == 0
    assert (plan.reference.row, plan.reference.column) == (0, 0)
    assert (plan.reference.x, plan.reference.y) == (0.0, 0.0)
    ordered = [(point.row, point.column, point.x, point.y) for point in plan.points]
    assert ordered == [
        (0, 0, 0.0, 0.0),
        (0, 1, 10.0, 0.0),
        (0, 2, 20.0, 0.0),
        (1, 2, 20.0, 10.0),
        (1, 1, 10.0, 10.0),
        (1, 0, 0.0, 10.0),
    ]
    assert [point.kind for point in plan.points] == ["reference"] + ["grid"] * 5
    assert [point.index for point in plan.points] == list(range(6))


def test_probe_writes_the_expected_delta_map(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)
    fake.set_probe_surface(_surface)
    map_path = tmp_path / "heightmap.map"
    try:
        result = run_probe(
            session, build_probe_plan(_config(), BORDER), limits=_limits(), map_path=map_path
        )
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
    assert result.points_done == 6
    assert result.points_total == 6
    assert sum(1 for line in fake.written if line.startswith("G38.2")) == 6
    assert [line for line in fake.written if line.startswith("G0 Z")] == ["G0 Z5.000"] * 7
    assert not [line for line in fake.written if line.startswith("G1 Z")]
    events = list(read_events(journal))
    types = [event.type for event in events]
    assert types.count("probe_point") == 6
    assert types.count("probe_start") == 1
    assert types.count("probe_end") == 1
    assert "probe_fail" not in types
    start = next(event for event in events if event.type == "probe_start")
    end = next(event for event in events if event.type == "probe_end")
    assert start.payload["grid"] == [3, 2]
    assert end.payload["points_done"] == 6
    assert end.payload["map_sha256"] == result.sha256
    telemetry = [event for event in events if event.type == "probe_telemetry"]
    assert telemetry
    assert end.payload["telemetry_count"] == len(telemetry)
    assert end.payload["first_activated_seq"] is not None
    assert end.payload["last_inactive_seq"] is not None
    assert end.payload["stop_seq"] is not None


def test_failed_point_writes_no_map_and_emits_probe_fail(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)

    def surface(x: float, y: float) -> float:
        if (x, y) == (10.0, 10.0):
            return -2.0
        return _surface(x, y)

    fake.set_probe_surface(surface)
    map_path = tmp_path / "heightmap.map"
    with pytest.raises(ProbeError, match="ALARM:5"):
        run_probe(session, build_probe_plan(_config(), BORDER), limits=_limits(), map_path=map_path)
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
        run_probe(session, build_probe_plan(_config(), BORDER), limits=_limits(), map_path=map_path)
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


def test_missing_probe_report_aborts_without_map(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path)
    fake.set_probe_surface(_surface)
    fake.suppress_probe_replies(True)
    map_path = tmp_path / "heightmap.map"
    with pytest.raises(ProbeError, match=r"\[PRB:\]"):
        run_probe(
            session,
            build_probe_plan(_config(), BORDER),
            limits=_limits(),
            map_path=map_path,
        )
    projection = session.projection
    session.release()
    assert not map_path.exists()
    assert projection.state == "Idle"
    types = [event.type for event in read_events(journal)]
    assert "probe_fail" in types
    assert "probe_end" not in types


def test_two_runs_over_one_surface_are_byte_identical(tmp_path: Path) -> None:
    def run(name: str) -> bytes:
        session, _journal, fake = _open(tmp_path, name)
        fake.set_probe_surface(_surface)
        map_path = tmp_path / f"{name}.map"
        try:
            run_probe(
                session, build_probe_plan(_config(), BORDER), limits=_limits(), map_path=map_path
            )
        finally:
            session.release()
        return map_path.read_bytes()

    assert run("first") == run("second")


def test_a_zero_size_border_is_rejected() -> None:
    with pytest.raises(ProbeError, match="positive"):
        build_probe_plan(_config(), Border(x=0.0, y=0.0, width=0.0, height=10.0))


@pytest.mark.parametrize("value", [1, 100])
def test_retract_amount_accepts_the_integer_bounds(value: int) -> None:
    plan = build_probe_plan(_config(), BORDER, retract_mm=value)
    assert plan.retract_mm == value
    assert [step.retract_mm for step in plan.steps if step.kind == "retract"] == [value] * 6


@pytest.mark.parametrize("value", [0, 101, -1, 2.5, "2", True])
def test_retract_amount_must_be_an_integer_within_bounds(value: object) -> None:
    with pytest.raises(ProbeError, match="retract"):
        build_probe_plan(_config(), BORDER, retract_mm=value)  # type: ignore[arg-type]


def test_retract_lift_retracts_each_contact_and_keeps_xy_at_local_clearance(
    tmp_path: Path,
) -> None:
    session, journal, fake = _open(tmp_path, "retract")
    fake.set_probe_surface(_surface)
    map_path = tmp_path / "retract.map"
    try:
        result = run_probe(
            session,
            build_probe_plan(_config(), BORDER, retract_mm=2),
            limits=_limits(),
            map_path=map_path,
        )
    finally:
        session.release()
    assert result.points_done == 6
    assert [line for line in fake.written if line.startswith("G0 Z")] == [
        "G0 Z5.000",
        "G0 Z2.300",
        "G0 Z3.300",
        "G0 Z4.300",
        "G0 Z3.800",
        "G0 Z2.800",
        "G0 Z1.800",
    ]
    heightmap = load_map(map_path)
    assert heightmap.values[0] == pytest.approx((0.0, 1.0, 2.0))
    assert heightmap.values[1] == pytest.approx((-0.5, 0.5, 1.5))
    events = list(read_events(journal))
    types = [event.type for event in events]
    assert types.count("probe_end") == 1
    assert "probe_fail" not in types


def test_retract_lift_uses_work_coordinates_after_z_probe_with_active_g92(
    tmp_path: Path,
) -> None:
    session, journal, fake = _open(tmp_path, "g92_lift")
    fake.set_wco((0.0, 0.0, 0.0))
    fake.set_wco_refresh(100)
    session.command(
        "G10 L2 P1 X-114.363 Y-62.173 Z-30.730",
        actor="setup",
        subsystem="motion",
    )
    session.command("$#", actor="setup", subsystem="baseline")
    session.command("?", actor="setup", subsystem="baseline")
    fake.set_probe_surface(lambda _x, _y: -27.334)
    config = replace(_config(), grid_points_x=2, grid_points_y=2)
    map_path = tmp_path / "g92_lift.map"
    try:
        probe_z(session, _config(), limits=_limits())
        result = run_probe(
            session,
            build_probe_plan(config, BORDER, retract_mm=2),
            limits=_limits(),
            map_path=map_path,
        )
    finally:
        session.release()
    assert result.points_done == 4
    assert fake.written.count("G0 Z2.000") == 4
    events = list(read_events(journal))
    assert not [event for event in events if event.type == "probe_fail"]


def test_probe_progress_reports_every_probed_point(tmp_path: Path) -> None:
    session, _journal, fake = _open(tmp_path)
    fake.set_probe_surface(_surface)
    seen: list[tuple[int, int]] = []
    try:
        result = run_probe(
            session,
            build_probe_plan(_config(), BORDER),
            limits=_limits(),
            map_path=tmp_path / "progress.map",
            progress=lambda done, total: seen.append((done, total)),
        )
    finally:
        session.release()
    assert result.points_done == result.points_total == 6
    assert [done for done, _ in seen] == list(range(1, 7))
    assert {total for _, total in seen} == {6}
    assert seen[-1] == (6, 6)


def test_probe_point_callback_reports_grid_deltas_as_they_arrive(tmp_path: Path) -> None:
    session, _journal, fake = _open(tmp_path)
    fake.set_probe_surface(_surface)
    seen: list[tuple[int, int, float]] = []
    try:
        result = run_probe(
            session,
            build_probe_plan(_config(), BORDER),
            limits=_limits(),
            map_path=tmp_path / "points.map",
            on_point=lambda row, column, delta: seen.append((row, column, delta)),
        )
    finally:
        session.release()
    assert result.points_done == result.points_total == 6
    assert [(row, column) for row, column, _delta in seen] == [
        (0, 0),
        (0, 1),
        (0, 2),
        (1, 2),
        (1, 1),
        (1, 0),
    ]
    deltas = {(row, column): delta for row, column, delta in seen}
    assert deltas[(0, 0)] == pytest.approx(0.0)
    assert deltas[(0, 1)] == pytest.approx(1.0)
    assert deltas[(0, 2)] == pytest.approx(2.0)
    assert deltas[(1, 2)] == pytest.approx(1.5)
    assert deltas[(1, 1)] == pytest.approx(0.5)
    assert deltas[(1, 0)] == pytest.approx(-0.5)


def test_border_from_job_covers_every_move_and_the_margin(tmp_path: Path) -> None:
    jobs = Path(__file__).parent / "fixtures" / "jobs"
    plan = JobPlan.from_path(jobs / "heightmap_linear.nc", repo_root=REPO_ROOT)
    border = border_from_job(plan, 2.0)
    assert border == Border(x=-2.0, y=-2.0, width=24.0, height=4.0)


def _assert_wire_lock_safe(written: list[str]) -> tuple[int, int]:
    locked = False
    xy_lines = 0
    probe_lines = 0
    for line in written:
        stripped = line.strip()
        if stripped == "$P=1":
            locked = True
            continue
        if stripped == "$P=0":
            locked = False
            continue
        if stripped.startswith(("G0", "G1", "G38.2")) and _has_xy(stripped):
            assert not locked
            assert stripped.startswith("G0 ")
            xy_lines += 1
        if stripped.startswith("G38.2"):
            assert locked
            probe_lines += 1
        if locked and stripped != "?":
            assert (
                stripped.startswith(("G0 Z", "G1 Z", "G38.2 Z", "G92 Z", "$P=")) or stripped == "$#"
            )
    return xy_lines, probe_lines


def _assert_event_lock_preconditions(events: list[object]) -> None:
    locked_state = False
    for event in events:
        if event.type != "line_sent":
            continue
        line = str(event.payload.get("line"))
        if line == "$P=1":
            locked_state = True
        elif line == "$P=0":
            locked_state = False
        elif line.startswith(("G0", "G1", "G38.2")) and _has_xy(line):
            assert not locked_state
        elif line.startswith("G38.2"):
            assert locked_state
    for index, event in enumerate(events):
        if event.type != "line_sent":
            continue
        line = str(event.payload.get("line"))
        if not (line.startswith("G0") and _has_xy(line)):
            continue
        last_telemetry_index = max(i for i in range(index) if events[i].type == "probe_telemetry")
        telemetry = events[last_telemetry_index].payload
        assert telemetry.get("state") == "Idle"
        position = telemetry.get("position")
        assert isinstance(position, list) and abs(float(position[2]) - 5.0) <= 0.001
        assert "P" not in telemetry.get("pins", [])
        lock_events = [
            i
            for i in range(index)
            if events[i].type == "line_sent" and events[i].payload.get("line") in {"$P=1", "$P=0"}
        ]
        assert lock_events
        assert events[lock_events[-1]].payload.get("line") == "$P=0"
        assert any(events[i].payload.get("line") == "$P=1" for i in lock_events[:-1])


def test_heightmap_lock_releases_before_xy_only_after_safe_retract_and_inactive_pin(
    tmp_path: Path,
) -> None:
    session, journal, fake = _open(tmp_path, "lock_wire")
    fake.set_probe_surface(_surface)
    plan = build_probe_plan(_config(), BORDER)
    map_path = tmp_path / "heightmap.map"
    try:
        result = run_probe(session, plan, limits=_limits(), map_path=map_path)
    finally:
        session.release()

    assert map_path.is_file()
    assert result.points_done == 6
    xy_lines, probe_lines = _assert_wire_lock_safe(fake.written)
    assert xy_lines == 6
    assert probe_lines == 6
    assert fake.written.count("$P=1") == 7
    assert fake.written.count("$P=0") == 7

    events = list(read_events(journal))
    _assert_event_lock_preconditions(events)
    telemetry_events = [event for event in events if event.type == "probe_telemetry"]
    stamps = [event.payload.get("monotonic_s") for event in telemetry_events]
    assert all(float(stamps[i]) <= float(stamps[i + 1]) for i in range(len(stamps) - 1))
    end = next(event for event in events if event.type == "probe_end")
    assert end.payload["telemetry_count"] == len(telemetry_events)
    assert end.payload["last_inactive_seq"] < end.payload["first_activated_seq"]
    assert end.payload["first_activated_seq"] <= end.payload["stop_seq"]


def test_executor_rejects_xy_line_while_locked_before_wire(tmp_path: Path) -> None:
    session, _journal, fake = _open(tmp_path, "xy_locked")
    executor = probe_module._ProbeExecutor(
        session,
        _config(),
        _limits(),
        operation="test",
        actor="probe",
        allow_xy=True,
    )
    executor.acquire_lock()
    before = list(fake.written)
    with pytest.raises(ProbeError, match="refusing X/Y"):
        executor.send_motion("G0 X1 Y1", step=0, point_index=None, kind="move")
    session.release()
    assert fake.written == before
    assert fake.xy_steps == []
    assert fake.refused_xy_lines == []


def test_heightmap_feed_above_the_cap_is_rejected_before_wire(tmp_path: Path) -> None:
    session, _journal, fake = _open(tmp_path, "feed_cap")
    config = replace(_config(), probe_feed_mm_min=21.0)
    map_path = tmp_path / "heightmap.map"
    before = len(fake.written)
    with pytest.raises(ProbeConfigError, match="max_probe_feed_z_mm_min"):
        run_probe(
            session,
            build_probe_plan(config, BORDER),
            limits=_limits(),
            map_path=map_path,
        )
    session.release()
    assert len(fake.written) == before
    assert not map_path.exists()


def test_safe_z_downward_keeps_probe_feed_while_upward_retract_is_rapid(
    tmp_path: Path,
) -> None:
    session, _journal, fake = _open(tmp_path, "direction")
    fake.set_probe_surface(_surface)
    session.command("G0 Z10.000", actor="test", subsystem="motion")
    before = len(fake.written)
    config = replace(_config(), grid_points_x=2, grid_points_y=2)
    map_path = tmp_path / "direction.map"
    try:
        result = run_probe(
            session, build_probe_plan(config, BORDER), limits=_limits(), map_path=map_path
        )
    finally:
        session.release()
    assert result.points_done == 4
    new = [line for line in fake.written[before:] if line != "?"]
    first_probe = next(index for index, line in enumerate(new) if line.startswith("G38.2"))
    assert "G1 Z5.000 F20.000" in new[:first_probe]
    assert "G0 Z5.000" not in new[:first_probe]
    assert new.count("G0 Z5.000") == 4
    assert all(line.endswith("F20.000") for line in new if line.startswith("G38.2"))
    assert not [line for line in new if line.startswith("G1 Z") and "F500" in line]


def test_heightmap_after_z_probe_with_active_g92_completes_at_safe_z(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path, "g92_base")
    fake.set_wco((0.0, 0.0, 0.0))
    fake.set_wco_refresh(100)
    session.command(
        "G10 L2 P1 X-114.363 Y-62.173 Z-30.730",
        actor="setup",
        subsystem="motion",
    )
    session.command("$#", actor="setup", subsystem="baseline")
    session.command("?", actor="setup", subsystem="baseline")
    fake.set_probe_surface(lambda _x, _y: -27.334)
    config = replace(_config(), grid_points_x=2, grid_points_y=2)
    map_path = tmp_path / "g92.map"
    try:
        probe_z(session, _config(), limits=_limits())
        result = run_probe(
            session,
            build_probe_plan(config, BORDER),
            limits=_limits(),
            map_path=map_path,
        )
    finally:
        session.release()
    assert result.points_done == 4
    assert map_path.is_file()
    events = list(read_events(journal))
    assert not [event for event in events if event.type == "probe_fail"]


def test_probe_guard_aborts_heightmap_with_no_map_no_g92_no_retry(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path, "guard_map")
    fake.set_probe_surface(_surface)
    fake.emit_probe_guard_next("blocked", on="G38.2")
    map_path = tmp_path / "heightmap.map"
    with pytest.raises(ProbeError, match="guard"):
        run_probe(
            session,
            build_probe_plan(_config(), BORDER),
            limits=_limits(),
            map_path=map_path,
        )
    projection = session.projection
    session.release()
    assert not map_path.exists()
    assert not map_path.with_name(map_path.name + ".tmp").exists()
    assert "G92 Z0" not in fake.written
    assert "$X" not in fake.written
    assert sum(1 for line in fake.written if line.startswith("G38.2")) == 1
    assert projection.state == "Idle"
    events = list(read_events(journal))
    types = [event.type for event in events]
    assert "probe_fail" in types
    assert "probe_end" not in types
    failure = next(event for event in events if event.type == "probe_fail")
    assert failure.payload["telemetry_count"] > 0
    assert failure.payload["last_inactive_seq"] is not None
    assert "stop_seq" in failure.payload


def test_ok_alone_does_not_release_the_next_motion_line(tmp_path: Path) -> None:
    session, journal, fake = _open(tmp_path, "delayed")
    fake.set_probe_surface(_surface)
    fake.set_delayed_completion(3)
    config = replace(_config(), grid_points_x=2, grid_points_y=2)
    map_path = tmp_path / "delayed.map"
    before = len(fake.written)
    try:
        result = run_probe(
            session,
            build_probe_plan(config, BORDER),
            limits=_limits(),
            map_path=map_path,
        )
    finally:
        session.release()
    assert result.points_done == 4
    assert map_path.is_file()
    new = fake.written[before:]
    first_motion = next(index for index, line in enumerate(new) if line == "G0 Z5.000")
    next_motion = next(
        index
        for index, line in enumerate(new)
        if index > first_motion and line.startswith(("G0", "G1", "G38.2"))
    )
    between = new[first_motion + 1 : next_motion]
    assert between.count("?") >= 2
    events = list(read_events(journal))
    telemetry = [event for event in events if event.type == "probe_telemetry"]
    stamps = [float(event.payload["monotonic_s"]) for event in telemetry]
    assert all(stamps[i] <= stamps[i + 1] for i in range(len(stamps) - 1))
    assert stamps[-1] - stamps[0] >= 0.04
