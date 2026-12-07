"""DG7: the stage API drives diagen and fails closed on every defect."""

from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.gates.netlist import Netlist
from harness.gates.schematic import SchematicError
from harness.resolve.context import resolve_context
from harness.stages.schematic import (
    DiagenBuild,
    _verify_round_trip,
    build_diagen,
    relayout_board,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = "synth_board"


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _context(root: Path):
    return resolve_context(root, BOARD, {})


def test_relayout_is_deterministic_and_writes_candidate_evidence(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = _context(root)
    first = tmp_path / "first"
    second = tmp_path / "second"
    relayout_board(context, first)
    relayout_board(context, second)
    first_hashes = json.loads((first / "hashes.json").read_text(encoding="utf-8"))
    second_hashes = json.loads((second / "hashes.json").read_text(encoding="utf-8"))
    assert first_hashes == second_hashes
    assert (first / "kicad" / "first.kicad_sch").is_file()
    assert (first / "svg" / "first.svg").is_file()
    assert (first / "diagen_report.md").read_text(encoding="utf-8").startswith("OK")


def test_netlist_mismatch_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    build = build_diagen(_context(root))
    ghost = Netlist(
        components=build.netlist.components,
        nets={**build.netlist.nets, "GHOST": frozenset({("R4", "1")})},
    )
    with pytest.raises(SchematicError, match="round-trip"):
        _verify_round_trip(dataclasses.replace(build, netlist=ghost), root)


def test_builds_are_byte_identical(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    first: DiagenBuild = build_diagen(_context(root))
    second: DiagenBuild = build_diagen(_context(root))
    assert first.kicad_text == second.kicad_text
    assert first.svg == second.svg


def test_missing_symbol_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    schematic = root / "boards" / BOARD / "design" / "schematic.kicad_sch"
    text = schematic.read_text(encoding="utf-8")
    schematic.write_text(
        text.replace('(lib_id "local:SYNTH_RESISTOR")', '(lib_id "local:NOT_A_SYMBOL")'),
        encoding="utf-8",
    )
    with pytest.raises(SchematicError, match="diagen"):
        build_diagen(_context(root))


def test_no_schematizer_fallback_exists() -> None:
    harness = Path(__file__).parents[2] / "harness"
    offenders = [
        path
        for path in harness.rglob("*.py")
        if "schematizer" in path.read_text(encoding="utf-8").lower()
    ]
    assert offenders == []
