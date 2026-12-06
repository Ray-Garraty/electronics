from __future__ import annotations

import re
from dataclasses import dataclass, field

GATE = "G7"
_TOLERANCE = 1e-4

_WORD = re.compile(r"^([A-Z])([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))$")
_COMMENT = re.compile(r"\(([^)]*)\)")
_MILL_DIAMETER = re.compile(r"mill diameter\s+([0-9.]+)\s*mm")
_CUTTER_DIAMETER = re.compile(r"cutter diameter\s+([0-9.]+)\s*mm")
_BIT_SIZES = re.compile(r"Bit sizes:\s*\[([^\]]*)\]")
_DIAMETER = re.compile(r"([0-9]+(?:\.[0-9]+)?)")

_ALLOWED_G = frozenset(
    {
        "G00",
        "G01",
        "G02",
        "G03",
        "G04",
        "G10",
        "G17",
        "G18",
        "G19",
        "G20",
        "G21",
        "G28",
        "G28.1",
        "G30",
        "G30.1",
        "G38.2",
        "G38.3",
        "G38.4",
        "G38.5",
        "G53",
        "G54",
        "G55",
        "G56",
        "G57",
        "G58",
        "G59",
        "G61",
        "G64",
        "G80",
        "G90",
        "G91",
        "G92",
        "G92.1",
        "G93",
        "G94",
    }
)
_ALLOWED_M = frozenset({"M0", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9"})
_MOTION = frozenset({"G00", "G01", "G02", "G03"})


class GcodeError(Exception):
    """The generated G-code is unsafe or does not match the machine constraints."""


@dataclass(frozen=True)
class GcodeLimits:
    max_z_cut_mm: float
    z_safe_mm: float
    z_change_mm: float
    max_feed_xy_mm_min: float
    max_feed_z_mm_min: float
    max_spindle_rpm: int


@dataclass(frozen=True)
class GcodeExpectation:
    kind: str
    depth_mm: float
    diameter_mm: float | None = None
    drill_diameters_mm: tuple[float, ...] = ()


@dataclass(frozen=True)
class GcodeLint:
    kind: str
    codes: tuple[str, ...]
    min_z_mm: float
    max_z_mm: float
    max_feed_mm_min: float
    max_plunge_feed_mm_min: float
    max_spindle_rpm: float
    min_x_mm: float
    max_x_mm: float
    min_y_mm: float
    max_y_mm: float
    tool_diameters_mm: tuple[float, ...]
    moves: int


@dataclass(frozen=True)
class _Words:
    gcodes: tuple[str, ...]
    mcodes: tuple[str, ...]
    tool: int | None
    spindle: float | None
    feed: float | None
    x: float | None
    y: float | None
    z: float | None


@dataclass
class _State:
    mode: str | None = None
    feed: float | None = None
    z: float | None = None
    x: float | None = None
    y: float | None = None
    min_z: float | None = None
    max_z: float | None = None
    max_feed: float | None = None
    max_plunge: float | None = None
    max_spindle: float | None = None
    min_x: float | None = None
    max_x: float | None = None
    min_y: float | None = None
    max_y: float | None = None
    moves: int = 0
    codes: set[str] = field(default_factory=lambda: set[str]())


def _normalize_g(raw: str) -> str:
    if "." in raw:
        return f"G{raw}"
    return f"G{int(raw):02d}"


def _maybe_int(words: dict[str, float], key: str) -> int | None:
    value = words.get(key)
    return None if value is None else int(value)


def _parse_words(code: str, lineno: int) -> _Words:
    gcodes: list[str] = []
    mcodes: list[str] = []
    values: dict[str, float] = {}
    for token in code.split():
        match = _WORD.fullmatch(token)
        if match is None:
            raise GcodeError(f"{GATE}: unsupported token '{token}' on line {lineno}")
        letter = match.group(1)
        value = float(match.group(2))
        if letter == "G":
            gcodes.append(_normalize_g(match.group(2)))
        elif letter == "M":
            mcodes.append(f"M{int(value)}")
        elif letter in {"T", "S", "F", "X", "Y", "Z"}:
            values[letter] = value
        elif letter != "P":
            raise GcodeError(f"{GATE}: unsupported word '{token}' on line {lineno}")
    return _Words(
        gcodes=tuple(gcodes),
        mcodes=tuple(mcodes),
        tool=_maybe_int(values, "T"),
        spindle=values.get("S"),
        feed=values.get("F"),
        x=values.get("X"),
        y=values.get("Y"),
        z=values.get("Z"),
    )


def _validate_codes(state: _State, words: _Words, lineno: int) -> None:
    for code in words.gcodes:
        if code not in _ALLOWED_G:
            raise GcodeError(f"{GATE}: unsupported G-code '{code}' on line {lineno}")
        state.codes.add(code)
    for code in words.mcodes:
        if code not in _ALLOWED_M:
            raise GcodeError(f"{GATE}: unsupported M-code '{code}' on line {lineno}")
        state.codes.add(code)


def _apply_rates(state: _State, words: _Words, limits: GcodeLimits, lineno: int) -> None:
    if words.spindle is not None:
        if words.spindle <= 0 or words.spindle > limits.max_spindle_rpm:
            raise GcodeError(
                f"{GATE}: spindle {words.spindle:g} rpm is outside 0..{limits.max_spindle_rpm} "
                f"on line {lineno}"
            )
        state.max_spindle = max(state.max_spindle or 0.0, words.spindle)
    if words.feed is not None:
        if words.feed <= 0 or words.feed > limits.max_feed_xy_mm_min + _TOLERANCE:
            raise GcodeError(
                f"{GATE}: feed {words.feed:g} mm/min exceeds max_feed_xy "
                f"{limits.max_feed_xy_mm_min:g} on line {lineno}"
            )
        state.feed = words.feed
        state.max_feed = max(state.max_feed or 0.0, words.feed)


def _bounds(state: _State, x: float | None, y: float | None, moved: bool) -> None:
    if not moved:
        return
    if x is not None:
        state.min_x = x if state.min_x is None else min(state.min_x, x)
        state.max_x = x if state.max_x is None else max(state.max_x, x)
    if y is not None:
        state.min_y = y if state.min_y is None else min(state.min_y, y)
        state.max_y = y if state.max_y is None else max(state.max_y, y)


def _apply_z(state: _State, words: _Words, limits: GcodeLimits, lineno: int) -> None:
    if words.z is None:
        return
    if not limits.max_z_cut_mm - _TOLERANCE <= words.z <= limits.z_change_mm + _TOLERANCE:
        raise GcodeError(
            f"{GATE}: Z{words.z:g} on line {lineno} is outside "
            f"[{limits.max_z_cut_mm:g}, {limits.z_change_mm:g}]"
        )
    state.z = words.z
    state.min_z = words.z if state.min_z is None else min(state.min_z, words.z)
    state.max_z = words.z if state.max_z is None else max(state.max_z, words.z)


def _check_retract(
    state: _State, xy_move: bool, old_z: float | None, limits: GcodeLimits, lineno: int
) -> None:
    if xy_move and state.mode == "G00" and (old_z is None or old_z < limits.z_safe_mm - _TOLERANCE):
        raise GcodeError(
            f"{GATE}: rapid XY move on line {lineno} without a safe retract to "
            f"Z{limits.z_safe_mm:g}"
        )


def _check_plunge(
    state: _State,
    words: _Words,
    xy_move: bool,
    old_z: float | None,
    limits: GcodeLimits,
    lineno: int,
) -> None:
    if words.z is None or old_z is None or xy_move or state.mode != "G01" or words.z >= old_z:
        return
    feed = words.feed if words.feed is not None else state.feed
    if feed is None:
        return
    if feed > limits.max_feed_z_mm_min + _TOLERANCE:
        raise GcodeError(
            f"{GATE}: plunge feed {feed:g} mm/min exceeds max_feed_z "
            f"{limits.max_feed_z_mm_min:g} on line {lineno}"
        )
    state.max_plunge = max(state.max_plunge or 0.0, feed)


def _apply_motion(state: _State, words: _Words, limits: GcodeLimits, lineno: int) -> None:
    for code in words.gcodes:
        if code in _MOTION:
            state.mode = code
    coordinate = words.x is not None or words.y is not None or words.z is not None
    if coordinate and state.mode is None:
        raise GcodeError(f"{GATE}: coordinate before any motion code on line {lineno}")
    if coordinate:
        state.moves += 1
    old_z = state.z
    _apply_z(state, words, limits, lineno)
    xy_move = words.x is not None or words.y is not None
    _check_retract(state, xy_move, old_z, limits, lineno)
    if xy_move and state.mode in {"G01", "G02", "G03"} and state.feed is None:
        raise GcodeError(f"{GATE}: XY move on line {lineno} has no feed rate")
    _check_plunge(state, words, xy_move, old_z, limits, lineno)
    _bounds(state, words.x, words.y, xy_move)
    if words.x is not None:
        state.x = words.x
    if words.y is not None:
        state.y = words.y


def _tool_diameters(kind: str, comments: str) -> tuple[float, ...]:
    if kind == "isolation":
        match = _MILL_DIAMETER.search(comments)
        return (float(match.group(1)),) if match is not None else ()
    if kind == "outline":
        match = _CUTTER_DIAMETER.search(comments)
        return (float(match.group(1)),) if match is not None else ()
    sizes = _BIT_SIZES.search(comments)
    if sizes is None:
        return ()
    return tuple(float(value) for value in _DIAMETER.findall(sizes.group(1)))


def _check_diameter(kind: str, found: tuple[float, ...], expected: GcodeExpectation) -> None:
    if not found:
        raise GcodeError(f"{GATE}: {kind} G-code does not declare its tool diameter")
    if kind == "drill":
        for diameter in found:
            if not any(
                abs(diameter - allowed) <= _TOLERANCE for allowed in expected.drill_diameters_mm
            ):
                raise GcodeError(
                    f"{GATE}: drill size {diameter:g} mm is not in the profile drill set"
                )
        return
    if expected.diameter_mm is None:
        raise GcodeError(f"{GATE}: {kind} has no expected diameter")
    for diameter in found:
        if abs(diameter - expected.diameter_mm) > _TOLERANCE:
            raise GcodeError(
                f"{GATE}: {kind} uses diameter {diameter:g} mm, but the constraints derive "
                f"{expected.diameter_mm:g} mm"
            )


def _finite(value: float | None, label: str) -> float:
    if value is None:
        raise GcodeError(f"{GATE}: G-code has no {label}")
    return value


def lint_gcode(text: str, limits: GcodeLimits, expected: GcodeExpectation) -> GcodeLint:
    state = _State()
    comments: list[str] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        comments.extend(_COMMENT.findall(raw))
        code = _COMMENT.sub("", raw).strip()
        if not code:
            continue
        words = _parse_words(code, lineno)
        _validate_codes(state, words, lineno)
        _apply_rates(state, words, limits, lineno)
        _apply_motion(state, words, limits, lineno)
    min_z = _finite(state.min_z, "Z coordinate")
    if abs(min_z - expected.depth_mm) > _TOLERANCE:
        raise GcodeError(
            f"{GATE}: {expected.kind} reaches Z{min_z:g}, but the constraints require "
            f"Z{expected.depth_mm:g}"
        )
    found = _tool_diameters(expected.kind, " ".join(comments))
    _check_diameter(expected.kind, found, expected)
    return GcodeLint(
        kind=expected.kind,
        codes=tuple(sorted(state.codes)),
        min_z_mm=min_z,
        max_z_mm=_finite(state.max_z, "Z coordinate"),
        max_feed_mm_min=_finite(state.max_feed, "feed rate"),
        max_plunge_feed_mm_min=state.max_plunge or 0.0,
        max_spindle_rpm=state.max_spindle or 0.0,
        min_x_mm=_finite(state.min_x, "X coordinate"),
        max_x_mm=_finite(state.max_x, "X coordinate"),
        min_y_mm=_finite(state.min_y, "Y coordinate"),
        max_y_mm=_finite(state.max_y, "Y coordinate"),
        tool_diameters_mm=found,
        moves=state.moves,
    )


__all__ = [
    "GATE",
    "GcodeError",
    "GcodeExpectation",
    "GcodeLimits",
    "GcodeLint",
    "lint_gcode",
]
