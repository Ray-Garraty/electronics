from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from harness.gates.netlist import parse_netlist
from harness.gates.schematic import SchematicError, export_netlist
from harness.resolve.context import resolve_context
from harness.stages.schematic import promote_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    manifest = root / "boards" / "synth_board" / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace("local_parts: []", "local_parts: [J9]")
    manifest.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def test_promote_from_netlist_round_trips(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = resolve_context(root, "synth_board", {})
    promote_board(context)
    committed = export_netlist(context.root)
    provided = tmp_path / "edited.net"
    provided.write_text(committed.read_text(encoding="utf-8"), encoding="utf-8")

    promote_board(context, provided)

    exported = parse_netlist(export_netlist(context.root).read_text(encoding="utf-8"))
    expected = parse_netlist(provided.read_text(encoding="utf-8"))
    assert exported.components == expected.components
    assert exported.nets == expected.nets


def test_promote_from_missing_netlist_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = resolve_context(root, "synth_board", {})
    with pytest.raises(SchematicError):
        promote_board(context, tmp_path / "absent.net")


def test_promote_from_mismatched_netlist_fails_closed(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    context = resolve_context(root, "synth_board", {})
    promote_board(context)
    committed = export_netlist(context.root)
    provided = tmp_path / "edited.net"
    provided.write_text(
        committed.read_text(encoding="utf-8").replace('(name "/MID")', '(name "/GHOST")', 1),
        encoding="utf-8",
    )
    with pytest.raises(SchematicError, match="canonical circuit topology"):
        promote_board(context, provided)
