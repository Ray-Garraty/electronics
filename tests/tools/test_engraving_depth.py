from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.fake_grbl import FakeGrbl
from tools.cnc_sender.job import (
    LINE_CODE,
    EngravingDepth,
    JobLine,
    JobPlan,
    engraving_base_z_mm,
    run_job,
)
from tools.cnc_sender.session import Session

REPO_ROOT = Path(__file__).parents[2]
FIXED_TS = "2026-12-14T00:00:00+00:00"

ENGRAVING = """G21
G90
(MSG, Change tool bit to V-bit 0.1 mm, 60 deg)
G0 Z3
G0 X0 Y0
G1 F50
G1 Z-0.12
G1 F200
G1 X10 Y0
G1 X20 Y0
G0 Z3
M2
"""


def _plan(tmp_path: Path, text: str = ENGRAVING) -> JobPlan:
    path = tmp_path / "engraving.nc"
    path.write_text(text, encoding="utf-8")
    return JobPlan.from_path(path, repo_root=REPO_ROOT)


def _session(tmp_path: Path, fake: FakeGrbl | None = None) -> tuple[Session, FakeGrbl]:
    transport = fake or FakeGrbl()
    transport.set_wco((0.0, 0.0, 0.0))
    session = Session(
        tmp_path / "job.jsonl",
        repo_root=REPO_ROOT,
        transport_factory=lambda port, baud: transport,
        clock=lambda: FIXED_TS,
        timeout=1.0,
    )
    session.open("fake")
    return session, transport


def test_vbit_marker_and_deepest_negative_z_identify_the_engraving_base(
    tmp_path: Path,
) -> None:
    plan = _plan(tmp_path)
    assert engraving_base_z_mm(plan) == pytest.approx(-0.12)
    plain = _plan(tmp_path, "G21\nG90\nG1 Z-0.12\nM2\n")
    assert engraving_base_z_mm(plain) is None


def test_depth_is_thread_safe_and_bounded_by_the_profile() -> None:
    depth = EngravingDepth(-0.15, max_z_work_mm=-0.15)
    assert depth.percent == 50
    assert depth.factor() == pytest.approx(0.5)
    depth.set_percent(100)
    assert depth.factor() == pytest.approx(1.0)
    with pytest.raises(ValueError, match=r"1..100"):
        depth.set_percent(0)
    with pytest.raises(ValueError, match=r"1..100"):
        depth.set_percent(101)
    with pytest.raises(ValueError, match="max_z_work"):
        EngravingDepth(-0.16, max_z_work_mm=-0.15)
    with pytest.raises(ValueError, match="negative"):
        EngravingDepth(0.0)


def test_default_fifty_percent_scales_negative_z_and_leaves_retracts(
    tmp_path: Path,
) -> None:
    session, fake = _session(tmp_path)
    depth = EngravingDepth(-0.12, max_z_work_mm=-0.15)
    try:
        result = run_job(session, _plan(tmp_path), actor="job", depth=depth)
    finally:
        session.release()
    assert result.outcome == "completed"
    assert "G1 Z-0.06" in fake.written
    assert "G1 Z-0.12" not in fake.written
    assert "G0 Z3" in fake.written
    assert result.lines_sent == len(_plan(tmp_path).wire_lines)


class _LiveDepthFake(FakeGrbl):
    def __init__(self) -> None:
        super().__init__()
        self.depth: EngravingDepth | None = None
        self.trigger = b"G1 X10 Y0"
        self.changed = False

    def write(self, data: bytes) -> None:
        super().write(data)
        if not self.changed and self.depth is not None and self.trigger in data:
            self.changed = True
            self.depth.set_percent(75)


def test_live_change_inserts_a_z_move_with_plunge_feed_and_restores_feed(
    tmp_path: Path,
) -> None:
    fake = _LiveDepthFake()
    session, _ = _session(tmp_path, fake)
    depth = EngravingDepth(-0.12, max_z_work_mm=-0.15)
    fake.depth = depth
    try:
        result = run_job(session, _plan(tmp_path), actor="job", depth=depth)
    finally:
        session.release()
    assert result.outcome == "completed"
    assert fake.changed
    sent = fake.written
    inserted_z = sent.index("G1 Z-0.09 F50")
    restored_feed = sent.index("G1 F200", inserted_z)
    next_cut = sent.index("G1 X20 Y0", restored_feed)
    assert inserted_z < restored_feed < next_cut
    assert result.lines_sent == len(_plan(tmp_path).wire_lines)


def test_heightmap_delta_is_added_after_live_scaling_of_the_nominal_z(
    tmp_path: Path,
) -> None:
    plan = JobPlan(
        path=Path("engraving.nc"),
        sha256="0" * 64,
        prefix="MSG,",
        lines=(
            JobLine(1, LINE_CODE, "G21", False),
            JobLine(2, LINE_CODE, "G90", False),
            JobLine(3, LINE_CODE, "G1 F50", False),
            JobLine(4, LINE_CODE, "G1 Z-0.08", False, map_delta=0.02),
            JobLine(5, LINE_CODE, "M2", False),
        ),
        alerts=(),
    )
    session, fake = _session(tmp_path)
    depth = EngravingDepth(-0.12, max_z_work_mm=-0.15)
    try:
        result = run_job(session, plan, actor="job", depth=depth)
    finally:
        session.release()
    assert result.outcome == "completed"
    assert "G1 Z-0.03" in fake.written
    assert "G1 Z-0.04" not in fake.written


def _wait_until(predicate, timeout: float = 3.0) -> None:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition was not reached before the timeout")


def test_controller_tracks_and_applies_the_engraving_depth(tmp_path: Path) -> None:
    from tools.cnc_sender.gui.controller import SenderController

    fake = FakeGrbl()
    fake.set_wco((0.0, 0.0, 0.0))

    def factory(journal: Path) -> Session:
        return Session(
            journal,
            repo_root=REPO_ROOT,
            transport_factory=lambda port, baud: fake,
            clock=lambda: FIXED_TS,
            timeout=1.0,
        )

    (tmp_path / "engraving.nc").write_text(ENGRAVING, encoding="utf-8")
    controller = SenderController(REPO_ROOT, tmp_path / "gui.jsonl", session_factory=factory)
    finished: list[object] = []
    controller.on_job_finished = finished.append
    try:
        controller.connect("fake")
        _wait_until(lambda: controller.connected and not controller.worker.busy)
        session = controller._session
        assert session is not None
        session.mark_position_homed()
        controller.load_job(tmp_path / "engraving.nc")
        _wait_until(lambda: controller.current_plan is not None and not controller.worker.busy)
        depth = controller.engraving_depth
        assert depth is not None
        assert depth.percent == 50
        controller.set_engraving_depth_percent(75)
        assert depth.percent == 75
        controller.start_job()
        _wait_until(lambda: bool(finished))
        assert "G1 Z-0.09" in fake.written
        assert "G1 Z-0.06" not in fake.written
    finally:
        controller.shutdown()
