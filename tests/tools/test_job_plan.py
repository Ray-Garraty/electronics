from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tools.cnc_sender.job import (
    LINE_BLANK,
    LINE_CODE,
    LINE_COMMENT,
    JobPlan,
    JobPlanError,
)

REPO_ROOT = Path(__file__).parents[2]
JOBS = Path(__file__).parent / "fixtures" / "jobs"


def _plan() -> JobPlan:
    return JobPlan.from_path(JOBS / "tool_change.nc", repo_root=REPO_ROOT)


def test_plan_binds_the_original_bytes() -> None:
    path = JOBS / "tool_change.nc"
    plan = _plan()
    assert plan.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert plan.path == path
    assert plan.prefix == "MSG,"
    assert plan.line_count == 11


def test_plan_classifies_every_line() -> None:
    plan = _plan()
    assert [line.kind for line in plan.lines] == [
        LINE_CODE,
        LINE_COMMENT,
        LINE_BLANK,
        LINE_CODE,
        LINE_COMMENT,
        LINE_CODE,
        LINE_CODE,
        LINE_CODE,
        LINE_CODE,
        LINE_COMMENT,
        LINE_CODE,
    ]


def test_only_code_lines_reach_the_wire() -> None:
    plan = _plan()
    assert [line.line_no for line in plan.wire_lines] == [1, 4, 6, 7, 8, 9, 11]
    assert all(line.kind == LINE_CODE for line in plan.wire_lines)


def test_message_text_never_reaches_the_wire_with_positive_control() -> None:
    plan = _plan()
    raw = (JOBS / "tool_change.nc").read_text(encoding="utf-8")
    assert [alert.text for alert in plan.alerts] == [
        "Change tool bit to mill diameter 0.4mm",
        "settle",
        "job done",
    ]
    for alert in plan.alerts:
        assert alert.text in raw
        assert alert.text not in plan.wire_text


def test_inline_message_is_removed_from_its_code_line() -> None:
    plan = _plan()
    line = next(line for line in plan.lines if line.line_no == 9)
    assert line.text == "G4 P0.5"
    assert line.pauses is False


def test_m0_marks_the_pause_point() -> None:
    plan = _plan()
    pauses = [line.line_no for line in plan.wire_lines if line.pauses]
    assert pauses == [6]


def test_crlf_and_lf_copies_produce_the_same_plan() -> None:
    lf = _plan()
    crlf = JobPlan.from_path(JOBS / "tool_change_crlf.nc", repo_root=REPO_ROOT)
    assert crlf.lines == lf.lines
    assert crlf.alerts == lf.alerts
    assert crlf.wire_text == lf.wire_text
    assert crlf.sha256 != lf.sha256


def test_invalid_utf8_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.nc"
    path.write_bytes(b"G0 X0 \xff\n")
    with pytest.raises(JobPlanError, match="UTF-8"):
        JobPlan.from_path(path, repo_root=REPO_ROOT)


def test_nul_byte_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "nul.nc"
    path.write_bytes(b"G0 X0\x00\n")
    with pytest.raises(JobPlanError, match="NUL"):
        JobPlan.from_path(path, repo_root=REPO_ROOT)


def test_semicolon_and_parenthesis_comments_classify_without_phantom_m0(
    tmp_path: Path,
) -> None:
    path = tmp_path / "comments.nc"
    path.write_text(
        "G21 G90\n"
        "; M0\n"
        "(M0)\n"
        "G1 X1 F100 ; M0 (MSG, hidden)\n"
        "; (MSG, hidden)\n"
        "G4 P0.5 (MSG, settle) ; trailing\n"
        "M0 ; real pause\n"
        "G0 X0 (MSG, move) ; comment\n"
        "G1 X20 Y0 (cut) ; trailing\n",
        encoding="utf-8",
    )
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    assert [(line.line_no, line.kind, line.text, line.pauses) for line in plan.lines] == [
        (1, LINE_CODE, "G21 G90", False),
        (2, LINE_COMMENT, "", False),
        (3, LINE_COMMENT, "", False),
        (4, LINE_CODE, "G1 X1 F100", False),
        (5, LINE_COMMENT, "", False),
        (6, LINE_CODE, "G4 P0.5", False),
        (7, LINE_CODE, "M0", True),
        (8, LINE_CODE, "G0 X0", False),
        (9, LINE_CODE, "G1 X20 Y0 (cut)", False),
    ]
    assert [alert.text for alert in plan.alerts] == ["settle", "move"]
    assert [line.line_no for line in plan.wire_lines if line.pauses] == [7]
    assert plan.wire_text == ("G21 G90\nG1 X1 F100\nG4 P0.5\nM0\nG0 X0\nG1 X20 Y0 (cut)")
    assert ";" not in plan.wire_text
    assert "MSG" not in plan.wire_text
    assert "M0 ; real pause" not in plan.wire_text


def test_valid_code_line_without_comments_is_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "plain.nc"
    path.write_text("G1 X12.5 Y-3.25 F250\n", encoding="utf-8")
    plan = JobPlan.from_path(path, repo_root=REPO_ROOT)
    assert len(plan.wire_lines) == 1
    assert plan.wire_lines[0].text == "G1 X12.5 Y-3.25 F250"
    assert plan.alerts == ()
