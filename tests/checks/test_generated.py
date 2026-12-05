from __future__ import annotations

import subprocess
from pathlib import Path

from scripts.checks.generated import check_paths


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)


def test_rejects_force_added_ignored_file(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text("generated/\n", encoding="utf-8")
    target = tmp_path / "generated" / "out.gbr"
    target.parent.mkdir()
    target.write_text("x", encoding="utf-8")
    _git(tmp_path, "add", "-f", "generated/out.gbr")

    findings = check_paths(["generated/out.gbr"], tmp_path)
    assert findings
    assert findings[0].rule == "ARCH-002"


def test_accepts_tracked_source(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / ".gitignore").write_text("generated/\n", encoding="utf-8")
    source = tmp_path / "source.py"
    source.write_text("x = 1\n", encoding="utf-8")
    _git(tmp_path, "add", "source.py")

    assert check_paths(["source.py"], tmp_path) == []
