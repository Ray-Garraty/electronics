from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest

from harness.gates.pcb import Point, parse_pcb
from harness.layout.board import strip_routing, write_tracks
from harness.layout.metrics import compute_routing_metrics
from harness.layout.optimize import optimize_board
from harness.layout.tools import load_board, pcbnew, save_board

FIXTURE_BOARD = (
    Path(__file__).parents[1]
    / "fixtures"
    / "workspace"
    / "boards"
    / "synth_board"
    / "design"
    / "board.kicad_pcb"
)
BASELINE_BOARD = (
    Path(__file__).resolve().parents[2] / "boards" / "ph_orp_ise" / "design" / "board.kicad_pcb"
)
NET = "OUT"


def _track(
    start: tuple[float, float], end: tuple[float, float], layer: str = "F.Cu"
) -> dict[str, object]:
    return {
        "net": NET,
        "start": list(start),
        "end": list(end),
        "width_mm": 0.4,
        "layer": layer,
    }


def _board(tmp_path: Path, tracks: list[dict[str, object]]) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    board = tmp_path / "board.kicad_pcb"
    shutil.copy2(FIXTURE_BOARD, board)
    strip_routing(board, board)
    write_tracks(board, tracks, board)
    return board


def _add_via(board: Path, position: tuple[float, float]) -> None:
    loaded = load_board(board)
    via = pcbnew().PCB_VIA(loaded)
    via.SetPosition(pcbnew().VECTOR2I_MM(*position))
    via.SetWidth(pcbnew().FromMM(1.2))
    via.SetDrill(pcbnew().FromMM(0.4))
    net = loaded.FindNet(NET)
    assert net is not None
    via.SetNet(net)
    loaded.Add(via)
    save_board(loaded, board)


def _run(board: Path, tmp_path: Path, verify=lambda _path: True, budget: int = 16):
    return optimize_board(
        board,
        tmp_path / "optimized.kicad_pcb",
        verify=verify,
        budget=budget,
    )


def _segments(path: Path):
    return parse_pcb(path.read_text(encoding="utf-8")).segments


def _metrics(path: Path):
    return compute_routing_metrics(parse_pcb(path.read_text(encoding="utf-8")))


def test_collinear_chain_is_merged(tmp_path: Path) -> None:
    board = _board(
        tmp_path,
        [_track((0, 0), (5, 0)), _track((5, 0), (10, 0))],
    )
    result = _run(board, tmp_path)
    assert result.after.length_mm == pytest.approx(10.0)
    assert len(_segments(result.board_path)) == 1


def test_duplicate_segment_is_removed(tmp_path: Path) -> None:
    board = _board(tmp_path, [_track((0, 0), (10, 0)), _track((10, 0), (0, 0))])
    result = _run(board, tmp_path)
    assert len(_segments(result.board_path)) == 1
    assert result.after.length_mm == pytest.approx(10.0)


def test_closed_loop_loses_one_edge(tmp_path: Path) -> None:
    board = _board(
        tmp_path,
        [
            _track((0, 0), (10, 0)),
            _track((10, 0), (5, 5)),
            _track((5, 5), (0, 0)),
        ],
    )
    before = _metrics(board)
    assert before.cycles == 1
    result = _run(board, tmp_path)
    assert result.after.cycles == 0
    assert result.after.length_mm < before.length_mm
    assert len(_segments(result.board_path)) <= 2


def test_multiple_cycles_are_all_removed(tmp_path: Path) -> None:
    board = _board(
        tmp_path,
        [
            _track((0, 0), (10, 0)),
            _track((10, 0), (5, 5)),
            _track((5, 5), (0, 0)),
            _track((20, 0), (30, 0)),
            _track((30, 0), (25, 5)),
            _track((25, 5), (20, 0)),
        ],
    )
    before = _metrics(board)
    assert before.cycles == 2
    result = _run(board, tmp_path)
    assert result.accepted >= 2
    assert result.after.cycles == 0
    assert result.after.reversals == 0


def test_dogleg_is_tautened_to_one_segment(tmp_path: Path) -> None:
    board = _board(
        tmp_path,
        [_track((0, 0), (5, 5)), _track((5, 5), (10, 0))],
    )
    result = _run(board, tmp_path)
    assert result.after.length_mm == pytest.approx(10.0)
    assert len(_segments(result.board_path)) == 1


def _point_segment_distance(point: Point, start: Point, end: Point) -> float:
    dx = end.x - start.x
    dy = end.y - start.y
    length_squared = dx * dx + dy * dy
    if length_squared == 0.0:
        return math.hypot(point.x - start.x, point.y - start.y)
    t = ((point.x - start.x) * dx + (point.y - start.y) * dy) / length_squared
    t = max(0.0, min(1.0, t))
    return math.hypot(point.x - (start.x + t * dx), point.y - (start.y + t * dy))


def test_obstacle_keeps_the_detour(tmp_path: Path) -> None:
    board = _board(
        tmp_path,
        [_track((0, 0), (5, 5)), _track((5, 5), (10, 0))],
    )
    obstacle = Point(5.0, 0.0)

    def verify(path: Path) -> bool:
        return all(
            _point_segment_distance(obstacle, segment.start, segment.end) > 1.0
            for segment in _segments(path)
        )

    result = _run(board, tmp_path, verify=verify)
    assert len(_segments(result.board_path)) == 2
    assert result.after.length_mm == pytest.approx(2 * math.hypot(5.0, 5.0))


def test_layer_move_removes_a_via(tmp_path: Path) -> None:
    board = _board(
        tmp_path,
        [_track((0, 0), (5, 0), "F.Cu"), _track((5, 0), (10, 0), "B.Cu")],
    )
    _add_via(board, (5.0, 0.0))
    before = _metrics(board)
    assert before.vias == 1
    result = _run(board, tmp_path)
    assert result.after.vias == 0
    assert result.after.length_mm == pytest.approx(before.length_mm)
    assert len(_segments(result.board_path)) <= 2


def test_via_relocation_shortens_adjacent_copper(tmp_path: Path) -> None:
    board = _board(
        tmp_path,
        [_track((0, 0), (5, 5), "F.Cu"), _track((5, 5), (10, 5), "F.Cu")],
    )
    _add_via(board, (5.0, 5.0))
    before = _metrics(board)
    result = _run(board, tmp_path)
    assert result.after.vias == 1
    assert result.after.length_mm < before.length_mm
    assert len(_segments(result.board_path)) == 1


def test_optimizer_is_deterministic(tmp_path: Path) -> None:
    tracks = [
        _track((0, 0), (5, 5)),
        _track((5, 5), (10, 0)),
        _track((0, 10), (5, 10)),
    ]
    first = _run(_board(tmp_path / "a", tracks), tmp_path / "a")
    second = _run(_board(tmp_path / "b", tracks), tmp_path / "b")

    def shape(path: Path) -> list[tuple[float, float, float, float, str]]:
        return sorted(
            (segment.start.x, segment.start.y, segment.end.x, segment.end.y, segment.layer)
            for segment in _segments(path)
        )

    assert shape(first.board_path) == shape(second.board_path)


def test_zero_budget_is_a_no_op(tmp_path: Path) -> None:
    board = _board(tmp_path, [_track((0, 0), (5, 0)), _track((5, 0), (10, 0))])
    result = _run(board, tmp_path, budget=0)
    assert result.accepted == 0
    assert len(_segments(result.board_path)) == 2


def test_optimizer_reaches_no_progress_before_budget(tmp_path: Path) -> None:
    board = _board(
        tmp_path,
        [
            _track((0, 0), (5, 0)),
            _track((5, 0), (10, 0)),
            _track((0, 10), (5, 10)),
        ],
    )
    first = _run(board, tmp_path / "first", budget=100)
    assert 0 < first.accepted < 100
    second = _run(first.board_path, tmp_path / "second", budget=100)
    assert second.accepted == 0


@pytest.mark.skipif(not BASELINE_BOARD.is_file(), reason="acceptance board is absent")
def test_promoted_baseline_keeps_vias_and_does_not_grow(tmp_path: Path) -> None:
    board = tmp_path / "baseline.kicad_pcb"
    shutil.copy2(BASELINE_BOARD, board)
    result = _run(board, tmp_path)
    assert result.after.vias <= result.before.vias
    assert result.after.length_mm <= result.before.length_mm + 1e-6
    assert result.after.cycles == 0
    assert result.after.reversals == 0
