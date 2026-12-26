from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from harness.stages.copperhead_adapter import build_intent
from harness.stages.copperhead_cli import (
    CopperheadCliError,
    resolve_copperhead_cli,
    run_draft,
)

REPO = Path(__file__).parents[2]
BOARDS = ("ph_orp_ise", "ecotitr_main")


def _minimal_work(root: Path) -> Path:
    work = root / "work"
    (work / ".copperhead").mkdir(parents=True)
    (work / "design").mkdir()
    (work / ".copperhead" / "config.json").write_text("{}", encoding="utf-8")
    intent = work / "design" / "schematic.intent.json"
    intent.write_text("{}", encoding="utf-8")
    return intent


def _fake_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    executable = bin_dir / "copperhead"
    executable.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("board_id", BOARDS)
def test_run_draft_is_byte_identical_for_board(board_id: str, tmp_path: Path) -> None:
    board_root = REPO / "boards" / board_id
    first_intent = build_intent(board_root, tmp_path / "work_a")
    second_intent = build_intent(board_root, tmp_path / "work_b")
    first = run_draft(first_intent, tmp_path / "out_a")
    second = run_draft(second_intent, tmp_path / "out_b")
    assert first.is_file()
    assert second.is_file()
    assert first.read_text(encoding="utf-8").startswith("(kicad_sch")
    assert _sha(first) == _sha(second)
    assert (tmp_path / "out_a" / "copperhead_draft.log").is_file()


def test_missing_runtime_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PREFIX", str(tmp_path / "empty-prefix"))
    monkeypatch.setattr("harness.stages.copperhead_cli.shutil.which", lambda _name: None)
    with pytest.raises(CopperheadCliError, match="missing"):
        resolve_copperhead_cli()


def test_nonzero_exit_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_cli(tmp_path, monkeypatch, "echo boom >&2\nexit 3\n")
    intent = _minimal_work(tmp_path)
    with pytest.raises(CopperheadCliError, match="exit 3"):
        run_draft(intent, tmp_path / "out")
    assert (tmp_path / "out" / "copperhead_draft.log").is_file()


def test_timeout_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_cli(tmp_path, monkeypatch, "exec sleep 5\n")
    intent = _minimal_work(tmp_path)
    with pytest.raises(CopperheadCliError, match="timed out"):
        run_draft(intent, tmp_path / "out", timeout=0.2)
    assert (tmp_path / "out" / "copperhead_draft.log").is_file()


def test_missing_generated_schematic_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_cli(tmp_path, monkeypatch, "exit 0\n")
    intent = _minimal_work(tmp_path)
    with pytest.raises(CopperheadCliError, match="did not produce"):
        run_draft(intent, tmp_path / "out")


def test_missing_intent_fails_closed(tmp_path: Path) -> None:
    with pytest.raises(CopperheadCliError, match="intent is missing"):
        run_draft(tmp_path / "design" / "schematic.intent.json", tmp_path / "out")
