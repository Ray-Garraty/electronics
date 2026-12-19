from __future__ import annotations

from pathlib import Path

from scripts.checks.timeouts import check_source

FIXTURES = Path(__file__).parent / "fixtures" / "timeouts"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_rejects_numeric_timeout_default() -> None:
    findings = check_source("tools/cnc_sender/motion.py", _read("bad_numeric_default.py.txt"))
    assert [item.rule for item in findings] == ["PROC-002"]
    assert "ADR 0009" in findings[0].message


def test_rejects_numeric_timeout_constant() -> None:
    findings = check_source("tools/cnc_sender/job.py", _read("bad_numeric_constant.py.txt"))
    assert [item.rule for item in findings] == ["PROC-002"]


def test_rejects_numeric_timeout_argument() -> None:
    findings = check_source("tools/cnc_sender/probe.py", _read("bad_numeric_call.py.txt"))
    assert [item.rule for item in findings] == ["PROC-002"]


def test_rejects_numeric_deadline_term() -> None:
    findings = check_source("tools/cnc_sender/session.py", _read("bad_numeric_deadline.py.txt"))
    assert [item.rule for item in findings] == ["PROC-002"]


def test_accepts_waits_without_a_timeout_or_explicit_argument() -> None:
    assert check_source("tools/cnc_sender/motion.py", _read("good_no_timeout.py.txt")) == []


def test_ignores_non_machine_modules() -> None:
    text = _read("bad_numeric_call.py.txt")
    assert check_source("tools/cnc_sender/serial_io.py", text) == []
    assert check_source("tools/cnc_sender/gui/tasks.py", text) == []
    assert check_source("harness/gates/drc.py", text) == []
