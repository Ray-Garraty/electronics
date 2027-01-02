from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.checks import gate


def _git(root: Path, *args: str) -> None:
    subprocess.run(  # test fixture: explicit git argv, shell=False
        [
            "git",
            "-c",
            "user.name=Gate Contract",
            "-c",
            "user.email=gate-contract@example.invalid",
            *args,
        ],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


def _write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _write(root, "pyproject.toml", '[tool.pyright]\ninclude = ["harness", "scripts", "tools"]\n')
    _write(root, "harness/staged.py", "VALUE = 1\n")
    _write(root, "harness/unstaged.py", "VALUE = 2\n")
    _write(root, "tests/harness/test_staged.py", "def test_ok() -> None:\n    assert True\n")
    _write(root, "tests/harness/test_unstaged.py", "def test_ok() -> None:\n    assert True\n")
    _write(
        root, "tests/checks/test_unstaged_selfcheck.py", "def test_ok() -> None:\n    assert True\n"
    )
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "base")
    return root


def _record(root: Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, list[str]]]:
    calls: list[tuple[str, list[str]]] = []

    def fake(label: str, argv: list[str], _root: Path) -> None:
        calls.append((label, list(argv)))

    monkeypatch.setattr(gate, "_run_check", fake)
    monkeypatch.setattr(gate, "_which", lambda name: name)
    monkeypatch.chdir(root)
    assert gate.main([]) == 0
    return calls


def test_staged_hook_checks_only_the_staged_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    _write(root, "harness/staged.py", "VALUE = 10\n")
    _write(
        root,
        "tests/harness/test_staged.py",
        "from harness.staged import VALUE\n\n\ndef test_value() -> None:\n    assert VALUE == 10\n",
    )
    _git(root, "add", "harness/staged.py", "tests/harness/test_staged.py")
    _write(root, "harness/unstaged.py", "BROKEN: int = 'not an int'  # type: ignore\n")
    _write(root, "tests/harness/test_unstaged.py", "def test_broken() -> None:\n    assert False\n")
    _write(
        root,
        "tests/checks/test_unstaged_selfcheck.py",
        "def test_broken_selfcheck() -> None:\n    assert False\n",
    )

    calls = _record(root, monkeypatch)
    by_label = dict(calls)

    for label, argv in calls:
        joined = " ".join(argv)
        assert "unstaged" not in joined, f"{label} received an unstaged path: {joined}"

    assert by_label["STY-003"][1:] == ["harness/staged.py"]
    assert "harness/staged.py" in by_label["STY-009"]
    assert "tests/harness/test_staged.py" in by_label["STY-009"]
    assert by_label["DRIFT-004"][-1:] == ["tests/harness/test_staged.py"]
    assert "tests/checks" not in by_label["DRIFT-004"]


def test_staged_hook_does_not_run_gate_self_tests_when_nothing_selects_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    _write(root, "harness/staged.py", "VALUE = 10\n")
    _git(root, "add", "harness/staged.py")
    _write(root, "harness/unstaged.py", "VALUE = 20\n")

    calls = _record(root, monkeypatch)
    labels = {label for label, _ in calls}
    assert "DRIFT-004" not in labels
    assert "STY-003" in labels


def test_staged_hook_checks_staged_opencode_mcp_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    _write(
        root,
        "opencode.json",
        '{"mcp": {"x": {"type": "local", "command": ["/nonexistent/bin/x"]}}}',
    )
    _git(root, "add", "opencode.json")

    calls = _record(root, monkeypatch)
    args = dict(calls)["CFG-006"]
    assert args[-1] == "opencode.json"


def test_staged_hook_lints_only_staged_issue_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path)
    issue = "docs/issues/26_12_20_bad_issue.md"
    unstaged = "docs/issues/26_12_20_unstaged_issue.md"
    _write(root, issue, "---\ntype: Known Issue\n---\n")
    _write(root, unstaged, "---\ntype: Known Issue\n---\n")
    _git(root, "add", issue)

    calls = _record(root, monkeypatch)
    args = dict(calls)["ISS-001/ISS-008"]
    assert issue in args
    assert unstaged not in args
