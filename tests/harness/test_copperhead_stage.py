"""Stage 3 copperhead generation, relayout and promotion contract."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.gates.circuit import generation_netlist, load_circuit
from harness.gates.netlist import connected_nets, parse_netlist
from harness.gates.schematic import SchematicError, export_netlist
from harness.resolve.context import resolve_context
from harness.stages.circuit_source import canonical_schematic_sha256
from harness.stages.schematic import (
    CANDIDATE_DIR,
    build_copperhead,
    promote_board,
    relayout_board,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = "synth_board"


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    manifest = root / "boards" / BOARD / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace("local_parts: []", "local_parts: [J9]")
    manifest.write_text(text, encoding="utf-8")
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
    assert (first / "schematic.json").is_file()
    assert "drafted:" in (first / "copperhead_report.md").read_text(encoding="utf-8")


def test_relayout_defaults_to_output_copperhead(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = _context(root)
    relayout_board(context)
    assert Path("output") / "copperhead" == CANDIDATE_DIR
    candidate = context.root / CANDIDATE_DIR
    assert (candidate / "kicad" / "copperhead.kicad_sch").is_file()
    assert (candidate / "hashes.json").is_file()


def test_builds_are_byte_identical(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board_root = root / "boards" / BOARD
    first = build_copperhead(board_root)
    second = build_copperhead(board_root)
    assert '(generator "copperhead-draft")' in first.kicad_text
    assert first.kicad_text == second.kicad_text
    assert first.svg == second.svg
    assert first.sidecar == second.sidecar


def test_netlist_mismatch_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _workspace(tmp_path)
    board_root = root / "boards" / BOARD

    def _export(schematic: Path, path: Path, cwd: Path) -> Path:
        _ = schematic, cwd
        path.write_text(
            '(export (components (comp (ref "Z9")))'
            ' (nets (net (name "N1") (node (ref "Z9") (pin "1")))))',
            encoding="utf-8",
        )
        return path

    monkeypatch.setattr("harness.stages.schematic.export_netlist_file", _export)
    with pytest.raises(SchematicError, match=r"component set|round-trip"):
        build_copperhead(board_root)


def test_missing_symbol_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    circuit = root / "boards" / BOARD / "design" / "circuit.yaml"
    circuit.write_text(
        circuit.read_text(encoding="utf-8").replace(
            "symbol: local:SYNTH_HEADER", "symbol: local:MISSING_SYMBOL"
        ),
        encoding="utf-8",
    )
    with pytest.raises(SchematicError, match=r"symbol|snapshot"):
        build_copperhead(root / "boards" / BOARD)


def test_promote_writes_verified_artifacts_and_two_runs_are_identical(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = _context(root)
    board_root = context.root
    design = board_root / "design"
    promote_board(context)
    first_schematic = (design / "schematic.kicad_sch").read_text(encoding="utf-8")
    first_netlist = parse_netlist((design / "netlist.net").read_text(encoding="utf-8"))
    first_svg = (design / "schematic.svg").read_bytes()
    first_sidecar = (design / "schematic.json").read_bytes()
    promote_board(context)
    second_schematic = (design / "schematic.kicad_sch").read_text(encoding="utf-8")
    second_netlist = parse_netlist((design / "netlist.net").read_text(encoding="utf-8"))
    assert canonical_schematic_sha256(first_schematic) == canonical_schematic_sha256(
        second_schematic
    )
    assert first_netlist.canonical() == second_netlist.canonical()
    assert (design / "schematic.svg").read_bytes() == first_svg
    assert (design / "schematic.json").read_bytes() == first_sidecar

    exported = parse_netlist(export_netlist(board_root).read_text(encoding="utf-8"))
    expected = generation_netlist(load_circuit(root, board_root))
    assert exported.components == expected.components
    assert connected_nets(exported) == connected_nets(expected)
    sidecar = json.loads((design / "schematic.json").read_text(encoding="utf-8"))
    assert {component["ref"] for component in sidecar["components"]} == {"J9", "R1", "R2", "U1"}


def test_no_schematizer_fallback_exists() -> None:
    harness = Path(__file__).parents[2] / "harness"
    offenders = [
        path
        for path in harness.rglob("*.py")
        if "schematizer" in path.read_text(encoding="utf-8").lower()
    ]
    assert offenders == []
