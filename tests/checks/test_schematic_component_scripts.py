from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / ".opencode" / "skills" / "schematic-component-edit" / "scripts"


def _load(name: str) -> Any:
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


component_context = _load("component_context")
approval_hashes = _load("approval_hashes")
FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"


def _workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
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
    (board / "design" / "netlist.net").write_text(
        '(export (version "E")\n'
        "  (components\n"
        '    (comp (ref "R1")))\n'
        "  (nets\n"
        '    (net (name "VIN") (node (ref "R1") (pin "1")))\n'
        '    (net (name "MID") (node (ref "R1") (pin "2")))))\n',
        encoding="utf-8",
    )
    (board / "design" / "schematic.svg").write_text(
        "<svg xmlns='http://www.w3.org/2000/svg'><title>x</title></svg>\n",
        encoding="utf-8",
    )
    (board / "design" / "schematic.json").write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(component_context, "ROOT", root)
    monkeypatch.setattr(approval_hashes, "ROOT", root)
    return root


def test_component_context_present_ref(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert component_context.main(["R1", "--board", "synth_board"]) == 0
    out = capsys.readouterr().out
    assert "ref=R1 state=present" in out
    assert "variant=synth_resistor" in out
    assert "1 -> VIN" in out
    assert "2 -> MID" in out
    assert "bom_selected=" in out and "synth_resistor" in out
    assert "schematic_layout: sheets=['passive']" in out
    assert "placement: groups=['passive'] orientation=180" in out


def test_component_context_prints_variant_param_delta(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert (
        component_context.main(["U1", "--board", "synth_board", "--variant", "synth_opamp_alt"])
        == 0
    )
    out = capsys.readouterr().out
    assert "variant_change=synth_opamp -> synth_opamp_alt" in out
    assert "params_diff: offset_voltage: 1 -> 2" in out


def test_component_context_absent_and_variant(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert (
        component_context.main(["R9", "--board", "synth_board", "--variant", "synth_resistor"]) == 0
    )
    out = capsys.readouterr().out
    assert "ref=R9 state=absent next_free_ref=R3" in out
    assert "available_nets=" in out
    assert "variant=synth_resistor" in out


def test_component_context_impact_flag_prints_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _workspace(tmp_path, monkeypatch)
    assert component_context.main(["R1", "--board", "synth_board", "--impact"]) == 0
    out = capsys.readouterr().out
    assert "ref=R1 state=present" in out
    assert "impact_auto_sweep:" in out
    assert "impact_human_owned:" in out
    assert "impact_catalog: lib/components/synth_resistor" in out
    assert "impact_touched_nets=MID, VIN" in out


def test_component_context_malformed_circuit_exit_and_stdout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    board = root / "boards" / "synth_board"
    (board / "board.yaml").write_text(
        (board / "board.yaml")
        .read_text(encoding="utf-8")
        .replace("local_parts: [J9]", "local_parts: []"),
        encoding="utf-8",
    )
    assert component_context.main(["U1", "--board", "synth_board"]) == 2
    captured = capsys.readouterr()
    assert captured.out == "board=synth_board root=boards/synth_board stage=0\n"
    assert "FAIL: circuit: local part 'J9'" in captured.err


def test_approval_hashes_prints_template_without_writing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    assert (
        approval_hashes.main(["--board", "synth_board", "--gate", "g3", "--date", "2026-12-31"])
        == 0
    )
    out = capsys.readouterr().out
    assert "G3 approval_status=missing" in out
    assert "schematic_sha256:" in out
    assert "netlist_sha256:" in out
    assert "svg_sha256:" in out
    assert "schematic_json_sha256:" in out
    assert "gate: G3" in out
    assert "date: 2026-12-31" in out
    assert not (root / "boards" / "synth_board" / "spec" / "decisions.md").exists()


def test_approval_hashes_reports_stale_and_g2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = _workspace(tmp_path, monkeypatch)
    decisions = root / "boards" / "synth_board" / "spec" / "decisions.md"
    decisions.write_text(
        "```yaml\n"
        "gate: G2\n"
        "approved: true\n"
        "date: 2026-12-31\n"
        "actor: operator\n"
        'rationale: "approved"\n'
        "selected_sha256: " + "a" * 64 + "\n"
        "candidates_sha256: " + "b" * 64 + "\n"
        "```\n",
        encoding="utf-8",
    )
    assert approval_hashes.main(["--board", "synth_board", "--gate", "g2"]) == 0
    out = capsys.readouterr().out
    assert "G2 approval_status=stale: selected_sha256, candidates_sha256" in out
    assert "Template only; append after the operator approves" in out
    assert "gate: G2" in out
