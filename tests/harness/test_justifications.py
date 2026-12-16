from __future__ import annotations

from pathlib import Path

import pytest

from harness.gates.justifications import JustificationsError, for_gate

PATH = Path("design") / "justifications.yaml"


def _write(root: Path, text: str) -> None:
    path = root / PATH
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")


def test_for_gate_reads_only_its_section(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "drc:\n"
        "  silk_overlap: milled prototype has no silkscreen\n"
        "erc:\n"
        "  lib_symbol_issues: embedded symbol snapshots\n",
    )
    assert for_gate(tmp_path, "G5") == {"silk_overlap": "milled prototype has no silkscreen"}
    assert for_gate(tmp_path, "G3") == {"lib_symbol_issues": "embedded symbol snapshots"}


def test_missing_file_yields_empty_map(tmp_path: Path) -> None:
    assert for_gate(tmp_path, "G5") == {}


def test_unknown_section_fails(tmp_path: Path) -> None:
    _write(tmp_path, "drc:\n  silk_overlap: ok\nbogus:\n  x: y\n")
    with pytest.raises(JustificationsError, match="unknown section"):
        for_gate(tmp_path, "G5")


def test_empty_reason_fails(tmp_path: Path) -> None:
    _write(tmp_path, "drc:\n  silk_overlap: '  '\n")
    with pytest.raises(JustificationsError, match="non-empty reason"):
        for_gate(tmp_path, "G5")


def test_invalid_type_name_fails(tmp_path: Path) -> None:
    _write(tmp_path, "drc:\n  Silk-Overlap: reason\n")
    with pytest.raises(JustificationsError, match="invalid warning type"):
        for_gate(tmp_path, "G5")


def test_unknown_gate_fails(tmp_path: Path) -> None:
    with pytest.raises(JustificationsError, match="no justification section"):
        for_gate(tmp_path, "G9")
