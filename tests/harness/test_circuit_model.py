from __future__ import annotations

import shutil
from pathlib import Path
from typing import cast

import pytest
import yaml

from harness.gates.circuit import CanonicalCircuit, CircuitError, load_circuit

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board"
CIRCUIT = Path("design") / "circuit.yaml"


def _repo(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "workspace"
    shutil.copytree(FIXTURE, root)
    board = root / BOARD
    manifest = board / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace("local_parts: []", "local_parts: [J9]")
    manifest.write_text(text, encoding="utf-8")
    return root, board


def _circuit(board_root: Path) -> dict[str, object]:
    raw = yaml.safe_load((board_root / CIRCUIT).read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return cast(dict[str, object], raw)


def _write(board_root: Path, document: dict[str, object]) -> None:
    (board_root / CIRCUIT).write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def test_loads_and_resolves_catalog_and_local_parts(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    circuit = load_circuit(root, board)
    assert isinstance(circuit, CanonicalCircuit)
    assert circuit.schema_version == 1
    assert list(circuit.parts) == ["J9", "R1", "R2", "U1"]
    assert circuit.parts["U1"].variant_id == "synth_opamp"
    assert circuit.parts["U1"].symbol == "local:SYNTH_OPAMP"
    assert circuit.parts["U1"].value == "SYNTH_OPAMP"
    assert circuit.parts["R2"].value == "20k"
    assert circuit.parts["J9"].variant_id is None
    assert circuit.parts["J9"].value == "HEADER_1X02"
    assert dict(circuit.parts["J9"].pin_map) == {str(n): str(n) for n in range(1, 6)}
    assert dict(circuit.parts["U1"].pin_map) == {str(n): str(n) for n in range(1, 6)}


def test_net_partition_and_no_connects(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    circuit = load_circuit(root, board)
    assert list(circuit.nets) == ["+5V", "GND", "MID", "OUT", "VIN"]
    assert circuit.nets["MID"] == (("R1", "2"), ("R2", "1"), ("U1", "1"))
    assert circuit.no_connects == frozenset({("U1", "5"), ("J9", "3"), ("J9", "4"), ("J9", "5")})
    assert dict(circuit.rails) == {"+5V": "pos", "GND": "gnd"}
    netlist = circuit.to_netlist()
    assert netlist.components["U1"] == frozenset(str(n) for n in range(1, 6))
    assert netlist.nets["OUT"] == frozenset({("R2", "2"), ("U1", "2"), ("J9", "2")})


def test_load_is_deterministic(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    first = load_circuit(root, board)
    second = load_circuit(root, board)
    assert first.to_netlist().canonical() == second.to_netlist().canonical()
    assert list(first.parts) == list(second.parts)
    assert list(first.nets) == list(second.nets)


def test_unknown_ref_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    document = _circuit(board)
    nets = cast(dict[str, list[dict[str, object]]], document["nets"])
    nets["VIN"].append({"ref": "U9", "pin": "1"})
    _write(board, document)
    with pytest.raises(CircuitError, match="not a declared part"):
        load_circuit(root, board)


def test_unknown_pin_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    document = _circuit(board)
    nets = cast(dict[str, list[dict[str, object]]], document["nets"])
    nets["VIN"].append({"ref": "U1", "pin": "9"})
    _write(board, document)
    with pytest.raises(CircuitError, match="not in its pin map"):
        load_circuit(root, board)


def test_pin_in_two_nets_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    document = _circuit(board)
    nets = cast(dict[str, list[dict[str, object]]], document["nets"])
    nets["OUT"].append({"ref": "U1", "pin": "1"})
    _write(board, document)
    with pytest.raises(CircuitError, match="is in nets"):
        load_circuit(root, board)


def test_duplicate_pin_in_one_net_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    document = _circuit(board)
    nets = cast(dict[str, list[dict[str, object]]], document["nets"])
    nets["MID"].append({"ref": "U1", "pin": 1})
    _write(board, document)
    with pytest.raises(CircuitError, match="is in nets"):
        load_circuit(root, board)


def test_unaccounted_pin_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    document = _circuit(board)
    document["no_connect"] = []
    _write(board, document)
    with pytest.raises(CircuitError, match="neither in a net nor marked no-connect"):
        load_circuit(root, board)


def test_pin_both_netted_and_no_connect_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    document = _circuit(board)
    no_connect = cast(list[dict[str, object]], document["no_connect"])
    no_connect.append({"ref": "R1", "pin": "1"})
    _write(board, document)
    with pytest.raises(CircuitError, match="both in net"):
        load_circuit(root, board)


def test_unknown_variant_fails(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    document = _circuit(board)
    parts = cast(dict[str, object], document["parts"])
    parts["R9"] = "does_not_exist"
    _write(board, document)
    with pytest.raises(CircuitError, match="does_not_exist"):
        load_circuit(root, board)


def test_local_part_must_be_declared(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    manifest = board / "board.yaml"
    text = manifest.read_text(encoding="utf-8").replace("local_parts: [J9]", "local_parts: []")
    manifest.write_text(text, encoding="utf-8")
    with pytest.raises(CircuitError, match=r"not declared in board.yaml local_parts"):
        load_circuit(root, board)


def test_rail_must_name_a_net(tmp_path: Path) -> None:
    root, board = _repo(tmp_path)
    document = _circuit(board)
    rails = cast(dict[str, object], document["rails"])
    rails["VSS"] = "gnd"
    _write(board, document)
    with pytest.raises(CircuitError, match="not a declared net"):
        load_circuit(root, board)
