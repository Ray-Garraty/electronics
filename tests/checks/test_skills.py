from __future__ import annotations

from pathlib import Path

from scripts.checks.skills import RULE, check_files, frontmatter_name

FIX = Path(__file__).parent / "fixtures" / "skills"
REPO = Path(__file__).resolve().parents[2]


def _skill(root: Path, directory: str, fixture: str) -> str:
    path = root / ".opencode" / "skills" / directory / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text((FIX / fixture).read_text(encoding="utf-8"), encoding="utf-8")
    return path.relative_to(root).as_posix()


def test_valid_skill_passes(tmp_path: Path) -> None:
    path = _skill(tmp_path, "sample-skill", "good_skill.md")
    assert check_files([path], tmp_path) == []


def test_invalid_yaml_frontmatter_fails(tmp_path: Path) -> None:
    path = _skill(tmp_path, "sample-skill", "bad_yaml.md")
    findings = check_files([path], tmp_path)
    assert [item.rule for item in findings] == [RULE]
    assert "not valid YAML" in findings[0].message


def test_name_must_match_directory(tmp_path: Path) -> None:
    path = _skill(tmp_path, "sample-skill", "bad_name.md")
    findings = check_files([path], tmp_path)
    assert any("must match directory" in item.message for item in findings)


def test_description_is_required(tmp_path: Path) -> None:
    path = _skill(tmp_path, "sample-skill", "bad_missing_description.md")
    findings = check_files([path], tmp_path)
    assert any("description" in item.message for item in findings)


def test_directory_without_skill_md_fails(tmp_path: Path) -> None:
    other = tmp_path / ".opencode" / "skills" / "ghost" / "notes.md"
    other.parent.mkdir(parents=True)
    other.write_text("notes\n", encoding="utf-8")
    findings = check_files([other.relative_to(tmp_path).as_posix()], tmp_path)
    assert any("has no SKILL.md" in item.message for item in findings)


def test_duplicate_paths_report_once(tmp_path: Path) -> None:
    path = _skill(tmp_path, "sample-skill", "bad_yaml.md")
    assert len(check_files([path, path], tmp_path)) == 1


def test_frontmatter_name_requires_valid_yaml(tmp_path: Path) -> None:
    good = tmp_path / "good"
    bad = tmp_path / "bad"
    good.mkdir()
    bad.mkdir()
    assert frontmatter_name(good / _skill(good, "sample-skill", "good_skill.md")) == "sample-skill"
    assert frontmatter_name(bad / _skill(bad, "sample-skill", "bad_yaml.md")) is None


def test_repository_live_skills_pass() -> None:
    files = [
        path.relative_to(REPO).as_posix()
        for path in (REPO / ".opencode" / "skills").rglob("*")
        if path.is_file()
    ]
    assert check_files(files, REPO) == []
