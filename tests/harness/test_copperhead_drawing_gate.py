"""G3 gate and drawing-rule acceptance for copperhead schematics."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from harness.cli.main import main
from harness.gates.schematic import (
    SchematicError,
    check_g3,
    schematic_date,
    schematic_title,
)
from harness.gates.schematic_drawing import (
    SchematicDrawingError,
    check_drawing_metrics,
    measure_schematic,
)
from harness.resolve.context import resolve_context
from harness.stages.schematic import promote_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = "synth_board"
_HASH = re.compile(r"([a-z_]+_sha256)=([0-9a-f]{64})")
SELECTED = (
    "ref,variant,rationale\n"
    "U1,synth_opamp,low offset\n"
    "R1,synth_resistor,precision\n"
    "R2,synth_resistor,precision\n"
)
INVARIANTS = """schema_version: 1
invariants:
  - id: INV-001
    ts_clause: "TS §1.1"
    statement: "VIN connects R1 pin 1 and J9 pin 1"
    phase: netlist
    check: net_membership
    target:
      net: VIN
    params:
      includes:
        - { ref: R1, pin: "1" }
        - { ref: J9, pin: "1" }
      excludes: []
      allow_extra: true
"""
GLYPH_ONLY_SVG = (
    '<?xml version="1.0" standalone="no"?>'
    '<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" '
    'viewBox="0 0 420 297">'
    '<g class="stroked-text"><desc>R1</desc><path d="M12 15 L17 15" /></g>'
    "</svg>"
)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _context(root: Path):
    return resolve_context(root, BOARD, {})


def _approve_g3(root: Path, context) -> None:
    path = root / "boards" / BOARD / "spec" / "decisions.md"
    try:
        check_g3(root, context)
    except SchematicError as exc:
        hashes = dict(_HASH.findall(str(exc)))
        assert set(hashes) == {
            "schematic_sha256",
            "netlist_sha256",
            "svg_sha256",
            "schematic_json_sha256",
        }, str(exc)
    else:
        raise AssertionError("G3 passed without an approval")
    block = (
        "\n```yaml\n"
        "gate: G3\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the copperhead schematic SVG after review.\n"
        f"schematic_sha256: {hashes['schematic_sha256']}\n"
        f"netlist_sha256: {hashes['netlist_sha256']}\n"
        f"svg_sha256: {hashes['svg_sha256']}\n"
        f"schematic_json_sha256: {hashes['schematic_json_sha256']}\n"
        "```\n"
    )
    _write(path, path.read_text(encoding="utf-8") + block)


@pytest.fixture(scope="module")
def copperhead_workspace(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("copperhead_gate") / "repo"
    shutil.copytree(FIXTURE, root)
    manifest = root / "boards" / BOARD / "board.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("local_parts: []", "local_parts: [J9]"),
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    _write(root / "boards" / BOARD / "bom" / "selected.csv", SELECTED)
    _write(root / "boards" / BOARD / "spec" / "invariants.yaml", INVARIANTS)
    context = _context(root)
    promote_board(context)
    from harness.gates.invariants import render_board

    rendered = render_board(root / "boards" / BOARD)
    _write(
        root / "boards" / BOARD / "spec" / "decisions.md",
        "# Decision log\n\n"
        "```yaml\n"
        "gate: G1\n"
        "approved: true\n"
        "date: 2026-12-06\n"
        "actor: operator\n"
        "rationale: Approved the rendered invariant checklist.\n"
        f"invariants_sha256: {rendered.invariants_sha256}\n"
        f"invariants_md_sha256: {rendered.invariants_md_sha256}\n"
        "```\n",
    )
    _approve_g3(root, context)
    return root


@pytest.fixture
def board(copperhead_workspace: Path, tmp_path: Path) -> Path:
    target = tmp_path / "repo"
    shutil.copytree(copperhead_workspace, target)
    return target


def _board_root(root: Path) -> Path:
    return root / "boards" / BOARD


def _run_cli(root: Path, monkeypatch: pytest.MonkeyPatch, command: str = "erc") -> int:
    monkeypatch.chdir(root)
    return main([command, "--board", BOARD])


def test_copperhead_g3_accepts_promoted_schematic(board: Path) -> None:
    root = _board_root(board)
    context = _context(board)
    result = check_g3(board, context)
    assert result.approval.approved
    assert result.connectivity.pins == 20
    assert result.connectivity.no_connects == 2
    assert result.geometry.pins == 20
    assert result.geometry.labels == 7
    assert result.drawing is not None
    assert result.drawing.bends == 0
    assert result.drawing.bend_max == 6
    assert result.drawing.align_offsets == 0

    schematic = (root / "design" / "schematic.kicad_sch").read_text(encoding="utf-8")
    assert '(generator "copperhead-draft")' in schematic
    assert schematic_title(schematic) == "Synthetic canonical circuit fixture"
    assert schematic_date(schematic) == "2026-12-26"
    svg = (root / "design" / "schematic.svg").read_text(encoding="utf-8")
    assert 'data-engine="copperhead"' in svg
    assert ">Synthetic canonical circuit fixture</text>" in svg
    assert ">2026-12-26</text>" in svg
    assert "diagen" not in svg.lower()
    assert 'data-net="+5V"' in svg
    assert 'data-net="GND"' in svg
    sidecar = json.loads((root / "design" / "schematic.json").read_text(encoding="utf-8"))
    assert sidecar["title"] == "Synthetic canonical circuit fixture"


def test_copperhead_drawing_metrics_use_the_l6_core(board: Path) -> None:
    schematic = (_board_root(board) / "design" / "schematic.kicad_sch").read_text(encoding="utf-8")
    metrics = measure_schematic(schematic)
    assert metrics.segments == 13
    assert metrics.bends == 0
    summary = check_drawing_metrics(metrics, 6, 3, {})
    assert summary.nets == 7
    assert summary.bends == 0
    with pytest.raises(SchematicDrawingError):
        check_drawing_metrics(metrics, -1)


def test_copperhead_same_group_label_only_fails_g3_nonzero(
    board: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    layout_path = _board_root(board) / "design" / "schematic_layout.yaml"
    layout = yaml.safe_load(layout_path.read_text(encoding="utf-8"))
    layout["sheets"] = {"all": ["U1", "R1", "R2", "J9"]}
    layout_path.write_text(yaml.safe_dump(layout, sort_keys=False), encoding="utf-8")
    code = _run_cli(board, monkeypatch)
    captured = capsys.readouterr()
    assert code != 0
    assert "same schematic group" in captured.err


def test_copperhead_glyph_only_render_fails_g3_nonzero(
    board: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import harness.gates.schematic as schematic_gate

    original = schematic_gate._run

    def fake_run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        if args[:3] == ["sch", "export", "svg"]:
            (Path(cwd) / "design" / "schematic.svg").write_text(GLYPH_ONLY_SVG, encoding="utf-8")
            return subprocess.CompletedProcess(args, 0, "", "")
        return original(args, cwd)

    monkeypatch.setattr(schematic_gate, "_run", fake_run)
    code = _run_cli(board, monkeypatch)
    captured = capsys.readouterr()
    assert code != 0
    assert "FAIL:" in captured.err


def test_copperhead_schematic_date_mismatch_fails_g3(board: Path) -> None:
    path = _board_root(board) / "design" / "schematic.kicad_sch"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('(date "2026-12-26")', '(date "2000-01-01")', 1), encoding="utf-8")
    with pytest.raises(SchematicError, match="date"):
        check_g3(board, _context(board))


def test_copperhead_schematic_title_mismatch_fails_g3(board: Path) -> None:
    path = _board_root(board) / "design" / "schematic.kicad_sch"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace('(title "Synthetic canonical circuit fixture")', '(title "stale title")', 1),
        encoding="utf-8",
    )
    with pytest.raises(SchematicError, match="title"):
        check_g3(board, _context(board))
