from __future__ import annotations

from pathlib import Path

from scripts.checks.arch_001 import check_source, main

FIXTURES = Path(__file__).parent / "fixtures" / "arch_001"
BOARD_IDS = {"ph_orp"}


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_rejects_board_id() -> None:
    findings = check_source("harness/generic.py", _read("bad_board_id.py.txt"), BOARD_IDS)
    assert findings
    assert all(item.rule == "ARCH-001" for item in findings)


def test_rejects_board_path_literal() -> None:
    findings = check_source("harness/generic.py", _read("bad_boards_path.py.txt"), BOARD_IDS)
    assert findings
    assert all(item.rule == "ARCH-001" for item in findings)


def test_rejects_board_equality_branch() -> None:
    findings = check_source("harness/generic.py", _read("bad_compare.py.txt"), BOARD_IDS)
    assert any(item.message.startswith("board-specific branch") for item in findings)


def test_accepts_generic_code() -> None:
    assert check_source("harness/generic.py", _read("good_generic.py.txt"), BOARD_IDS) == []


def test_skips_binary_artifact(tmp_path: Path) -> None:
    binary = tmp_path / "datasheet.pdf"
    binary.write_bytes(b"%PDF-1.5\n\xe2\x00binary payload")
    assert main([str(binary)]) == 0
