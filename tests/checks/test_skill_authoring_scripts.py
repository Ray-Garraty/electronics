from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

SCRIPTS = (
    Path(__file__).resolve().parents[2] / ".opencode" / "skills" / "skill-authoring" / "scripts"
)


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("skill_tool", SCRIPTS / "skill_tool.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["skill_tool"] = module
    spec.loader.exec_module(module)
    return module


skill_tool = _load()


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / ".opencode" / "skills").mkdir(parents=True)
    (root / "AGENTS.md").write_text(
        "# Repo\n\n## Skills\n\n- `existing` (`.opencode/skills/existing/SKILL.md`): x\n\n"
        "This list mirrors `.opencode/skills/`; REF-001 checks it.\n",
        encoding="utf-8",
    )
    existing = root / ".opencode" / "skills" / "existing" / "SKILL.md"
    existing.parent.mkdir(parents=True)
    existing.write_text(
        "---\nname: existing\ndescription: >\n  Existing skill.\n---\n\n# Existing\n",
        encoding="utf-8",
    )
    return root


def test_new_scaffolds_valid_skill_and_registers_agents(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    assert (
        skill_tool.main(
            ["--root", str(root), "new", "sample-skill", "--description", "Does things: safely."]
        )
        == 0
    )
    skill = root / ".opencode" / "skills" / "sample-skill" / "SKILL.md"
    assert skill.is_file()
    assert "name: sample-skill" in skill.read_text(encoding="utf-8")
    assert "description: >" in skill.read_text(encoding="utf-8")
    agents = (root / "AGENTS.md").read_text(encoding="utf-8")
    assert ".opencode/skills/sample-skill/SKILL.md" in agents


def test_new_rejects_bad_name_and_existing(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    assert skill_tool.main(["--root", str(root), "new", "Bad_Name", "--description", "x"]) == 2
    assert skill_tool.main(["--root", str(root), "new", "existing", "--description", "x"]) == 2


def test_check_flags_invalid_frontmatter(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    skill = root / ".opencode" / "skills" / "existing" / "SKILL.md"
    skill.write_text("---\nname: existing\ndescription: A: b\n---\n", encoding="utf-8")
    assert skill_tool.main(["--root", str(root), "check"]) == 1


def test_check_passes_on_generated(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    assert (
        skill_tool.main(
            ["--root", str(root), "new", "sample-skill", "--description", "Does things."]
        )
        == 0
    )
    assert skill_tool.main(["--root", str(root), "check"]) == 0
