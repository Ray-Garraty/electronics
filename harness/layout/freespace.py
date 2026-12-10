from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from harness.layout.tools import LayoutToolError, load_board, pcbnew

Image = tuple[float, float, float, float]


class FreeSpaceError(Exception):
    """The free-space request is malformed or the board cannot be read."""


@dataclass(frozen=True)
class FreeSpace:
    x: float
    y: float
    rect: Image
    distance: float


@dataclass(frozen=True)
class FreeSpaceReport:
    bounds: Image
    width: float
    height: float
    clearance: float
    step: float
    candidates: tuple[FreeSpace, ...]


def _expand(rect: Image, distance: float) -> Image:
    return (rect[0] - distance, rect[1] - distance, rect[2] + distance, rect[3] + distance)


def _intersects(first: Image, second: Image) -> bool:
    return (
        first[0] < second[2]
        and second[0] < first[2]
        and first[1] < second[3]
        and second[1] < first[3]
    )


def _grid(low: float, high: float, step: float) -> list[float]:
    if high < low:
        return []
    count = math.floor((high - low) / step + 1e-9)
    values = [low + index * step for index in range(count + 1)]
    if high - values[-1] > 1e-9:
        values.append(high)
    return values


def find_free_spaces(
    *,
    bounds: Image,
    width: float,
    height: float,
    obstacles: tuple[Image, ...],
    clearance: float,
    step: float,
    edge_clearance: float = 0.0,
    near: tuple[float, float] | None = None,
    limit: int | None = None,
) -> tuple[FreeSpace, ...]:
    """Return grid centres where a width x height rectangle fits without touching an obstacle."""
    if width <= 0 or height <= 0:
        raise FreeSpaceError("footprint width and height must be positive")
    if clearance < 0:
        raise FreeSpaceError("clearance must be non-negative")
    if step <= 0:
        raise FreeSpaceError("step must be positive")
    if limit is not None and limit <= 0:
        raise FreeSpaceError("limit must be positive")

    usable: Image = (
        bounds[0] + edge_clearance,
        bounds[1] + edge_clearance,
        bounds[2] - edge_clearance,
        bounds[3] - edge_clearance,
    )
    padded = tuple(_expand(obstacle, clearance) for obstacle in obstacles)
    half_width = width / 2.0
    half_height = height / 2.0
    x_low = usable[0] + half_width
    x_high = usable[2] - half_width
    y_low = usable[1] + half_height
    y_high = usable[3] - half_height
    if x_high < x_low or y_high < y_low:
        return ()

    candidates: list[FreeSpace] = []
    for x in _grid(x_low, x_high, step):
        for y in _grid(y_low, y_high, step):
            rect = (x - half_width, y - half_height, x + half_width, y + half_height)
            if any(_intersects(rect, obstacle) for obstacle in padded):
                continue
            distance = 0.0 if near is None else math.hypot(x - near[0], y - near[1])
            candidates.append(FreeSpace(x=x, y=y, rect=rect, distance=distance))

    candidates.sort(key=lambda item: (round(item.distance, 9), item.y, item.x))
    if limit is not None:
        return tuple(candidates[:limit])
    return tuple(candidates)


def board_free_spaces(
    board_file: Path,
    *,
    width: float,
    height: float,
    clearance: float,
    step: float,
    bounds: Image | None = None,
    edge_clearance: float = 0.0,
    near: tuple[float, float] | None = None,
    ignore: frozenset[str] = frozenset(),
    limit: int | None = None,
) -> FreeSpaceReport:
    """Scan a real board for free placement rectangles, using each footprint's bounding box."""
    module = pcbnew()
    try:
        board = load_board(board_file)
    except LayoutToolError as exc:
        raise FreeSpaceError(str(exc)) from exc

    if bounds is None:
        edges = board.GetBoardEdgesBoundingBox()
        bounds = (
            module.ToMM(edges.GetX()),
            module.ToMM(edges.GetY()),
            module.ToMM(edges.GetX() + edges.GetWidth()),
            module.ToMM(edges.GetY() + edges.GetHeight()),
        )

    obstacles: list[Image] = []
    for footprint in board.GetFootprints():
        reference = footprint.GetReference()
        if reference in ignore:
            continue
        box = footprint.GetBoundingBox(False, False)
        obstacles.append(
            (
                module.ToMM(box.GetX()),
                module.ToMM(box.GetY()),
                module.ToMM(box.GetX() + box.GetWidth()),
                module.ToMM(box.GetY() + box.GetHeight()),
            )
        )

    candidates = find_free_spaces(
        bounds=bounds,
        width=width,
        height=height,
        obstacles=tuple(obstacles),
        clearance=clearance,
        step=step,
        edge_clearance=edge_clearance,
        near=near,
        limit=limit,
    )
    return FreeSpaceReport(
        bounds=bounds,
        width=width,
        height=height,
        clearance=clearance,
        step=step,
        candidates=candidates,
    )


def _numbers(text: str, count: int, label: str) -> tuple[float, ...]:
    parts = [part.strip() for part in text.lower().replace("x", ",").split(",")]
    if len(parts) != count:
        raise FreeSpaceError(f"{label} must contain {count} numbers, got '{text}'")
    try:
        return tuple(float(part) for part in parts)
    except ValueError as exc:
        raise FreeSpaceError(f"{label} must contain numbers, got '{text}'") from exc


def parse_size(text: str) -> tuple[float, float]:
    values = _numbers(text, 2, "size")
    return values[0], values[1]


def parse_point(text: str) -> tuple[float, float]:
    values = _numbers(text, 2, "point")
    return values[0], values[1]


def parse_bounds(text: str) -> Image:
    values = _numbers(text, 4, "bounds")
    return values[0], values[1], values[2], values[3]


__all__ = [
    "FreeSpace",
    "FreeSpaceError",
    "FreeSpaceReport",
    "Image",
    "board_free_spaces",
    "find_free_spaces",
    "parse_bounds",
    "parse_point",
    "parse_size",
]
