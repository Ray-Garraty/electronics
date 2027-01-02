from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.gates.circuit import load_circuit_document
from harness.layout.board import (
    add_missing_footprints,
    apply_placement,
    parse_tracks,
    remove_unexpected_footprints,
    replace_mismatched_footprints,
    strip_routing,
    sync_footprint_nets,
    write_tracks,
)
from harness.layout.route import run_freerouting
from harness.layout.search import load_candidates
from harness.layout.tools import LayoutToolError, pcbnew

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = Path("boards") / "synth_board" / "design" / "board.kicad_pcb"


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    return root


def _tracks(path: Path) -> int:
    board = pcbnew().LoadBoard(str(path))
    return len(list(board.GetTracks()))


def test_apply_placement_moves_footprint(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    output = tmp_path / "placed.kicad_pcb"
    assert apply_placement(root / BOARD, {"R4": (40.0, 25.0, 90.0)}, output) == 1
    board = pcbnew().LoadBoard(str(output))
    footprint = board.FindFootprintByReference("R4")
    assert footprint is not None
    assert round(footprint.GetPosition().x / 1e6, 3) == 40.0
    assert round(footprint.GetPosition().y / 1e6, 3) == 25.0
    assert round(footprint.GetOrientationDegrees(), 3) == 90.0


def test_apply_placement_rejects_unknown_reference(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    with pytest.raises(LayoutToolError, match="R999"):
        apply_placement(root / BOARD, {"R999": (1.0, 2.0, 0.0)}, tmp_path / "out.kicad_pcb")


def _addition_circuit(root: Path, document: dict[str, object]):
    return load_circuit_document(root, root / "boards" / "synth_board", document)


def test_add_missing_footprints_copies_embedded_snapshot(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    board_root = root / "boards" / "synth_board"
    circuit = _addition_circuit(
        root,
        {
            "schema_version": 1,
            "title": "Add R3",
            "parts": {"R3": {"variant": "synth_resistor", "value": "10k"}},
            "nets": {
                "MID": [{"ref": "R3", "pin": "1"}],
                "OUT": [{"ref": "R3", "pin": "2"}],
            },
        },
    )
    output = tmp_path / "added.kicad_pcb"
    added = add_missing_footprints(
        board_root / "design" / "board.kicad_pcb",
        circuit,
        {"R3": (10.0, 12.0, 90.0)},
        output,
    )
    assert added == ("R3",)
    original = pcbnew().LoadBoard(str(board_root / "design" / "board.kicad_pcb"))
    assert original.FindFootprintByReference("R3") is None
    board = pcbnew().LoadBoard(str(output))
    footprint = board.FindFootprintByReference("R3")
    assert footprint is not None
    assert footprint.GetFPIDAsString() == "local:R-0402"
    assert footprint.GetValue() == "10k"
    module = pcbnew()
    assert round(module.ToMM(footprint.GetPosition().x), 3) == 10.0
    assert round(module.ToMM(footprint.GetPosition().y), 3) == 12.0
    assert footprint.GetOrientationDegrees() == 90.0
    assert {pad.GetNumber(): pad.GetNetname() for pad in footprint.Pads()} == {
        "1": "MID",
        "2": "OUT",
    }


def test_add_missing_footprints_requires_move_for_new_ref(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    circuit = _addition_circuit(
        root,
        {
            "schema_version": 1,
            "title": "Add R3",
            "parts": {"R3": "synth_resistor"},
            "nets": {
                "MID": [{"ref": "R3", "pin": "1"}],
                "OUT": [{"ref": "R3", "pin": "2"}],
            },
        },
    )
    with pytest.raises(LayoutToolError, match="R3"):
        add_missing_footprints(
            root / "boards" / "synth_board" / "design" / "board.kicad_pcb",
            circuit,
            {},
            tmp_path / "out.kicad_pcb",
        )


def test_add_missing_footprints_fails_closed_without_template(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    circuit = _addition_circuit(
        root,
        {
            "schema_version": 1,
            "title": "Add J2",
            "parts": {"J2": "synth_header_alt"},
            "nets": {
                "VIN": [{"ref": "J2", "pin": "1"}],
                "MID": [{"ref": "J2", "pin": "2"}],
                "OUT": [{"ref": "J2", "pin": "3"}],
                "+5V": [{"ref": "J2", "pin": "4"}],
                "GND": [{"ref": "J2", "pin": "5"}],
            },
        },
    )
    with pytest.raises(LayoutToolError, match=r"local:PIN-2\.54-ALT"):
        add_missing_footprints(
            root / "boards" / "synth_board" / "design" / "board.kicad_pcb",
            circuit,
            {"J2": (10.0, 12.0, 0.0)},
            tmp_path / "out.kicad_pcb",
        )


def test_remove_unexpected_footprints_prunes_refs_absent_from_circuit(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    circuit = _addition_circuit(
        root,
        {
            "schema_version": 1,
            "title": "Prune stale refs",
            "parts": {"R4": "synth_resistor"},
            "nets": {
                "MID": [{"ref": "R4", "pin": "1"}],
                "OUT": [{"ref": "R4", "pin": "2"}],
            },
        },
    )
    source = root / BOARD
    output = tmp_path / "pruned.kicad_pcb"
    removed = remove_unexpected_footprints(source, circuit, output)
    assert removed == ("J1", "U1")
    board = pcbnew().LoadBoard(str(output))
    assert board.FindFootprintByReference("R4") is not None
    assert board.FindFootprintByReference("J1") is None
    assert board.FindFootprintByReference("U1") is None


def test_sync_footprint_nets_reassigns_pad_nets_from_circuit(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    circuit = _addition_circuit(
        root,
        {
            "schema_version": 1,
            "title": "Sync R4 nets",
            "parts": {"R4": "synth_resistor"},
            "nets": {
                "SYNC_A": [{"ref": "R4", "pin": "1"}],
                "SYNC_B": [{"ref": "R4", "pin": "2"}],
            },
        },
    )
    source = root / BOARD
    output = tmp_path / "synced.kicad_pcb"
    assert sync_footprint_nets(source, circuit, output) > 0
    board = pcbnew().LoadBoard(str(output))
    footprint = board.FindFootprintByReference("R4")
    assert footprint is not None
    assert {pad.GetNumber(): pad.GetNetname() for pad in footprint.Pads()} == {
        "1": "SYNC_A",
        "2": "SYNC_B",
    }


def test_replace_mismatched_footprints_swaps_template_and_preserves_placement(
    tmp_path: Path,
) -> None:
    root = _workspace(tmp_path)
    circuit = _addition_circuit(
        root,
        {
            "schema_version": 1,
            "title": "Replace R4 footprint",
            "parts": {"R4": "synth_opamp"},
            "nets": {
                "A": [{"ref": "R4", "pin": "1"}],
                "B": [{"ref": "R4", "pin": "2"}],
                "C": [{"ref": "R4", "pin": "3"}],
                "D": [{"ref": "R4", "pin": "4"}],
                "E": [{"ref": "R4", "pin": "5"}],
            },
        },
    )
    source = root / BOARD
    original = pcbnew().LoadBoard(str(source))
    before = original.FindFootprintByReference("R4")
    assert before is not None
    before_pos = (round(before.GetPosition().x / 1e6, 3), round(before.GetPosition().y / 1e6, 3))
    output = tmp_path / "replaced.kicad_pcb"
    assert replace_mismatched_footprints(source, circuit, output) == ("R4",)
    board = pcbnew().LoadBoard(str(output))
    footprint = board.FindFootprintByReference("R4")
    assert footprint is not None
    assert footprint.GetFPIDAsString() == "local:SOT-23-5"
    assert {pad.GetNumber(): pad.GetNetname() for pad in footprint.Pads()} == {
        "1": "A",
        "2": "B",
        "3": "C",
        "4": "D",
        "5": "E",
    }
    assert (
        round(footprint.GetPosition().x / 1e6, 3),
        round(footprint.GetPosition().y / 1e6, 3),
    ) == before_pos


def test_strip_routing_removes_tracks(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    source = root / BOARD
    assert _tracks(source) > 0
    output = tmp_path / "stripped.kicad_pcb"
    assert strip_routing(source, output) == _tracks(source)
    assert _tracks(output) == 0


def test_parse_tracks_validates_document() -> None:
    specs = parse_tracks(
        [
            {"net": "AIN0", "start": [1, 2], "end": [3, 4]},
            {"net": "GND", "start": [0, 0], "end": [1, 0], "width_mm": 0.5, "layer": "B.Cu"},
        ]
    )
    assert specs[0].width_mm == 0.4
    assert specs[1].layer == "B.Cu"
    with pytest.raises(LayoutToolError, match="start"):
        parse_tracks([{"net": "AIN0", "start": [1], "end": [3, 4]}])


def test_write_tracks_adds_segments(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    source = root / BOARD
    output = tmp_path / "tracks.kicad_pcb"
    before = _tracks(source)
    assert write_tracks(source, [{"net": "AIN0", "start": [1, 2], "end": [3, 4]}], output) == 1
    board = pcbnew().LoadBoard(str(output))
    assert len(list(board.GetTracks())) == before + 1
    assert any(track.GetNetname() == "AIN0" for track in board.GetTracks())


def test_write_tracks_adds_vias(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    source = root / BOARD
    output = tmp_path / "vias.kicad_pcb"
    before = _tracks(source)
    document = [{"net": "GND", "via": True, "at": [5, 6], "diameter_mm": 1.2, "drill_mm": 0.4}]
    assert write_tracks(source, document, output) == 1
    board = pcbnew().LoadBoard(str(output))
    assert len(list(board.GetTracks())) == before + 1
    vias = [track for track in board.GetTracks() if track.GetClass() == "PCB_VIA"]
    assert any(via.GetNetname() == "GND" for via in vias)


def test_load_candidates_rejects_bad_entry(tmp_path: Path) -> None:
    path = tmp_path / "candidates.json"
    path.write_text(json.dumps({"a": {"R4": [1, 2]}, "b": {"R4": [1]}}), encoding="utf-8")
    with pytest.raises(LayoutToolError, match="R4"):
        load_candidates(path)


def test_run_freerouting_parses_outcome(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dsn = tmp_path / "board.dsn"
    dsn.write_text("(pcb)", encoding="utf-8")
    ses = tmp_path / "board.ses"
    log = tmp_path / "freerouting.log"
    monkeypatch.setattr("harness.layout.route.find_freerouting", lambda: "freerouting")

    class Completed:
        returncode = 0
        stdout = "final score: 10.0 (3 unrouted and 0 violations)\n"
        stderr = ""

    def fake_run(command: list[str], **_: object) -> Completed:
        assert "--gui.enabled=false" in command
        Path(command[command.index("-do") + 1]).write_text("(session)", encoding="utf-8")
        return Completed()

    monkeypatch.setattr("harness.layout.route.subprocess.run", fake_run)
    assert run_freerouting(dsn, ses, 10, log) == (3, 0)
    assert "3 unrouted" in log.read_text(encoding="utf-8")


def test_run_freerouting_reports_missing_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dsn = tmp_path / "board.dsn"
    dsn.write_text("(pcb)", encoding="utf-8")
    monkeypatch.setattr("harness.layout.route.find_freerouting", lambda: "freerouting")

    class Completed:
        returncode = 0
        stdout = "final score: 10.0 (0 unrouted and 0 violations)\n"
        stderr = ""

    monkeypatch.setattr("harness.layout.route.subprocess.run", lambda command, **_: Completed())
    with pytest.raises(LayoutToolError, match="session"):
        run_freerouting(dsn, tmp_path / "board.ses", 10, tmp_path / "log")
