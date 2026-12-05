from __future__ import annotations

from scripts.checks.gate import classify, in_scope, is_shell


def test_scope() -> None:
    assert in_scope("harness/x.py")
    assert in_scope("scripts/checks/run.sh")
    assert in_scope("pyproject.toml")
    assert not in_scope("README.md")
    assert not in_scope("boards/ph_orp/board.yaml")


def test_shell_detection() -> None:
    assert is_shell("scripts/git-hooks/pre-commit")
    assert is_shell("scripts/provision/dev_pc/toolchain.sh")


def test_classify() -> None:
    layout = classify(["harness/a.py", "scripts/checks/run.sh", "lib/m.yaml", "opencode.json"])
    assert layout.python == ("harness/a.py",)
    assert layout.shell == ("scripts/checks/run.sh",)
    assert layout.harness == ("harness/a.py", "lib/m.yaml")
    assert layout.harness_python == ("harness/a.py",)
    assert layout.data == ("lib/m.yaml", "opencode.json")
