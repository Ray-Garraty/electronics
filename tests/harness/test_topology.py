from __future__ import annotations

from pathlib import Path

import pytest

from harness.gates.invariants import Invariant, Invariants
from harness.gates.pcb import Footprint, Pad, Pcb, Point, Segment
from harness.layout.topology import (
    RingSpec,
    TopologyError,
    guard_ring_spec,
    plan_guard_ring,
    plan_tie_stubs,
    snap_dangling_ends,
)


def _pad(ref: str, number: str, net: str, position: tuple[float, float]) -> Pad:
    x, y = position
    return Pad(
        number=number,
        net=net,
        position=Point(x, y),
        size=(1.0, 0.6),
        through_hole=False,
    )


def _pcb(footprints: tuple[Footprint, ...], size: float = 10.0) -> Pcb:
    return Pcb(
        footprints=footprints,
        segments=(),
        vias=(),
        zones=(),
        outline=(
            Segment(
                start=Point(0.0, 0.0), end=Point(size, 0.0), width=0.0, layer="Edge.Cuts", net=""
            ),
            Segment(
                start=Point(size, 0.0), end=Point(size, size), width=0.0, layer="Edge.Cuts", net=""
            ),
            Segment(
                start=Point(size, size), end=Point(0.0, size), width=0.0, layer="Edge.Cuts", net=""
            ),
            Segment(
                start=Point(0.0, size), end=Point(0.0, 0.0), width=0.0, layer="Edge.Cuts", net=""
            ),
        ),
    )


def _footprint(reference: str, pads: tuple[Pad, ...]) -> Footprint:
    return Footprint(
        reference=reference,
        lib_id="local:test",
        position=Point(0.0, 0.0),
        pads=pads,
        value="",
    )


def _spec() -> RingSpec:
    invariant = Invariant(
        id="INV-020",
        ts_clause="TS",
        statement="ring",
        phase="layout",
        check="geometry_ring",
        target={"around_net": "VIN_BUF", "ring_net": "VOUT_A", "closure": True},
        params={"gap_mm": 0.2},
    )
    return guard_ring_spec(Invariants(schema_version=1, items=(invariant,)))


def test_guard_ring_spec_reads_invariant() -> None:
    spec = _spec()
    assert spec is not None
    assert spec.around_net == "VIN_BUF"
    assert spec.ring_net == "VOUT_A"
    assert spec.gap_mm == 0.2


def test_plan_builds_closed_ring_with_stub() -> None:
    pcb = _pcb(
        (
            _footprint("R4", (_pad("R4", "2", "VIN_BUF", (2.0, 5.0)),)),
            _footprint("U1", (_pad("U1", "1", "VOUT_A", (3.5, 5.0)),)),
        )
    )
    tracks = plan_guard_ring(pcb, _spec(), min_width_mm=0.2, min_clearance_mm=0.14)
    assert len(tracks) == 5
    loop = tracks[:4]
    assert all(track.net == "VOUT_A" for track in tracks)
    assert all(track.width_mm == 0.2 for track in tracks)
    for index, track in enumerate(loop):
        assert track.end == loop[(index + 1) % 4].start
    stub = tracks[4]
    assert stub.start == (3.5, 5.0)


def test_plan_requires_ring_pad() -> None:
    pcb = _pcb((_footprint("R4", (_pad("R4", "2", "VIN_BUF", (2.0, 5.0)),)),))
    with pytest.raises(TopologyError, match="ring net"):
        plan_guard_ring(pcb, _spec(), min_width_mm=0.2, min_clearance_mm=0.14)


def test_plan_fails_on_tiny_board() -> None:
    pcb = _pcb(
        (
            _footprint("R4", (_pad("R4", "2", "VIN_BUF", (2.0, 2.0)),)),
            _footprint("U1", (_pad("U1", "1", "VOUT_A", (2.5, 2.0)),)),
        ),
        size=3.0,
    )
    with pytest.raises(TopologyError, match="no clearance-clean guard ring"):
        plan_guard_ring(pcb, _spec(), min_width_mm=0.2, min_clearance_mm=0.14)


def test_plan_clears_foreign_pad() -> None:
    pcb = _pcb(
        (
            _footprint("R4", (_pad("R4", "2", "VIN_BUF", (3.0, 5.0)),)),
            _footprint("U1", (_pad("U1", "1", "VOUT_A", (4.5, 5.0)),)),
            _footprint("R1", (_pad("R1", "1", "AGND", (6.0, 5.0)),)),
        )
    )
    tracks = plan_guard_ring(pcb, _spec(), min_width_mm=0.2, min_clearance_mm=0.14)
    for track in tracks[:4]:
        for point in (track.start, track.end):
            assert point[0] < 6.0


def test_plan_tie_stubs_escape_in_opposite_directions() -> None:
    pcb = _pcb(
        (
            Footprint(
                reference="NT1",
                lib_id="local:NET_TIE",
                position=Point(0.0, 0.0),
                pads=(
                    Pad("1", "AGND", Point(0.0, 0.0), (0.5, 0.5), False),
                    Pad("2", "DGND", Point(0.5, 0.0), (0.5, 0.5), False),
                ),
                value="NET_TIE",
            ),
        )
    )
    stubs = plan_tie_stubs(pcb, "NT1", ("AGND", "DGND"), min_width_mm=0.2)
    assert [stub.net for stub in stubs] == ["AGND", "DGND"]
    assert stubs[0].end[0] < stubs[0].start[0]
    assert stubs[1].end[0] > stubs[1].start[0]


def test_snap_dangling_end_moves_to_same_net_endpoint(tmp_path: Path) -> None:
    import shutil

    from harness.layout.single_layer import __file__ as _single_layer_file  # noqa: F401
    from harness.layout.tools import load_board, pcbnew, save_board

    fixture = (
        Path(__file__).parents[1]
        / "fixtures"
        / "workspace"
        / "boards"
        / "synth_board"
        / "design"
        / "board.kicad_pcb"
    )
    board_path = tmp_path / "board.kicad_pcb"
    shutil.copy2(fixture, board_path)
    module = pcbnew()
    board = load_board(board_path)
    net = board.FindNet("GND")
    anchor = module.PCB_TRACK(board)
    anchor.SetLayer(module.F_Cu)
    anchor.SetWidth(module.FromMM(0.2))
    anchor.SetNet(net)
    anchor.SetStart(module.VECTOR2I_MM(5.0, 5.0))
    anchor.SetEnd(module.VECTOR2I_MM(6.0, 5.0))
    board.Add(anchor)
    dangling = module.PCB_TRACK(board)
    dangling.SetLayer(module.F_Cu)
    dangling.SetWidth(module.FromMM(0.2))
    dangling.SetNet(net)
    dangling.SetStart(module.VECTOR2I_MM(5.0, 6.0))
    dangling.SetEnd(module.VECTOR2I_MM(5.0, 6.6))
    board.Add(dangling)
    save_board(board, board_path)
    assert snap_dangling_ends(board_path, board_path) >= 1
    fixed = load_board(board_path)
    ends = {
        (round(track.GetStart().x / 1e6, 3), round(track.GetStart().y / 1e6, 3))
        for track in fixed.GetTracks()
    } | {
        (round(track.GetEnd().x / 1e6, 3), round(track.GetEnd().y / 1e6, 3))
        for track in fixed.GetTracks()
    }
    assert (5.0, 6.6) not in ends
