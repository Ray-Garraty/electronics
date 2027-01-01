from __future__ import annotations

from pathlib import Path

from scripts.checks.references import RULE, check_document, check_files, in_scope

FIX = Path(__file__).parent / "fixtures" / "references"
REPO = Path(__file__).resolve().parents[2]


def _tree(root: Path) -> None:
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "present.md").write_text("# Present\n", encoding="utf-8")
    (root / "scripts").mkdir()
    (root / "scripts" / "tool.py").write_text("VALUE = 1\n", encoding="utf-8")
    skill = root / ".opencode" / "skills" / "sample-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        (FIX / "good_skill.md").read_text(encoding="utf-8"), encoding="utf-8"
    )


def test_scope() -> None:
    assert in_scope("AGENTS.md")
    assert in_scope("README.md")
    assert in_scope("docs/code_style.md")
    assert in_scope("docs/specs/x.md")
    assert in_scope(".opencode/skills/x/SKILL.md")
    assert not in_scope("docs/plans/019_x.md")
    assert not in_scope("docs/issues/26_12_20_x.md")
    assert not in_scope("docs/adr/0001-x.md")
    assert not in_scope("boards/b1/spec/ts.md")
    assert not in_scope("scripts/checks/references.py")


def test_good_references_pass(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _tree(root)
    text = (FIX / "good_skill.md").read_text(encoding="utf-8")
    assert check_document(".opencode/skills/sample-skill/SKILL.md", text, root) == []


def test_missing_path_and_skill_fail(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _tree(root)
    text = (FIX / "bad_missing_path.md").read_text(encoding="utf-8")
    findings = check_document("README.md", text, root)
    messages = [item.message for item in findings]
    assert any("docs/missing.md" in message for message in messages)
    assert any(".opencode/skills/ghost/SKILL.md" in message for message in messages)
    assert {item.rule for item in findings} == {RULE}


def test_markdown_links_are_checked(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _tree(root)
    findings = check_document("README.md", "See [docs](docs/absent.md).\n", root)
    assert [item.rule for item in findings] == [RULE]


def test_skill_frontmatter_name_must_match_directory(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _tree(root)
    path = ".opencode/skills/wrong/SKILL.md"
    (root / path).parent.mkdir(parents=True)
    (root / path).write_text(
        (FIX / "bad_skill_name.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    findings = check_document(path, (root / path).read_text(encoding="utf-8"), root)
    assert any("must match directory" in item.message for item in findings)


def test_agents_skill_index_must_cover_skills(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _tree(root)
    other = root / ".opencode" / "skills" / "other-skill"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text("---\nname: other-skill\n---\n", encoding="utf-8")
    text = (FIX / "bad_agents.md").read_text(encoding="utf-8")
    findings = check_document("AGENTS.md", text, root)
    messages = [item.message for item in findings]
    assert any("skill 'sample-skill' is missing from the skill index" in m for m in messages)
    assert any("disagrees with directory" in m for m in messages)


def test_good_agents_index_passes(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / ".opencode" / "skills" / "good-review").mkdir(parents=True)
    skill = root / ".opencode" / "skills" / "good-review" / "SKILL.md"
    skill.write_text((FIX / "good_review_skill.md").read_text(encoding="utf-8"), encoding="utf-8")
    text = (FIX / "good_agents.md").read_text(encoding="utf-8")
    assert check_document("AGENTS.md", text, root) == []


def test_repository_live_documents_pass() -> None:
    names = ["AGENTS.md", "README.md"]
    names.extend(
        path.relative_to(REPO).as_posix()
        for root in (REPO / "docs", REPO / ".opencode" / "skills")
        for path in root.rglob("*.md")
        if in_scope(path.relative_to(REPO).as_posix())
    )
    assert check_files(names, REPO) == []
