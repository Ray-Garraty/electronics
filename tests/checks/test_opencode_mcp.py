from __future__ import annotations

from pathlib import Path

from scripts.checks.opencode_mcp import RULE, check_document, check_files

FIXTURES = Path(__file__).parent / "fixtures" / "opencode_mcp"
REPO = Path(__file__).resolve().parents[2]


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_rejects_missing_mcp_command_path() -> None:
    findings = check_document("opencode.json", _read("bad_missing_command.json.txt"))
    assert [item.rule for item in findings] == [RULE]
    assert "kicad" in findings[0].message
    assert "/home/vlabe/.local/bin/kicad-mcp-pro" in findings[0].message
    assert findings[0].line > 1


def test_accepts_existing_mcp_command_path() -> None:
    assert check_document("opencode.json", _read("good_opencode.json.txt")) == []


def test_rejects_non_executable_file(tmp_path: Path) -> None:
    command = tmp_path / "tool"
    command.write_text("#!/bin/sh\n", encoding="utf-8")
    command.chmod(0o644)
    text = f'{{"mcp": {{"x": {{"type": "local", "command": ["{command}"]}}}}}}'
    findings = check_document("opencode.json", text)
    assert [item.rule for item in findings] == [RULE]


def test_resolves_relative_command_against_root(tmp_path: Path) -> None:
    command = tmp_path / "bin" / "tool"
    command.parent.mkdir()
    command.write_text("#!/bin/sh\n", encoding="utf-8")
    command.chmod(0o755)
    text = '{"mcp": {"x": {"type": "local", "command": ["./bin/tool"]}}}'
    assert check_document("opencode.json", text, tmp_path) == []
    assert check_files(["opencode.json"], tmp_path) == []


def test_bare_command_name_is_not_a_path_error() -> None:
    text = '{"mcp": {"x": {"type": "local", "command": ["tool-not-in-repo"]}}}'
    assert check_document("opencode.json", text) == []


def test_parse_error_is_left_to_cfg_001() -> None:
    assert check_document("opencode.json", "{not json") == []


def test_repository_opencode_passes() -> None:
    assert check_files(["opencode.json"], REPO) == []
