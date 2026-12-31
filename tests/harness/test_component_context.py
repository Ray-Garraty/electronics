from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from harness.resolve.context import resolve_context
from harness.stages.component_context import ComponentContextError, render_component_context

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    board = root / "boards" / "synth_board"
    manifest = (board / "board.yaml").read_text(encoding="utf-8")
    (board / "board.yaml").write_text(
        manifest.replace("local_parts: []", "local_parts: [J9]"), encoding="utf-8"
    )
    (board / "bom" / "selected.csv").write_text(
        "ref,variant,rationale\n"
        "U1,synth_opamp,low offset\n"
        "R1,synth_resistor,precision\n"
        "R2,synth_resistor,precision\n",
        encoding="utf-8",
    )
    (board / "design" / "placement.yaml").write_text(
        "schema_version: 1\ngroups:\n  passive:\n    refs: [R1, R2]\norientations:\n  R1: 180\n",
        encoding="utf-8",
    )
    return root


def _render(root: Path, ref: str, variant: str | None = None) -> str:
    context = resolve_context(root, "synth_board", {})
    return render_component_context(root, context, ref, variant)


def test_present_ref_context(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    text = _render(root, "U1")
    assert text.splitlines()[0] == "board=synth_board root=boards/synth_board stage=0"
    assert "ref=U1 state=present local=False value='SYNTH_OPAMP'" in text
    assert "symbol=local:SYNTH_OPAMP footprint=local:SOT-23-5" in text
    assert "variant=synth_opamp package=SOT-23-5 local=false" in text
    assert "1 -> MID" in text and "5 -> NC" in text
    assert "bom_selected=[{'ref': 'U1'" in text
    assert "bom_candidates=[{'block': 'amp', 'variant': 'synth_opamp'" in text
    assert "schematic_layout: sheets=['amp'] rank=None hflip=no" in text
    assert "placement: groups=[] orientation=None fixed=None anchor=None" in text
    assert "testbench=no references" in text
    assert "spec/ts.md: 25:" in text
    assert "spec/invariants.yaml:" in text


def test_present_ref_reports_variant_delta(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    text = _render(root, "U1", "synth_opamp_alt")
    assert "variant_change=synth_opamp -> synth_opamp_alt" in text
    assert "params_diff: offset_voltage: 1 -> 2" in text
    assert "variant=synth_opamp_alt package=SOT-23-5 local=false" in text


def test_absent_ref_reports_next_free_and_available_nets(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    text = _render(root, "R9", "synth_resistor")
    assert "ref=R9 state=absent next_free_ref=R3" in text
    assert "available_nets=" in text and "MID" in text
    assert "variant=synth_resistor" in text


def test_layout_placement_and_doc_mentions(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board = root / "boards" / "synth_board"
    (board / "design" / "schematic_layout.yaml").write_text(
        "date: '2026-12-31'\nsheets:\n  amp: [U1]\n  passive: [R1, R2]\n  io: [J9]\n"
        "diagen:\n  rank:\n    R1: 2\n  hflip: [R1]\n",
        encoding="utf-8",
    )
    (board / "spec" / "decisions.md").write_text(
        "- 2026-12-31: R1 selected for the input divider\n", encoding="utf-8"
    )
    text = _render(root, "R1")
    assert "bom_selected=[{'ref': 'R1', 'variant': 'synth_resistor'" in text
    assert "schematic_layout: sheets=['passive'] rank=2 hflip=yes" in text
    assert "placement: groups=['passive'] orientation=180" in text
    assert "spec/decisions.md: 1: - 2026-12-31: R1 selected" in text


def test_malformed_circuit_raises_component_context_error(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board = root / "boards" / "synth_board"
    circuit = board / "design" / "circuit.yaml"
    circuit.write_text(
        circuit.read_text(encoding="utf-8").replace("local_parts: [J9]", "local_parts: []"),
        encoding="utf-8",
    )
    (board / "board.yaml").write_text(
        (board / "board.yaml")
        .read_text(encoding="utf-8")
        .replace("local_parts: [J9]", "local_parts: []"),
        encoding="utf-8",
    )
    with pytest.raises(ComponentContextError, match=r"local part 'J9'"):
        _render(root, "U1")
