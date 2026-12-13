from __future__ import annotations

from scripts.checks.feeds import FORBIDDEN_MM_MIN, check_text


def _value() -> str:
    return format(FORBIDDEN_MM_MIN, "g")


def test_rejects_forbidden_gcode_feed() -> None:
    text = "G21\nG01 X1 Y1 F" + _value() + ".00000\n"
    findings = check_text("isolation.nc", text)
    assert len(findings) == 1
    assert findings[0].rule == "PROC-001"
    assert findings[0].line == 2
    assert "mm/min" in findings[0].message


def test_rejects_forbidden_feed_setting() -> None:
    findings = check_text("limits.yaml", "max_feed_xy: " + _value() + "\n")
    assert [item.rule for item in findings] == ["PROC-001"]


def test_rejects_forbidden_feed_prose() -> None:
    text = "Feed XY not above " + _value() + " mm/min.\n"
    findings = check_text("runbook.md", text)
    assert [item.rule for item in findings] == ["PROC-001"]


def test_accepts_safe_feed() -> None:
    assert check_text("ok.yaml", "max_feed_xy: 200\n") == []
    assert check_text("ok.nc", "G01 X1 Y1 F200.00000\n") == []
    assert check_text("ok.md", "Feed XY not above 200 mm/min.\n") == []
