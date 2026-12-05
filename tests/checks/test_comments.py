from __future__ import annotations

from pathlib import Path

from scripts.checks.comments import check_source

FIXTURES = Path(__file__).parent / "fixtures" / "comments"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_rejects_cyrillic_python_comment() -> None:
    findings = check_source("example.py", _read("bad_cyrillic.py.txt"))
    assert any(item.rule == "CMT-001" for item in findings)


def test_rejects_cyrillic_shell_comment() -> None:
    findings = check_source("script.sh", _read("bad_cyrillic.sh.txt"))
    assert any(item.rule == "CMT-001" for item in findings)


def test_rejects_file_line_reference() -> None:
    findings = check_source("example.py", _read("bad_file_line.py.txt"))
    assert any(item.rule == "CMT-002" for item in findings)


def test_rejects_line_number_reference() -> None:
    findings = check_source("example.py", _read("bad_line_number.py.txt"))
    assert any(item.rule == "CMT-002" for item in findings)


def test_accepts_stable_reference() -> None:
    assert check_source("example.py", _read("good.py.txt")) == []
    assert check_source("script.sh", _read("good.sh.txt")) == []
