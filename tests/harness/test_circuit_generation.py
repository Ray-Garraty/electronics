from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest
from diagen import engine as diagen_engine

from harness.gates.schematic import SchematicError, export_netlist
from harness.resolve.context import resolve_context
from harness.stages.circuit_source import (
    _symbol_library,
    build_circuit,
    canonical_schematic_sha256,
    canonical_schematic_text,
    canonical_svg_sha256,
    promote_circuit,
    render_circuit,
)
from harness.stages.schematic_layout import (
    AlignedDeterministicLayout,
    DeterministicLayout,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    manifest = root / "boards" / "synth_board" / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace("local_parts: []", "local_parts: [J9]")
    manifest.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_build_generates_the_model_topology(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = resolve_context(root, "synth_board", {})
    build = build_circuit(root, context.root)
    assert set(build.netlist.components) == {"J9", "R1", "R2", "U1"}
    assert set(build.netlist.nets) >= {"VIN", "MID", "OUT", "+5V", "GND"}
    assert build.kicad_text.startswith("(kicad_sch")
    assert "diagen" in build.report_text or build.report_text


def test_generation_is_deterministic(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = resolve_context(root, "synth_board", {})
    first = build_circuit(root, context.root)
    second = build_circuit(root, context.root)
    assert first.kicad_text == second.kicad_text
    assert canonical_schematic_sha256(first.kicad_text) == canonical_schematic_sha256(
        second.kicad_text
    )
    assert canonical_svg_sha256(first.svg) == canonical_svg_sha256(second.svg)


def test_canonical_schematic_hash_ignores_generator_version() -> None:
    text = '(kicad_sch\n  (generator "diagen")\n  (generator_version "0.1.0")\n  (uuid "x"))'
    bumped = text.replace('"0.1.0"', '"9.9.9"')
    assert canonical_schematic_text(text) != text
    assert canonical_schematic_sha256(text) == canonical_schematic_sha256(bumped)


def test_canonical_schematic_hash_excludes_symbol_snapshots() -> None:
    text = (
        "(kicad_sch (version 1)\n"
        '  (lib_symbols (symbol "X" (property "Value" "R")))\n'
        '  (symbol (lib_id "X") (property "Value" "10k")))'
    )
    edited_snapshot = text.replace('"R"', '"R2"', 1)
    edited_drawing = text.replace('"10k"', '"11k"', 1)
    assert canonical_schematic_sha256(text) == canonical_schematic_sha256(edited_snapshot)
    assert canonical_schematic_sha256(text) != canonical_schematic_sha256(edited_drawing)


def test_standalone_symbol_snapshot_loads_past_header_fields(tmp_path: Path) -> None:
    board = tmp_path / "board"
    design = board / "design"
    design.mkdir(parents=True)
    (design / "DEMO.kicad_sym").write_text(
        "(kicad_symbol_lib\n"
        "  (version 20241209)\n"
        '  (generator "pcb-harness")\n'
        '  (symbol "local:DEMO"\n'
        '    (symbol "DEMO_1_1" (pin power_in line (at 0 0 0) (length 0)\n'
        '      (name "V+" (effects (font (size 1.27 1.27))))\n'
        '      (number "1" (effects (font (size 1.27 1.27)))))))\n'
        "  (embedded_fonts no))\n",
        encoding="utf-8",
    )
    library = _symbol_library(board)
    assert "local:DEMO" in library
    assert "DEMO" not in library


def test_render_writes_candidate_without_touching_committed_files(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = resolve_context(root, "synth_board", {})
    schematic = context.root / "design" / "schematic.kicad_sch"
    before = _sha(schematic)
    output = tmp_path / "candidate"
    candidate = render_circuit(root, context.root, output)
    assert _sha(schematic) == before
    assert candidate.kicad_path.is_file()
    assert candidate.svg_path.is_file()
    assert candidate.sidecar_path.is_file()
    assert (output / "hashes.json").is_file()


def test_promote_writes_verified_artifacts(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = resolve_context(root, "synth_board", {})
    promotion = promote_circuit(root, context.root)
    assert promotion.schematic_path.is_file()
    assert promotion.netlist_path.is_file()
    assert promotion.svg_path.is_file()
    assert promotion.sidecar_path.is_file()
    exported = export_netlist(context.root)
    assert exported == promotion.netlist_path
    assert promotion.components == 4


def test_round_trip_failure_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _workspace(tmp_path)
    context = resolve_context(root, "synth_board", {})
    fake = (
        '(export (components (comp (ref "Z9")))'
        ' (nets (net (name "N1") (node (ref "Z9") (pin "1")))))'
    )

    def _export(schematic: Path, path: Path, cwd: Path) -> Path:
        _ = schematic, cwd
        path.write_text(fake, encoding="utf-8")
        return path

    monkeypatch.setattr("harness.stages.schematic.export_netlist_file", _export)
    with pytest.raises(SchematicError, match=r"component set|round-trip"):
        build_circuit(root, context.root)


def test_generation_uses_the_deterministic_seam_without_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _workspace(tmp_path)
    context = resolve_context(root, "synth_board", {})

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("production generation must not run the diagen search")

    monkeypatch.setattr(diagen_engine, "build_with_layout", fail)
    monkeypatch.setattr(diagen_engine, "search_budget", fail)
    build = build_circuit(root, context.root)
    assert isinstance(build.layout, (AlignedDeterministicLayout, DeterministicLayout))
    assert build.kicad_text and build.svg and build.sidecar
