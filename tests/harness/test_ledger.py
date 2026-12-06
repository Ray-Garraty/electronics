from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.cli.main import main
from harness.gates.ledger import (
    LEDGER_PATH,
    MAX_REASONING_WORDS,
    LedgerError,
    latest_pass,
    load_entries,
    record,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)
    return root


def _write_g1_approval(root: Path, invariants_sha: str, markdown_sha: str) -> None:
    path = root / BOARD / "spec" / "decisions.md"
    path.write_text(
        "# Decision log\n\n"
        "```yaml\n"
        "gate: G1\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the rendered invariant checklist.\n"
        f"invariants_sha256: {invariants_sha}\n"
        f"invariants_md_sha256: {markdown_sha}\n"
        "```\n",
        encoding="utf-8",
    )


def _hash(output: str, name: str) -> str:
    import re

    match = re.search(rf"{name}=([0-9a-f]{{64}})", output)
    assert match is not None
    return match.group(1)


def test_record_appends_one_json_line(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    board = root / BOARD
    board.mkdir(parents=True)
    evidence = board / "spec" / "invariants.md"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text("rendered\n", encoding="utf-8")
    entry = record(root, board, "G1", "PASS", {"invariants_sha256": "a" * 64}, "approved")
    assert entry.gate == "G1"
    assert entry.evidence == "spec/invariants.md"
    assert entry.evidence_sha256 is not None
    path = board / LEDGER_PATH
    assert path.is_file()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert set(payload) == {
        "gate",
        "verdict",
        "commit",
        "timestamp",
        "inputs",
        "evidence",
        "evidence_sha256",
        "reasoning",
    }


def test_ledger_is_append_only(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    board = root / BOARD
    board.mkdir(parents=True)
    record(root, board, "G1", "FAIL", {"invariants_sha256": "a" * 64}, "first attempt")
    record(root, board, "G1", "PASS", {"invariants_sha256": "b" * 64}, "second attempt")
    entries = load_entries(board)
    assert [entry.verdict for entry in entries] == ["FAIL", "PASS"]
    assert latest_pass(board, "G1") is not None
    assert latest_pass(board, "G1").verdict == "PASS"


def test_ledger_rejects_overlong_reasoning(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    board = root / BOARD
    board.mkdir(parents=True)
    reasoning = " ".join(["word"] * (MAX_REASONING_WORDS + 1))
    with pytest.raises(LedgerError, match="limit"):
        record(root, board, "G1", "PASS", {"invariants_sha256": "a" * 64}, reasoning)


def test_ledger_rejects_unknown_verdict(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    board = root / BOARD
    board.mkdir(parents=True)
    with pytest.raises(LedgerError, match="PASS or FAIL"):
        record(root, board, "G1", "OK", {"invariants_sha256": "a" * 64}, "reason")


def test_cli_gate_records_ledger_entry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    assert main(["invariants", "render"]) == 0
    out = capsys.readouterr().out
    _write_g1_approval(
        root,
        _hash(out, "invariants_sha256"),
        _hash(out, "invariants_md_sha256"),
    )
    assert main(["invariants", "check", "--reason", "reviewed the checklist"]) == 0
    capsys.readouterr()
    entries = load_entries(root / BOARD)
    assert entries[-1].gate == "G1"
    assert entries[-1].verdict == "PASS"
    assert entries[-1].reasoning == "reviewed the checklist"


def test_cli_failure_is_recorded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    assert main(["invariants", "render"]) == 0
    capsys.readouterr()
    assert main(["invariants", "check"]) == 1
    capsys.readouterr()
    entries = load_entries(root / BOARD)
    assert entries[-1].gate == "G1"
    assert entries[-1].verdict == "FAIL"
    assert "no G1 approval" in entries[-1].reasoning


def test_ledger_records_commit_and_timestamp(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    board = root / BOARD
    board.mkdir(parents=True)
    (root / "README.md").write_text("baseline\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "baseline"],
        cwd=root,
        check=True,
    )
    entry = record(root, board, "G1", "PASS", {"invariants_sha256": "a" * 64}, "reason")
    assert len(entry.commit) == 40
    all(char in "0123456789abcdef" for char in entry.commit)
    assert entry.timestamp.endswith("Z")
