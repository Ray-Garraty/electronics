from __future__ import annotations

from pathlib import Path

from scripts.checks.issues import check_issue, check_naming, discover

FIX = Path(__file__).parent / "fixtures" / "issues"
VALID = "docs/issues/26_12_20_sample_issue.md"
ROOT = Path(__file__).resolve().parents[2]


def _lint(name: str, path: str = VALID, root: Path = ROOT) -> list[str]:
    text = (FIX / name).read_text(encoding="utf-8")
    return [item.rule for item in check_issue(path, text, root)]


def _plan(tmp_path: Path, status: str) -> Path:
    plan = tmp_path / "docs" / "plans" / "099_sample.md"
    plan.parent.mkdir(parents=True)
    plan.write_text(f"# Sample\n\n## Progress\nstatus: {status}\n", encoding="utf-8")
    return tmp_path


def test_good_issue_passes() -> None:
    assert _lint("good_issue.md") == []


def test_missing_section() -> None:
    assert "ISS-003" in _lint("bad_missing_section.md")


def test_section_order() -> None:
    assert "ISS-003" in _lint("bad_section_order.md")


def test_unknown_frontmatter_field() -> None:
    assert "ISS-002" in _lint("bad_frontmatter.md")


def test_missing_required_field() -> None:
    text = (FIX / "good_issue.md").read_text(encoding="utf-8")
    text = text.replace("tags: [gates, issues]\n", "")
    assert "ISS-002" in [item.rule for item in check_issue(VALID, text, ROOT)]


def test_title_mismatch() -> None:
    assert "ISS-004" in _lint("bad_title_mismatch.md")


def test_accepted_requires_resolved() -> None:
    assert "ISS-005" in _lint("bad_accepted_without_resolved.md")


def test_resolved_requires_accepted() -> None:
    assert "ISS-005" in _lint("bad_resolved_without_accepted.md")


def test_missing_plan_ref_fails() -> None:
    assert "ISS-006" in _lint("bad_plan_ref_missing.md")


def test_plan_ref_status_drift(tmp_path: Path) -> None:
    root = _plan(tmp_path, "in_progress")
    assert "ISS-006" in _lint("bad_plan_ref_drift.md", root=root)


def test_resolved_issue_with_completed_plan_passes(tmp_path: Path) -> None:
    root = _plan(tmp_path, "completed")
    assert "ISS-006" not in _lint("bad_plan_ref_drift.md", root=root)


def test_line_too_long() -> None:
    assert "ISS-007" in _lint("bad_long_line.md")


def test_awaiting_validation_must_be_archived() -> None:
    assert "ISS-008" in _lint("bad_awaiting_validation_not_archived.md")


def test_archived_awaiting_validation_passes() -> None:
    archived = "docs/issues/archive/26_12_20_sample_issue.md"
    assert "ISS-008" not in _lint("bad_awaiting_validation_not_archived.md", path=archived)


def test_naming() -> None:
    assert check_naming("docs/issues/26_12_20_sample_issue.md") is None
    assert check_naming("docs/issues/archive/26_12_20_sample_issue.md") is None
    assert check_naming("docs/issues/index.md") is not None
    assert check_naming("docs/issues/26_12_20_Sample.md") is not None
    assert check_naming("docs/issues/nested/26_12_20_sample.md") is not None


def test_discover(tmp_path: Path) -> None:
    (tmp_path / "docs" / "issues" / "archive").mkdir(parents=True)
    (tmp_path / "docs" / "issues" / "26_12_20_a.md").write_text("", encoding="utf-8")
    archive = tmp_path / "docs" / "issues" / "archive" / "26_12_19_b.md"
    archive.write_text("", encoding="utf-8")
    assert discover(tmp_path) == ["docs/issues/26_12_20_a.md"]
    assert discover(tmp_path, include_archive=True) == [
        "docs/issues/26_12_20_a.md",
        "docs/issues/archive/26_12_19_b.md",
    ]
