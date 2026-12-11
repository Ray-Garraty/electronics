from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path
from typing import cast

import pytest
import yaml

from harness.cli.main import main
from harness.stages.circuit_edit import (
    CircuitEditError,
    add_ref,
    merge_nets,
    remove_ref,
    rename_net,
    split_net,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"
CIRCUIT = Path("design") / "circuit.yaml"


def _workspace(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    board = root / BOARD
    manifest = board / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace("local_parts: []", "local_parts: [J9]")
    manifest.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root, board


def _document(board: Path) -> dict[str, object]:
    raw = yaml.safe_load((board / CIRCUIT).read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return cast(dict[str, object], raw)


def _nets(document: dict[str, object]) -> dict[str, list[dict[str, object]]]:
    return cast(dict[str, list[dict[str, object]]], document["nets"])


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pin_refs(nodes: list[dict[str, object]]) -> set[tuple[str, str]]:
    return {(cast(str, node["ref"]), str(node["pin"])) for node in nodes}


def test_remove_bridge_requires_an_explicit_choice(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    with pytest.raises(CircuitEditError, match=r"bridges nets|--merge|--keep-nets"):
        remove_ref(root, board, "R1")
    assert "R1" in cast(dict[str, object], _document(board)["parts"])


def test_remove_with_merge_rewrites_the_topology(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    result = remove_ref(root, board, "R1", merge=("VIN", "MID"))
    document = _document(board)
    assert "R1" not in cast(dict[str, object], document["parts"])
    nets = _nets(document)
    assert "VIN" not in nets
    assert _pin_refs(nets["MID"]) == {("J9", "1"), ("R2", "1"), ("U1", "1")}
    assert result.parts == 3
    assert result.net_partition["MID"] == frozenset({("J9", "1"), ("R2", "1"), ("U1", "1")})


def test_remove_keep_nets_leaves_both_nets(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    result = remove_ref(root, board, "R2", keep_nets=True, dry_run=True)
    assert result.net_partition["MID"] == frozenset({("R1", "2"), ("U1", "1")})
    assert result.net_partition["OUT"] == frozenset({("U1", "2"), ("J9", "2")})
    assert "R2" in cast(dict[str, object], _document(board)["parts"])


def test_add_catalog_part_connects_explicit_pins(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    add_ref(
        root,
        board,
        "R3",
        variant="synth_resistor",
        pin_nets={"1": "OUT", "2": "GND"},
    )
    document = _document(board)
    assert cast(dict[str, object], document["parts"])["R3"] == "synth_resistor"
    nets = _nets(document)
    assert ("R3", "1") in _pin_refs(nets["OUT"])
    assert ("R3", "2") in _pin_refs(nets["GND"])


def test_add_local_part_updates_the_board_manifest(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    add_ref(
        root,
        board,
        "J8",
        local=True,
        value="HEADER",
        symbol="local:SYNTH_HEADER",
        footprint="local:CONN_1X02",
        pin_nets={"1": "OUT", "2": "GND"},
        no_connect=("3", "4", "5"),
    )
    manifest = (board / "board.yaml").read_text(encoding="utf-8")
    assert "local_parts: [J9, J8]" in manifest
    assert "J8" in cast(dict[str, object], _document(board)["parts"])


def test_add_duplicate_ref_fails(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    with pytest.raises(CircuitEditError, match="already in the circuit"):
        add_ref(root, board, "U1", variant="synth_opamp", pin_nets={})


def test_add_unknown_pin_fails(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    with pytest.raises(CircuitEditError, match=r"not in its pin map"):
        add_ref(root, board, "R3", variant="synth_resistor", pin_nets={"9": "OUT"})


def test_merge_nets_unions_and_drops_the_source(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    merge_nets(root, board, "MID", "OUT")
    nets = _nets(_document(board))
    assert "MID" not in nets
    assert _pin_refs(nets["OUT"]) == {
        ("R2", "2"),
        ("U1", "2"),
        ("J9", "2"),
        ("R1", "2"),
        ("R2", "1"),
        ("U1", "1"),
    }


def test_rename_net_reports_invariant_references(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    result = rename_net(root, board, "GND", "GNDX", dry_run=True)
    assert any(
        finding.path == "spec/invariants.yaml" and "GND" in finding.message
        for finding in result.findings
    )
    assert "GND" in _nets(_document(board))


def test_split_moves_the_named_pins(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    result = split_net(root, board, "OUT", "ADC_IN", [("J9", "2")], dry_run=True)
    assert result.net_partition["ADC_IN"] == frozenset({("J9", "2")})
    assert result.net_partition["OUT"] == frozenset({("R2", "2"), ("U1", "2")})
    assert "ADC_IN" not in _nets(_document(board))


def test_split_unknown_pin_fails(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    with pytest.raises(CircuitEditError, match=r"not on net"):
        split_net(root, board, "OUT", "ADC_IN", [("R1", "1")])


def test_removing_a_removed_part_fails_cleanly(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    remove_ref(root, board, "R1", merge=("VIN", "MID"))
    with pytest.raises(CircuitEditError, match="not in the circuit"):
        remove_ref(root, board, "R1", keep_nets=True)


def test_renaming_a_net_to_itself_is_a_no_op(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    result = rename_net(root, board, "GND", "GND", dry_run=True)
    assert result.net_partition["GND"] == frozenset({("U1", "4")})


def test_dry_run_leaves_every_file_untouched(tmp_path: Path) -> None:
    root, board = _workspace(tmp_path)
    circuit_before = _sha(board / CIRCUIT)
    schematic_before = _sha(board / "design" / "schematic.kicad_sch")
    result = remove_ref(root, board, "R1", merge=("VIN", "MID"), dry_run=True)
    assert result.dry_run is True
    assert _sha(board / CIRCUIT) == circuit_before
    assert _sha(board / "design" / "schematic.kicad_sch") == schematic_before
    assert not (board / "output").exists()


def test_cli_remove_dry_run_reports_sweep(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, _board = _workspace(tmp_path)
    monkeypatch.chdir(root)
    assert main(["circuit", "ref", "remove", "R1", "--merge", "VIN=MID", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out


def test_cli_remove_bridge_without_choice_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, _board = _workspace(tmp_path)
    monkeypatch.chdir(root)
    assert main(["circuit", "ref", "remove", "R1", "--dry-run"]) == 1
    err = capsys.readouterr().err
    assert "FAIL" in err
    assert "--merge" in err
