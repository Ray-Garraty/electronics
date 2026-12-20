from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.layout.board import apply_placement, parse_tracks, strip_routing, write_tracks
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
