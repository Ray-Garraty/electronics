from __future__ import annotations

from pathlib import Path

from scripts.checks.shell_wrappers import check_source

FIXTURES = Path(__file__).parent / "fixtures" / "shell_wrappers"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_accepts_thin_wrapper() -> None:
    assert check_source("scripts/checks/run.sh", _read("good.sh.txt")) == []


def test_rejects_wrapper_without_exec() -> None:
    findings = check_source("scripts/checks/run.sh", _read("bad_no_exec.sh.txt"))
    assert any("must exec" in item.message for item in findings)


def test_rejects_oversized_wrapper() -> None:
    findings = check_source("scripts/checks/run.sh", _read("bad_long.sh.txt"))
    assert any("code lines" in item.message for item in findings)


def test_ignores_provisioning_scripts() -> None:
    assert check_source("scripts/provision/dev_pc/toolchain.sh", _read("bad_long.sh.txt")) == []
