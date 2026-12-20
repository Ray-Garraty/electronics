from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from tools.cnc_sender.heightmap import TransformError, transform_plan
from tools.cnc_sender.job import LINE_CODE, JobLine, JobPlan
from tools.cnc_sender.mapfile import CandleMap, load_map

REPO_ROOT = Path(__file__).parents[2]
JOBS = Path(__file__).parent / "fixtures" / "jobs"
MAPS = Path(__file__).parent / "fixtures" / "maps"


def _plan() -> JobPlan:
    return JobPlan.from_path(JOBS / "heightmap_linear.nc", repo_root=REPO_ROOT)


def _map() -> CandleMap:
    return replace(
        load_map(MAPS / "candle_v3_3x2_lf.map"),
        interpolation_points_x=3,
        interpolation_points_y=2,
    )


def _plan_from(text: str) -> JobPlan:
    lines = tuple(
        JobLine(line_no=index, kind=LINE_CODE, text=raw, pauses=False)
        for index, raw in enumerate(text.splitlines(), start=1)
        if raw.strip()
    )
    return JobPlan(
        path=Path("job.nc"),
        sha256="0" * 64,
        prefix="MSG,",
        lines=lines,
        alerts=(),
    )


def test_transform_keeps_the_original_and_map_hashes() -> None:
    plan = _plan()
    heightmap = _map()
    result = transform_plan(plan, heightmap)
    assert result.original_sha256 == plan.sha256
    assert result.map_sha256 == heightmap.sha256
    assert result.plan.sha256 != plan.sha256
    assert result.original_line_count == plan.line_count
    assert result.transformed_line_count == 11
    assert result.segments == 6
    assert result.uncorrected_z_moves == 1


def test_transform_produces_hand_computed_segments() -> None:
    text = [line.text for line in transform_plan(_plan(), _map()).plan.wire_lines]
    assert text == [
        "G21",
        "G90",
        "G0 Z3",
        "G0 X0 Y0 Z3",
        "G1 F100",
        "G1 X0 Y0 Z0",
        "G1 X10 Y0 Z0.01",
        "G1 X20 Y0 Z0.02 (cut)",
        "G1 X20 Y0 Z-0.98",
        "G0 X20 Y0 Z3.02",
        "M2",
    ]


def test_feed_is_written_once_on_the_first_segment() -> None:
    plan = _plan_from("G21\nG90\nG0 Z3\nG0 X0 Y0\nG1 F100\nG1 Z0\nG1 X20 Y0 F100\n")
    segments = [
        line.text
        for line in transform_plan(plan, _map()).plan.wire_lines
        if "X10" in line.text or "X20" in line.text
    ]
    assert segments == ["G1 X10 Y0 Z0.01 F100", "G1 X20 Y0 Z0.02"]


def test_modal_motion_needs_no_repeated_g_word() -> None:
    plan = _plan_from("G21\nG90\nG0 Z3\nG0 X0 Y0\nG1 F100\nG1 Z0\nX20 Y0\n")
    text = [line.text for line in transform_plan(plan, _map()).plan.wire_lines]
    assert text[-2:] == ["G1 X10 Y0 Z0.01", "G1 X20 Y0 Z0.02"]


def test_transform_is_deterministic() -> None:
    first = transform_plan(_plan(), _map())
    second = transform_plan(_plan(), _map())
    assert first.plan.lines == second.plan.lines
    assert first.plan.sha256 == second.plan.sha256
    assert first.segments == second.segments


def test_non_motion_lines_and_alerts_are_preserved() -> None:
    plan = _plan()
    result = transform_plan(plan, _map())
    assert result.plan.alerts == plan.alerts
    text = [line.text for line in result.plan.lines]
    for unchanged in ("G21", "G90", "G0 Z3", "G1 F100", "M2"):
        assert unchanged in text


@pytest.mark.parametrize(
    ("body", "match"),
    [
        ("G21\nG90\nG0 Z3\nG0 X0 Y0\nG2 X10 Y0 I5 J0\n", "G2"),
        ("G21\nG90\nG0 Z3\nG0 X0 Y0\nG3 X10 Y0 I5 J0\n", "G3"),
        ("G21\nG90\nG0 Z3\nG0 X0 Y0\nG20\n", "G20"),
        ("G21\nG90\nG0 Z3\nG0 X0 Y0\nG91\n", "G91"),
        ("G21\nG90\nG0 Z3\nG0 X0 Y0\nG53 X1\n", "G53"),
        ("G21\nG90\nG0 Z3\nG0 X0 Y0\nG92 X0\n", "G92"),
        ("G21\nG90\nG0 Z3\nG0 X0 Y0\nG43.1 Z1\n", "G43.1"),
        ("G21\nG90\nG0 Z3\nG0 X0 Y0\nG99\n", "unsupported G-code"),
        ("G21\nG90\nX0 Y0\n", "coordinate before"),
        ("G90\nG0 Z3\nG0 X0 Y0\n", "G21"),
        ("G21\nG0 Z3\nG0 X0 Y0\n", "G90"),
        ("G21\nG90\nG1 Z-1\n", "cutting Z"),
        ("G21\nG90\nG0 Z3\nG0 X0 Y0\nG1 X25 Y0\n", "outside"),
    ],
)
def test_unsupported_or_unsafe_lines_fail_closed(body: str, match: str) -> None:
    with pytest.raises(TransformError, match=match):
        transform_plan(_plan_from(body), _map())


def test_unprobed_map_fails_before_any_line() -> None:
    heightmap = replace(
        _map(),
        values=((0.0, float("nan"), 0.02), (0.005, 0.015, 0.025)),
    )
    with pytest.raises(TransformError, match="unprobed"):
        transform_plan(_plan(), heightmap)


def test_map_below_two_by_two_fails() -> None:
    heightmap = replace(_map(), grid_x=1, grid_y=1, values=((0.0,),))
    with pytest.raises(TransformError, match="2x2"):
        transform_plan(_plan(), heightmap)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"z_top": 0.024}, "envelope"),
        ({"z_bottom": 0.001}, "envelope"),
    ],
)
def test_stored_value_outside_the_envelope_is_rejected(
    overrides: dict[str, float], match: str
) -> None:
    heightmap = replace(_map(), **overrides)
    with pytest.raises(TransformError, match=match):
        transform_plan(_plan(), heightmap)


@pytest.mark.parametrize(
    ("values", "z_bottom", "z_top"),
    [
        (((0.0, 5.0, 5.0), (0.0, 5.0, 5.0)), 0.0, 5.0),
        (((0.0, -5.0, -5.0), (0.0, -5.0, -5.0)), -5.0, 0.0),
    ],
)
def test_interpolated_value_outside_the_envelope_is_rejected_without_output(
    values: tuple[tuple[float, ...], ...], z_bottom: float, z_top: float
) -> None:
    heightmap = replace(_map(), values=values, z_bottom=z_bottom, z_top=z_top)
    plan = _plan_from("G21\nG90\nG0 Z3\nG0 X0 Y0\nG1 F100\nG1 Z0\nG1 X13.5 Y0\n")
    with pytest.raises(TransformError, match="envelope"):
        transform_plan(plan, heightmap)


def test_two_runs_produce_byte_identical_derived_plan_and_metadata() -> None:
    first = transform_plan(_plan(), _map())
    second = transform_plan(_plan(), _map())
    assert first.plan.wire_text == second.plan.wire_text
    assert first.plan.sha256 == second.plan.sha256
    assert first.original_sha256 == second.original_sha256 == _plan().sha256
    assert first.map_sha256 == second.map_sha256 == _map().sha256
