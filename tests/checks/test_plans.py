from __future__ import annotations

from pathlib import Path

from scripts.checks.plans import check_naming, check_plan, discover

FIX = Path(__file__).parent / "fixtures" / "plans"
VALID = "docs/plans/024_sample.md"
ROOT = Path(__file__).resolve().parents[2]


def _lint(name: str, path: str = VALID) -> tuple[list[str], list[str]]:
    errors, advisories = check_plan(path, (FIX / name).read_text(encoding="utf-8"), ROOT)
    return [item.rule for item in errors], [item.rule for item in advisories]


def test_good_plan_passes() -> None:
    errors, _ = _lint("good_plan.md")
    assert errors == []


def test_missing_progress() -> None:
    errors, _ = _lint("bad_missing_progress.md")
    assert "PLN-002" in errors


def test_no_done_when() -> None:
    errors, _ = _lint("bad_no_done_when.md")
    assert "PLN-003" in errors


def test_duplicate_task() -> None:
    errors, _ = _lint("bad_duplicate_task.md")
    assert "PLN-004" in errors


def test_status_drift() -> None:
    errors, _ = _lint("bad_status_drift.md")
    assert "PLN-005" in errors


def test_current_task_drift() -> None:
    errors, _ = _lint("bad_current_task.md")
    assert "PLN-005" in errors


def test_line_too_long() -> None:
    errors, _ = _lint("bad_long_line.md")
    assert "PLN-006" in errors


def test_completed_must_be_archived() -> None:
    errors, _ = _lint("bad_archive_placement.md")
    assert "PLN-008" in errors


def test_completed_in_archive_is_fine() -> None:
    errors, _ = _lint("bad_archive_placement.md", "docs/plans/archive/024_sample.md")
    assert "PLN-008" not in errors


def test_short_prose_is_advisory() -> None:
    _, advisories = _lint("good_plan.md")
    assert "PLN-007" in advisories


def test_stale_reference() -> None:
    errors, _ = _lint("bad_stale_reference.md")
    assert "PLN-009" in errors


def test_forward_dependency_fails() -> None:
    errors, _ = _lint("bad_forward_dependency.md")
    assert errors.count("PLN-010") >= 2


def test_backward_dependency_and_reverse_note_pass() -> None:
    errors, _ = _lint("good_dependency_order.md")
    assert "PLN-010" not in errors


def test_missing_depends_on_fails() -> None:
    errors, _ = _lint("bad_missing_depends_on.md")
    assert "PLN-011" in errors


def test_forward_depends_on_fails() -> None:
    errors, _ = _lint("bad_forward_depends_on.md")
    assert "PLN-011" in errors


def test_unknown_depends_on_fails() -> None:
    errors, _ = _lint("bad_unknown_depends_on.md")
    assert "PLN-011" in errors


def test_good_depends_on_passes() -> None:
    for name in ("good_plan.md", "good_dependency_order.md", "pending_reference.md"):
        errors, _ = _lint(name)
        assert "PLN-011" not in errors


def test_archived_plan_depends_on_is_frozen() -> None:
    errors, _ = _lint("bad_missing_depends_on.md", "docs/plans/archive/024_sample.md")
    assert "PLN-011" not in errors


def test_pending_creation_is_not_stale() -> None:
    errors, _ = _lint("pending_reference.md")
    assert "PLN-009" not in errors


def test_naming() -> None:
    assert check_naming("docs/plans/024_sample.md") is None
    assert check_naming("docs/plans/archive/024_sample.md") is None
    assert check_naming("docs/plans/sample.md") is not None
    assert check_naming("docs/plans/nested/024_sample.md") is not None


def test_discover(tmp_path: Path) -> None:
    (tmp_path / "docs" / "plans" / "archive").mkdir(parents=True)
    (tmp_path / "docs" / "plans" / "024_a.md").write_text("", encoding="utf-8")
    (tmp_path / "docs" / "plans" / "archive" / "023_b.md").write_text("", encoding="utf-8")
    assert discover(tmp_path) == ["docs/plans/024_a.md"]
    assert discover(tmp_path, include_archive=True) == [
        "docs/plans/024_a.md",
        "docs/plans/archive/023_b.md",
    ]
