from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from harness.layout.tools import LayoutToolError, load_board, pcbnew, save_board


@dataclass(frozen=True)
class TrackSpec:
    net: str
    start: tuple[float, float]
    end: tuple[float, float]
    width_mm: float = 0.4
    layer: str = "F.Cu"


def _footprint(board: Any, reference: str) -> Any:
    footprint = board.FindFootprintByReference(reference)
    if footprint is None:
        raise LayoutToolError(f"board has no footprint '{reference}'")
    return footprint


def strip_routing(board_path: Path, output_path: Path) -> int:
    board = load_board(board_path)
    tracks = list(board.GetTracks())
    for track in tracks:
        board.RemoveNative(track)
    save_board(board, output_path)
    return len(tracks)


def apply_placement(
    board_path: Path,
    moves: Mapping[str, tuple[float, float, float]],
    output_path: Path,
) -> int:
    module = pcbnew()
    board = load_board(board_path)
    for reference, (x_mm, y_mm, rotation_deg) in moves.items():
        footprint = _footprint(board, reference)
        footprint.SetPosition(module.VECTOR2I_MM(x_mm, y_mm))
        footprint.SetOrientationDegrees(rotation_deg)
    save_board(board, output_path)
    return len(moves)


def _layer(module: Any, name: str) -> Any:
    if name == "F.Cu":
        return module.F_Cu
    if name == "B.Cu":
        return module.B_Cu
    raise LayoutToolError(f"unsupported track layer '{name}'; use F.Cu or B.Cu")


def _spec(value: object, index: int) -> TrackSpec:
    if not isinstance(value, Mapping):
        raise LayoutToolError(f"track[{index}] must be a mapping")
    record = cast(Mapping[str, object], value)
    net = record.get("net")
    start = record.get("start")
    end = record.get("end")
    if not isinstance(net, str) or not net:
        raise LayoutToolError(f"track[{index}].net must be a non-empty string")
    start_values = cast(list[object], start) if isinstance(start, list) else None
    end_values = cast(list[object], end) if isinstance(end, list) else None
    if (
        start_values is None
        or len(start_values) != 2
        or not all(
            isinstance(item, int | float) and not isinstance(item, bool) for item in start_values
        )
    ):
        raise LayoutToolError(f"track[{index}].start must be [x, y]")
    if (
        end_values is None
        or len(end_values) != 2
        or not all(
            isinstance(item, int | float) and not isinstance(item, bool) for item in end_values
        )
    ):
        raise LayoutToolError(f"track[{index}].end must be [x, y]")
    width = record.get("width_mm", 0.4)
    layer = record.get("layer", "F.Cu")
    if not isinstance(width, int | float) or isinstance(width, bool) or width <= 0:
        raise LayoutToolError(f"track[{index}].width_mm must be a positive number")
    if not isinstance(layer, str):
        raise LayoutToolError(f"track[{index}].layer must be a string")
    return TrackSpec(
        net=net,
        start=(
            float(cast(int | float, start_values[0])),
            float(cast(int | float, start_values[1])),
        ),
        end=(float(cast(int | float, end_values[0])), float(cast(int | float, end_values[1]))),
        width_mm=float(width),
        layer=layer,
    )


def parse_tracks(document: object) -> list[TrackSpec]:
    if not isinstance(document, list):
        raise LayoutToolError("tracks document must be a list")
    items = cast(list[object], document)
    return [_spec(item, index) for index, item in enumerate(items)]


def write_tracks(board_path: Path, document: object, output_path: Path) -> int:
    module = pcbnew()
    board = load_board(board_path)
    specs = parse_tracks(document)
    for spec in specs:
        net = board.FindNet(spec.net)
        if net is None:
            raise LayoutToolError(f"board has no net '{spec.net}'")
        track = module.PCB_TRACK(board)
        track.SetLayer(_layer(module, spec.layer))
        track.SetWidth(module.FromMM(spec.width_mm))
        track.SetNet(net)
        track.SetStart(module.VECTOR2I_MM(*spec.start))
        track.SetEnd(module.VECTOR2I_MM(*spec.end))
        board.Add(track)
    save_board(board, output_path)
    return len(specs)
