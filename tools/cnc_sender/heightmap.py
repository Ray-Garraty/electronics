"""Pre-warp a job plan with the Candle ``candle map v3`` surface.

The transform is deterministic and offline: it rewrites only linear G0/G1
moves, subdivides them at the map interpolation spacing and adds the bicubic
surface delta to every emitted Z. The original file hash and the map hash stay
in the result metadata; the streamed text is a derived plan (plan 005 D-3/D-4).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from harness.common.hashing import sha256_bytes
from tools.cnc_sender.job import (
    LINE_CODE,
    JobLine,
    JobPlan,
)
from tools.cnc_sender.mapfile import CandleMap, MapError, bicubic, to_text

_WORD = re.compile(r"^([A-Za-z])([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))$")
_COMMENT = re.compile(r"\([^)]*\)")
_MOTION = frozenset({"G0", "G1"})
_PASS_G = frozenset({"G4", "G17", "G21", "G40", "G64", "G90", "G94"})
_REJECT_G = frozenset(
    {
        "G2",
        "G3",
        "G18",
        "G19",
        "G20",
        "G38.2",
        "G38.3",
        "G38.4",
        "G38.5",
        "G43.1",
        "G49",
        "G53",
        "G91",
        "G92",
        "G92.1",
        "G93",
    }
)
_COORDINATES = frozenset({"X", "Y", "Z"})
_MAX_SEGMENTS_PER_MOVE = 10_000
_MAX_SEGMENTS_TOTAL = 1_000_000
_TOLERANCE = 1e-12


class TransformError(ValueError):
    """The plan cannot be height-mapped safely."""


@dataclass(frozen=True)
class TransformResult:
    plan: JobPlan
    original_sha256: str
    map_sha256: str
    original_line_count: int
    transformed_line_count: int
    segments: int
    uncorrected_z_moves: int


@dataclass
class _State:
    motion: str | None = None
    units: str | None = None
    distance: str | None = None
    x: float | None = None
    y: float | None = None
    z: float | None = None
    uncorrected_z_moves: int = 0


def _normalize_g(raw: str) -> str:
    if "." in raw:
        return f"G{float(raw):g}"
    return f"G{int(float(raw))}"


def _split_comment(text: str) -> tuple[str, str]:
    comments = _COMMENT.findall(text)
    code = _COMMENT.sub("", text).strip()
    return code, " ".join(comments)


def _words(code: str, line_no: int) -> tuple[tuple[str, ...], dict[str, float]]:
    gcodes: list[str] = []
    values: dict[str, float] = {}
    for token in code.split():
        match = _WORD.fullmatch(token)
        if match is None:
            raise TransformError(f"line {line_no}: unsupported token '{token}'")
        letter = match.group(1).upper()
        raw = match.group(2)
        if letter == "G":
            gcodes.append(_normalize_g(raw))
            continue
        if letter == "M":
            continue
        if letter in values:
            raise TransformError(f"line {line_no}: duplicate word '{letter}'")
        values[letter] = float(raw)
    return tuple(gcodes), values


def _apply_modes(state: _State, gcodes: tuple[str, ...], line_no: int) -> None:
    for code in gcodes:
        if code in _MOTION:
            state.motion = code
        elif code == "G21":
            state.units = code
        elif code == "G90":
            state.distance = code
        elif code in _PASS_G:
            continue
        elif code in _REJECT_G:
            raise TransformError(f"line {line_no}: {code} is not supported with a height map")
        else:
            raise TransformError(f"line {line_no}: unsupported G-code '{code}'")


def _format(value: float) -> str:
    if value == 0:
        return "0"
    return f"{value:.5f}".rstrip("0").rstrip(".")


def _step(heightmap: CandleMap, points: int, length: float, label: str) -> float:
    if points < 2:
        raise TransformError(f"map {label} interpolation needs at least two points")
    step = length / (points - 1)
    if step <= 0:
        raise TransformError(f"map {label} interpolation step must be positive")
    return step


def _segment_count(dx: float, dy: float, step_x: float, step_y: float, line_no: int) -> int:
    count = max(
        1,
        math.ceil(dx / step_x - _TOLERANCE),
        math.ceil(dy / step_y - _TOLERANCE),
    )
    if count > _MAX_SEGMENTS_PER_MOVE:
        raise TransformError(f"line {line_no}: height-map subdivision is too large")
    return count


def _check_map(heightmap: CandleMap) -> None:
    if heightmap.grid_x < 2 or heightmap.grid_y < 2:
        raise TransformError("map grid must be at least 2x2")
    if heightmap.z_bottom >= heightmap.z_top:
        raise TransformError("map z envelope must be non-empty")
    for row in heightmap.values:
        for value in row:
            if math.isnan(value):
                raise TransformError("map contains an unprobed point")
            if not math.isfinite(value):
                raise TransformError("map contains a non-finite value")
            if value < heightmap.z_bottom or value > heightmap.z_top:
                raise TransformError(
                    f"map value {value:g} is outside the z envelope "
                    f"[{heightmap.z_bottom:g}, {heightmap.z_top:g}]"
                )


def _bicubic_delta(heightmap: CandleMap, x: float, y: float, line_no: int) -> float:
    try:
        delta = bicubic(heightmap, x, y)
    except MapError as exc:
        raise TransformError(f"line {line_no}: {exc}") from exc
    if not math.isfinite(delta):
        raise TransformError(f"line {line_no}: interpolated map delta is not finite")
    if delta < heightmap.z_bottom - _TOLERANCE or delta > heightmap.z_top + _TOLERANCE:
        raise TransformError(
            f"line {line_no}: interpolated map delta {delta:g} is outside the z envelope "
            f"[{heightmap.z_bottom:g}, {heightmap.z_top:g}]"
        )
    return delta


def _render(
    motion: str,
    x: float,
    y: float,
    z: float,
    feed: float | None,
    comment: str,
    line: JobLine,
    delta: float = 0.0,
) -> JobLine:
    parts = [motion, f"X{_format(x)}", f"Y{_format(y)}", f"Z{_format(z)}"]
    if feed is not None:
        parts.append(f"F{_format(feed)}")
    if comment:
        parts.append(comment)
    return JobLine(
        line_no=line.line_no,
        kind=LINE_CODE,
        text=" ".join(parts),
        pauses=line.pauses,
        map_delta=delta,
    )


def _motion_context(state: _State, values: dict[str, float], line_no: int) -> tuple[bool, float]:
    if set(values) - (_COORDINATES | {"F"}):
        raise TransformError(f"line {line_no}: unsupported word on a motion line")
    if state.motion not in _MOTION:
        raise TransformError(f"line {line_no}: coordinate before G0/G1")
    if state.units != "G21":
        raise TransformError(f"line {line_no}: G21 is required before coordinates")
    if state.distance != "G90":
        raise TransformError(f"line {line_no}: G90 is required before coordinates")
    end_z = values.get("Z", state.z)
    if end_z is None:
        raise TransformError(f"line {line_no}: no known Z for the height map")
    return "X" in values or "Y" in values, end_z


def _pure_z(state: _State, line: JobLine, end_z: float) -> list[JobLine] | None:
    if state.x is not None and state.y is not None:
        return None
    if end_z < 0:
        raise TransformError(f"line {line.line_no}: cutting Z before the first X/Y")
    state.z = end_z
    state.uncorrected_z_moves += 1
    return [line]


def _add_segments(total: list[int], count: int) -> None:
    total[0] += count
    if total[0] > _MAX_SEGMENTS_TOTAL:
        raise TransformError("height-map transform exceeds the total segment cap")


def _first_xy(
    state: _State,
    line: JobLine,
    values: dict[str, float],
    end_x: float,
    end_y: float,
    end_z: float,
    heightmap: CandleMap,
    comment: str,
    motion: str,
    total: list[int],
) -> list[JobLine] | None:
    if state.x is not None and state.y is not None:
        return None
    if state.z is None:
        raise TransformError(f"line {line.line_no}: no known start position")
    if end_z < 0:
        raise TransformError(f"line {line.line_no}: first X/Y move must be at a safe Z")
    delta = _bicubic_delta(heightmap, end_x, end_y, line.line_no)
    z = end_z + delta
    _add_segments(total, 1)
    state.x = end_x
    state.y = end_y
    state.z = end_z
    return [_render(motion, end_x, end_y, z, values.get("F"), comment, line, delta)]


def _subdivide(
    state: _State,
    line: JobLine,
    values: dict[str, float],
    end_x: float,
    end_y: float,
    end_z: float,
    heightmap: CandleMap,
    step_x: float,
    step_y: float,
    comment: str,
    motion: str,
    total: list[int],
) -> list[JobLine]:
    start_x = state.x if state.x is not None else end_x
    start_y = state.y if state.y is not None else end_y
    start_z = state.z if state.z is not None else end_z
    count = _segment_count(abs(end_x - start_x), abs(end_y - start_y), step_x, step_y, line.line_no)
    _add_segments(total, count)
    feed = values.get("F")
    emitted: list[JobLine] = []
    for index in range(1, count + 1):
        ratio = index / count
        x = start_x + (end_x - start_x) * ratio
        y = start_y + (end_y - start_y) * ratio
        original_z = start_z + (end_z - start_z) * ratio
        delta = _bicubic_delta(heightmap, x, y, line.line_no)
        z = original_z + delta
        emitted.append(
            _render(
                motion,
                x,
                y,
                z,
                feed if index == 1 else None,
                comment if index == count else "",
                line,
                delta,
            )
        )
    state.x = end_x
    state.y = end_y
    state.z = end_z
    return emitted


def _transform_line(
    line: JobLine,
    state: _State,
    heightmap: CandleMap,
    step_x: float,
    step_y: float,
    total: list[int],
) -> list[JobLine]:
    code, comment = _split_comment(line.text)
    gcodes, values = _words(code, line.line_no)
    _apply_modes(state, gcodes, line.line_no)
    if not (_COORDINATES & set(values)):
        if set(values) - {"S", "F", "P", "T"}:
            raise TransformError(f"line {line.line_no}: unsupported word on a passthrough line")
        return [line]
    xy_move, end_z = _motion_context(state, values, line.line_no)
    motion = state.motion
    if motion is None:
        raise TransformError(f"line {line.line_no}: coordinate before G0/G1")
    if not xy_move:
        passed = _pure_z(state, line, end_z)
        if passed is not None:
            return passed
        end_x = state.x
        end_y = state.y
    else:
        end_x = values.get("X", state.x)
        end_y = values.get("Y", state.y)
        if end_x is None or end_y is None:
            raise TransformError(f"line {line.line_no}: no known X/Y for the height map")
        first = _first_xy(
            state, line, values, end_x, end_y, end_z, heightmap, comment, motion, total
        )
        if first is not None:
            return first
    if end_x is None or end_y is None:
        raise TransformError(f"line {line.line_no}: no known X/Y for the height map")
    return _subdivide(
        state,
        line,
        values,
        end_x,
        end_y,
        end_z,
        heightmap,
        step_x,
        step_y,
        comment,
        motion,
        total,
    )


def transform_plan(plan: JobPlan, heightmap: CandleMap) -> TransformResult:
    """Return the derived plan, or raise on any unsupported or unsafe line."""
    _check_map(heightmap)
    step_x = _step(heightmap, heightmap.interpolation_points_x, heightmap.border_width, "X")
    step_y = _step(heightmap, heightmap.interpolation_points_y, heightmap.border_height, "Y")
    state = _State()
    total = [0]
    lines: list[JobLine] = []
    for line in plan.lines:
        if line.kind != LINE_CODE:
            lines.append(line)
            continue
        lines.extend(_transform_line(line, state, heightmap, step_x, step_y, total))
    wire_text = "\n".join(line.text for line in lines if line.kind == LINE_CODE)
    derived = JobPlan(
        path=plan.path,
        sha256=sha256_bytes(wire_text.encode("utf-8")),
        prefix=plan.prefix,
        lines=tuple(lines),
        alerts=plan.alerts,
    )
    map_sha = heightmap.sha256 or sha256_bytes(to_text(heightmap).encode("utf-8"))
    return TransformResult(
        plan=derived,
        original_sha256=plan.sha256,
        map_sha256=map_sha,
        original_line_count=plan.line_count,
        transformed_line_count=len(lines),
        segments=total[0],
        uncorrected_z_moves=state.uncorrected_z_moves,
    )


def transform_payload(transform: TransformResult) -> dict[str, object]:
    """Return the journal payload recorded when a map is applied (plan 005 D-3)."""
    return {
        "original_sha256": transform.original_sha256,
        "map_sha256": transform.map_sha256,
        "original_line_count": transform.original_line_count,
        "transformed_line_count": transform.transformed_line_count,
        "segments": transform.segments,
        "uncorrected_z_moves": transform.uncorrected_z_moves,
    }


__all__ = ["TransformError", "TransformResult", "transform_payload", "transform_plan"]
