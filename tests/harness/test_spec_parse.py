from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main
from harness.stages.spec_parse import (
    SpecParseError,
    check_drift,
    parse_board,
    parse_ts,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"
TS = BOARD / "spec" / "ts.md"
PARSED = BOARD / "spec" / "parsed.json"


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _block(text: str) -> str:
    match = re.search(r"```yaml parsed-spec\n(.*?)\n```", text, re.DOTALL)
    assert match is not None
    return match.group(1)


def test_parse_board_is_deterministic_and_overwrites_stale(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    path = root / TS
    document = parse_ts(path)
    assert document["schema_version"] == 1
    (root / PARSED).write_text("stale\n", encoding="utf-8")
    first = parse_board(root / BOARD).read_bytes()
    second = parse_board(root / BOARD).read_bytes()
    assert first == second
    rendered = json.loads(first)
    assert rendered == document
    assert rendered["board_envelope_mm"] == [80, 50]


def test_missing_parsed_spec_block_fails(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    path = root / TS
    text = re.sub(r"```yaml parsed-spec\n.*?\n```\n?", "", path.read_text(), flags=re.DOTALL)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SpecParseError, match="no fenced yaml parsed-spec block"):
        parse_board(root / BOARD)


def test_duplicate_parsed_spec_block_fails(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    path = root / TS
    text = path.read_text(encoding="utf-8")
    body = _block(text)
    path.write_text(text + "\n```yaml parsed-spec\n" + body + "\n```\n", encoding="utf-8")
    with pytest.raises(SpecParseError, match="has 2 parsed-spec blocks"):
        parse_board(root / BOARD)


def test_invalid_parsed_spec_block_fails_schema(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    path = root / TS
    text = re.sub(
        r"```yaml parsed-spec\n.*?\n```",
        "```yaml parsed-spec\nschema_version: 1\n```",
        path.read_text(),
        count=1,
        flags=re.DOTALL,
    )
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SpecParseError, match=r"parsed\.schema\.json"):
        parse_board(root / BOARD)


def test_check_drift_detects_mismatch_and_missing_block(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    check_drift(root / BOARD)
    document = json.loads((root / PARSED).read_text(encoding="utf-8"))
    document["board_envelope_mm"] = [81, 50]
    (root / PARSED).write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(SpecParseError, match="STALE"):
        check_drift(root / BOARD)


def test_cli_spec_parse_generates_parsed_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path)
    (root / PARSED).unlink()
    monkeypatch.chdir(root)
    assert main(["spec", "parse"]) == 0
    out = capsys.readouterr().out
    assert "board=synth_board" in out
    assert "parsed=boards/synth_board/spec/parsed.json" in out
    assert (root / PARSED).is_file()
