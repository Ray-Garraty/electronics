"""Read and write the Candle ``candle map v3`` height-map file.

The file is the interoperability contract: Candle or ``pcb-sender`` may produce
it, and both must read the same bytes. Grid rows ascend from the lower border
corner; values are Z deltas relative to the probe at the map origin (plan 005
D-1/D-6). The bicubic surface matches the pinned Candle model.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, replace
from pathlib import Path

SIGNATURE = "candle map v3"
_DELIMITER = ";"
_TOLERANCE = 1e-9


class MapError(ValueError):
    """The height map cannot be parsed or is unsafe to apply."""


@dataclass(frozen=True)
class CandleMap:
    border_x: float
    border_y: float
    border_width: float
    border_height: float
    origin_x: float
    origin_y: float
    grid_x: int
    grid_y: int
    z_bottom: float
    z_top: float
    probe_feed: float
    interpolation_kind: int
    interpolation_points_x: int
    interpolation_points_y: int
    values: tuple[tuple[float, ...], ...]
    path: Path | None = None
    sha256: str | None = None


def _number(value: str, label: str) -> float:
    try:
        parsed = float(value)
    except ValueError as exc:
        raise MapError(f"{label} is not a number: '{value}'") from exc
    if not math.isfinite(parsed):
        raise MapError(f"{label} must be finite")
    return parsed


def _integer(value: str, label: str) -> int:
    parsed = _number(value, label)
    if not parsed.is_integer():
        raise MapError(f"{label} must be an integer")
    return int(parsed)


def _fields(line: str, count: int, label: str) -> list[str]:
    parts = [part.strip() for part in line.split(_DELIMITER)]
    if len(parts) != count:
        raise MapError(f"{label} must contain {count} fields, found {len(parts)}")
    return parts


def _value(raw: str, label: str) -> float:
    try:
        parsed = float(raw)
    except ValueError as exc:
        raise MapError(f"{label} is not a number: '{raw}'") from exc
    if math.isnan(parsed):
        return parsed
    if not math.isfinite(parsed):
        raise MapError(f"{label} must be finite or nan")
    return parsed


@dataclass(frozen=True)
class _Header:
    border_x: float
    border_y: float
    border_width: float
    border_height: float
    origin_x: float
    origin_y: float
    grid_x: int
    grid_y: int
    z_bottom: float
    z_top: float
    probe_feed: float
    interpolation_kind: int
    interpolation_points_x: int
    interpolation_points_y: int


def _validate_header(header: _Header) -> None:
    if header.border_width <= 0 or header.border_height <= 0:
        raise MapError("map border width and height must be positive")
    if header.grid_x < 1 or header.grid_y < 1:
        raise MapError("map grid must have at least one point per axis")
    if header.z_top <= header.z_bottom:
        raise MapError("map z_top must be above z_bottom")
    if header.probe_feed <= 0:
        raise MapError("map probe feed must be positive")
    if header.interpolation_kind < 0:
        raise MapError("map interpolation kind must be non-negative")
    if header.interpolation_points_x < 1 or header.interpolation_points_y < 1:
        raise MapError("map interpolation grid must be positive")


def _parse_header(lines: list[str]) -> _Header:
    if not lines or lines[0] != SIGNATURE:
        raise MapError(f"map signature must be '{SIGNATURE}'")
    if len(lines) < 6:
        raise MapError("map has too few lines")
    border = _fields(lines[1], 4, "border line")
    origin = _fields(lines[2], 2, "origin line")
    grid = _fields(lines[3], 5, "grid line")
    interpolation = _fields(lines[4], 3, "interpolation line")
    header = _Header(
        border_x=_number(border[0], "border"),
        border_y=_number(border[1], "border"),
        border_width=_number(border[2], "border"),
        border_height=_number(border[3], "border"),
        origin_x=_number(origin[0], "origin"),
        origin_y=_number(origin[1], "origin"),
        grid_x=_integer(grid[0], "grid_x"),
        grid_y=_integer(grid[1], "grid_y"),
        z_bottom=_number(grid[2], "z_bottom"),
        z_top=_number(grid[3], "z_top"),
        probe_feed=_number(grid[4], "probe_feed"),
        interpolation_kind=_integer(interpolation[0], "interpolation_kind"),
        interpolation_points_x=_integer(interpolation[1], "interpolation_points_x"),
        interpolation_points_y=_integer(interpolation[2], "interpolation_points_y"),
    )
    _validate_header(header)
    return header


def _parse_values(rows: list[str], grid_x: int, grid_y: int) -> tuple[tuple[float, ...], ...]:
    if len(rows) != grid_y:
        raise MapError(f"map must contain {grid_y} value rows, found {len(rows)}")
    values: list[tuple[float, ...]] = []
    for row_index, raw in enumerate(rows):
        parts = _fields(raw, grid_x, f"value row {row_index}")
        values.append(tuple(_value(part, f"value row {row_index}") for part in parts))
    return tuple(values)


def parse_map(text: str) -> CandleMap:
    """Parse one ``candle map v3`` document, accepting LF or CRLF."""
    lines = text.splitlines()
    header = _parse_header(lines)
    values = _parse_values(lines[5:], header.grid_x, header.grid_y)
    return CandleMap(
        border_x=header.border_x,
        border_y=header.border_y,
        border_width=header.border_width,
        border_height=header.border_height,
        origin_x=header.origin_x,
        origin_y=header.origin_y,
        grid_x=header.grid_x,
        grid_y=header.grid_y,
        z_bottom=header.z_bottom,
        z_top=header.z_top,
        probe_feed=header.probe_feed,
        interpolation_kind=header.interpolation_kind,
        interpolation_points_x=header.interpolation_points_x,
        interpolation_points_y=header.interpolation_points_y,
        values=values,
    )


def load_map(path: Path) -> CandleMap:
    """Load and bind a map file by its bytes."""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MapError(f"'{path}' is not valid UTF-8: {exc}") from exc
    return replace(parse_map(text), path=path, sha256=hashlib.sha256(raw).hexdigest())


def _format(value: float) -> str:
    if math.isnan(value):
        return "nan"
    if not math.isfinite(value):
        raise MapError("cannot write a non-finite map value")
    if value == 0:
        return "0"
    return f"{value:.6f}".rstrip("0").rstrip(".")


def to_text(heightmap: CandleMap) -> str:
    """Render a deterministic CRLF ``candle map v3`` document."""
    if len(heightmap.values) != heightmap.grid_y:
        raise MapError("map value rows do not match grid_y")
    if any(len(row) != heightmap.grid_x for row in heightmap.values):
        raise MapError("map value columns do not match grid_x")
    lines = [
        SIGNATURE,
        _DELIMITER.join(
            _format(value)
            for value in (
                heightmap.border_x,
                heightmap.border_y,
                heightmap.border_width,
                heightmap.border_height,
            )
        ),
        _DELIMITER.join(_format(value) for value in (heightmap.origin_x, heightmap.origin_y)),
        _DELIMITER.join(
            (
                str(heightmap.grid_x),
                str(heightmap.grid_y),
                _format(heightmap.z_bottom),
                _format(heightmap.z_top),
                _format(heightmap.probe_feed),
            )
        ),
        _DELIMITER.join(
            (
                str(heightmap.interpolation_kind),
                str(heightmap.interpolation_points_x),
                str(heightmap.interpolation_points_y),
            )
        ),
        *(_DELIMITER.join(_format(value) for value in row) for row in heightmap.values),
    ]
    return "\r\n".join(lines) + "\r\n"


def write_map(heightmap: CandleMap, path: Path) -> None:
    """Write the map in the shared format."""
    path.write_bytes(to_text(heightmap).encode("utf-8"))


def inside(heightmap: CandleMap, x: float, y: float) -> bool:
    """Return whether a work coordinate lies on the map rectangle."""
    return (
        heightmap.border_x - _TOLERANCE
        <= x
        <= heightmap.border_x + heightmap.border_width + _TOLERANCE
        and heightmap.border_y - _TOLERANCE
        <= y
        <= heightmap.border_y + heightmap.border_height + _TOLERANCE
    )


def _cubic(p: tuple[float, float, float, float], t: float) -> float:
    return p[1] + 0.5 * t * (
        p[2]
        - p[0]
        + t
        * (2.0 * p[0] - 5.0 * p[1] + 4.0 * p[2] - p[3] + t * (3.0 * (p[1] - p[2]) + p[3] - p[0]))
    )


def _cell(heightmap: CandleMap, row: int, column: int) -> float:
    value = heightmap.values[row][column]
    if math.isnan(value):
        raise MapError(f"map point ({row}, {column}) is unprobed")
    return value


def _row(
    heightmap: CandleMap, row: int, columns: tuple[int, int, int, int]
) -> tuple[float, float, float, float]:
    return (
        _cell(heightmap, row, columns[0]),
        _cell(heightmap, row, columns[1]),
        _cell(heightmap, row, columns[2]),
        _cell(heightmap, row, columns[3]),
    )


def bicubic(heightmap: CandleMap, x: float, y: float) -> float:
    """Return the Candle bicubic Z delta at one work coordinate."""
    if heightmap.grid_x < 2 or heightmap.grid_y < 2:
        raise MapError("map grid must be at least 2x2 to interpolate")
    if not inside(heightmap, x, y):
        raise MapError(f"point ({x:g}, {y:g}) is outside the map border")
    step_x = heightmap.border_width / (heightmap.grid_x - 1)
    step_y = heightmap.border_height / (heightmap.grid_y - 1)
    local_x = x - heightmap.border_x
    local_y = y - heightmap.border_y
    ix = int(local_x / step_x)
    iy = int(local_y / step_y)
    ix = min(ix, heightmap.grid_x - 2)
    iy = min(iy, heightmap.grid_y - 2)
    rows = (
        iy if iy == 0 else iy - 1,
        iy,
        iy + 1,
        iy + 1 if iy + 2 > heightmap.grid_y - 1 else iy + 2,
    )
    columns = (
        ix if ix == 0 else ix - 1,
        ix,
        ix + 1,
        ix + 1 if ix + 2 > heightmap.grid_x - 1 else ix + 2,
    )
    p = tuple(_row(heightmap, row, columns) for row in rows)
    t_x = local_x / step_x - ix
    t_y = local_y / step_y - iy
    intermediate = (
        _cubic(p[0], t_x),
        _cubic(p[1], t_x),
        _cubic(p[2], t_x),
        _cubic(p[3], t_x),
    )
    return _cubic(intermediate, t_y)


__all__ = [
    "SIGNATURE",
    "CandleMap",
    "MapError",
    "bicubic",
    "inside",
    "load_map",
    "parse_map",
    "to_text",
    "write_map",
]
