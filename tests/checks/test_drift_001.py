from __future__ import annotations

import subprocess
from pathlib import Path

from harness.gates.gitignore import RULE, check_gitignore

REPO_ROOT = Path(__file__).parents[2]
GITIGNORE = REPO_ROOT / ".gitignore"
NEGATIVE = Path(__file__).parent / "fixtures" / "gitignore"


def _repo(tmp_path: Path, ignore_text: str | None = None) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    text = GITIGNORE.read_text(encoding="utf-8") if ignore_text is None else ignore_text
    (root / ".gitignore").write_text(text, encoding="utf-8")
    return root


def test_repository_gitignore_matches_classification() -> None:
    assert check_gitignore(REPO_ROOT) == []


def test_missing_generated_rule_is_reported(tmp_path: Path) -> None:
    root = _repo(tmp_path, (NEGATIVE / "missing_generated.gitignore").read_text(encoding="utf-8"))
    findings = check_gitignore(root)
    assert findings
    assert all(finding.message.startswith(f"{RULE}:") for finding in findings)
    assert any("generated artifact must be ignored" in finding.message for finding in findings)


def test_committed_artifact_must_not_be_ignored(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        (NEGATIVE / "ignores_committed.gitignore").read_text(encoding="utf-8"),
    )
    findings = check_gitignore(root)
    assert any(
        finding.path == "workspace.yaml"
        and "committed artifact must not be ignored" in finding.message
        for finding in findings
    )


def test_force_added_generated_artifact_is_rejected(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    generated = root / "boards" / "synthetic" / "design" / "netlist.net"
    generated.parent.mkdir(parents=True)
    generated.write_text("generated\n", encoding="utf-8")
    subprocess.run(["git", "add", "-f", str(generated)], cwd=root, check=True)
    findings = check_gitignore(root)
    assert any(
        finding.path == "boards/synthetic/design/netlist.net"
        and "git rm --cached" in finding.message
        for finding in findings
    )
