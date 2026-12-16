from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

import harness.layout.route as route_module
from harness.gates.invariants import Invariants, load_invariants
from harness.gates.layout import check_layout_invariants
from harness.gates.pcb import parse_pcb
from harness.layout.board import strip_routing
from harness.layout.route import route_board
from harness.layout.tie import (
    TieBoundary,
    TieError,
    TieSpec,
    load_tie_spec,
    restore_tie,
    split_tie,
)
from harness.layout.tools import load_board, pcbnew, save_board

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
BOARD = FIXTURE / "boards" / "synth_board"


def _spec(boundary: TieBoundary) -> TieSpec:
    return TieSpec(
        invariant_id="INV-TIE",
        net="GND",
        source_ref="J1",
        source_pin="5",
        sink_ref="U1",
        sink_pin="5",
        count=1,
        boundary=boundary,
        zone=None,
        grid_mm=1.0,
        clearance_mm=0.2,
        min_width_mm=0.2,
        edge_clearance_mm=0.5,
        boundary_source="test",
    )


def _stripped_board(tmp_path: Path) -> Path:
    board = tmp_path / "board.kicad_pcb"
    shutil.copy2(BOARD / "design" / "board.kicad_pcb", board)
    strip_routing(board, board)
    return board


def _pads_by_net(path: Path) -> dict[str, set[tuple[str, str]]]:
    return parse_pcb(path.read_text(encoding="utf-8")).net_pads()


def _install_tie_artifacts(root: Path, zone: tuple[float, float, float, float]) -> None:
    (root / "spec" / "invariants.yaml").write_text(
        "schema_version: 1\n"
        "invariants:\n"
        "  - id: INV-021\n"
        '    ts_clause: "TS §1.6"\n'
        "    statement: one ground tie\n"
        "    phase: layout\n"
        "    check: single_ground_tie\n"
        "    target:\n"
        "      net: GND\n"
        '      from: {ref: J1, pin: "5"}\n'
        '      to: {ref: U1, pin: "5"}\n'
        "    params:\n"
        "      count: 1\n",
        encoding="utf-8",
    )
    (root / "design" / "placement.yaml").write_text(
        "schema_version: 1\n"
        "grid_mm: 1.0\n"
        "edge_clearance_mm: 0.5\n"
        "zones:\n"
        f"  tie: [{zone[0]}, {zone[1]}, {zone[2]}, {zone[3]}]\n",
        encoding="utf-8",
    )
    (root / "design" / "machine_constraints.json").write_text(
        json.dumps(
            {
                "derived": {
                    "min_clearance_mm": 0.25,
                    "min_width_mm": 0.3,
                    "min_annular_ring_mm": 0.2,
                    "drill_diameters_mm": [0.4],
                }
            }
        ),
        encoding="utf-8",
    )


def test_split_creates_two_nets_and_virtual_tie(tmp_path: Path) -> None:
    board = _stripped_board(tmp_path)
    split = tmp_path / "split.kicad_pcb"
    placement = split_tie(board, split, _spec(TieBoundary("x", 30.0, 0.5, 39.5)))
    pcb = parse_pcb(split.read_text(encoding="utf-8"))
    tie = pcb.footprint("#TIE1")
    assert tie is not None
    assert {pad.net for pad in tie.pads} == set(placement.nets)
    assert len(tie.pads) == 2
    pads = _pads_by_net(split)
    assert pads[placement.nets[0]] == {("J1", "5"), ("#TIE1", "1")}
    assert pads[placement.nets[1]] == {("U1", "5"), ("#TIE1", "2")}
    assert "GND" not in pads


def test_restore_returns_one_net_and_one_bridge(tmp_path: Path) -> None:
    board = _stripped_board(tmp_path)
    split = tmp_path / "split.kicad_pcb"
    placement = split_tie(board, split, _spec(TieBoundary("x", 30.0, 0.5, 39.5)))
    restored = tmp_path / "restored.kicad_pcb"
    length = restore_tie(split, restored, placement)
    pcb = parse_pcb(restored.read_text(encoding="utf-8"))
    assert pcb.footprint("#TIE1") is None
    assert not any(reference.startswith("#") for reference in (f.reference for f in pcb.footprints))
    pads = _pads_by_net(restored)
    assert pads["GND"] == {("J1", "5"), ("U1", "5")}
    assert not any(name in pads for name in placement.nets)
    assert len(pcb.segments) == 1
    bridge = pcb.segments[0]
    assert bridge.net == "GND"
    assert bridge.layer == "F.Cu"
    assert bridge.width == pytest.approx(placement.width_mm)
    assert {(bridge.start.x, bridge.start.y), (bridge.end.x, bridge.end.y)} == set(placement.pads)
    assert length == pytest.approx(2 * (placement.pad_size_mm / 2 + 0.2 / 2 + 0.01))


def test_split_fails_when_no_legal_tie_point(tmp_path: Path) -> None:
    board = _stripped_board(tmp_path)
    with pytest.raises(TieError, match="no legal tie point"):
        split_tie(
            board,
            tmp_path / "split.kicad_pcb",
            _spec(TieBoundary("x", 100.0, 0.5, 39.5)),
        )


def test_tie_pads_leave_room_for_the_bridge(tmp_path: Path) -> None:
    board = _stripped_board(tmp_path)
    spec = _spec(TieBoundary("x", 30.0, 0.5, 39.5))
    placement = split_tie(board, tmp_path / "split.kicad_pcb", spec)
    assert placement.pad_size_mm > placement.width_mm
    assert placement.pad_size_mm >= placement.width_mm + 2 * spec.clearance_mm - 1e-9
    tie = parse_pcb((tmp_path / "split.kicad_pcb").read_text(encoding="utf-8")).footprint("#TIE1")
    assert tie is not None
    assert all(max(pad.size) == pytest.approx(placement.pad_size_mm) for pad in tie.pads)


def test_tie_point_prefers_the_corridor_center(tmp_path: Path) -> None:
    board = _stripped_board(tmp_path)
    spec = replace(
        _spec(TieBoundary("x", 30.0, 0.5, 39.5)),
        zone=(28.0, 10.0, 32.0, 30.0),
    )
    placement = split_tie(board, tmp_path / "split.kicad_pcb", spec)
    assert placement.tie_point == pytest.approx((30.0, 20.0))


def test_load_tie_spec_derives_boundary_from_zone(tmp_path: Path) -> None:
    root = tmp_path / "synth_board"
    shutil.copytree(BOARD, root)
    _install_tie_artifacts(root, (28.0, 10.0, 32.0, 30.0))
    spec = load_tie_spec(root)
    assert spec is not None
    assert spec.boundary_source == "zone"
    assert spec.boundary == TieBoundary("x", 30.0, 10.0, 30.0)
    assert spec.zone == (28.0, 10.0, 32.0, 30.0)
    assert (spec.clearance_mm, spec.min_width_mm) == (0.25, 0.3)


def test_load_tie_spec_uses_effective_width_override(tmp_path: Path) -> None:
    root = tmp_path / "synth_board"
    shutil.copytree(BOARD, root)
    _install_tie_artifacts(root, (28.0, 10.0, 32.0, 30.0))
    constraints = root / "design" / "machine_constraints.json"
    document = json.loads(constraints.read_text(encoding="utf-8"))
    document["derived"]["min_width_mm"] = 0.2
    document["derived"]["min_track_width_override_mm"] = 0.3
    constraints.write_text(json.dumps(document), encoding="utf-8")
    spec = load_tie_spec(root)
    assert spec is not None
    assert spec.min_width_mm == pytest.approx(0.3)


def test_load_tie_spec_returns_none_without_invariant(tmp_path: Path) -> None:
    root = tmp_path / "synth_board"
    shutil.copytree(BOARD, root)
    assert load_tie_spec(root) is None


def _connect_temporary_nets(board_path: Path, _ses_path: Path, output_path: Path) -> None:
    board = load_board(board_path)
    module = pcbnew()
    tie = board.FindFootprintByReference("#TIE1")
    if tie is None:
        raise AssertionError("split board has no #TIE1")
    virtual = {pad.GetNetname(): pad.GetPosition() for pad in tie.Pads()}
    for footprint in board.GetFootprints():
        if footprint.GetReference() == "#TIE1":
            continue
        for pad in footprint.Pads():
            name = pad.GetNetname()
            if name not in virtual:
                continue
            track = module.PCB_TRACK(board)
            track.SetLayer(module.F_Cu)
            track.SetWidth(module.FromMM(0.3))
            track.SetNet(board.FindNet(name))
            track.SetStart(pad.GetPosition())
            track.SetEnd(virtual[name])
            board.Add(track)
    save_board(board, output_path)


def test_route_board_splits_restores_and_passes_tie_invariant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "synth_board"
    shutil.copytree(BOARD, root)
    _install_tie_artifacts(root, (28.0, 10.0, 32.0, 30.0))

    def _fake_run(*_args: object, **_kwargs: object) -> tuple[int, int]:
        return (0, 0)

    monkeypatch.setattr(route_module, "run_freerouting", _fake_run)
    monkeypatch.setattr(route_module, "import_ses", _connect_temporary_nets)
    result = route_board(
        root / "design" / "board.kicad_pcb",
        root,
        tmp_path / "work",
        passes=1,
        cache=False,
    )
    assert result.tie_split is True
    assert result.tie_nets == ("GND_TIE_A", "GND_TIE_B")
    assert result.boundary_crossings == 1
    pcb = parse_pcb(result.board_path.read_text(encoding="utf-8"))
    assert pcb.footprint("#TIE1") is None
    pads = pcb.net_pads()
    assert not any(name in pads for name in result.tie_nets or ())
    invariants = load_invariants(root)
    tie = tuple(item for item in invariants.items if item.check == "single_ground_tie")
    assert tie
    check_layout_invariants(Invariants(schema_version=1, items=tie), pcb)
