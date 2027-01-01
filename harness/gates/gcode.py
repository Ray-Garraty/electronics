from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from harness.common.gcode_contract import (
    GATE,
    CommandSpec,
    Dialect,
    GcodeError,
    load_dialect,
    parse_drill_change_message,
)

_TOLERANCE = 1e-4

_WORD = re.compile(r"^([A-Z])([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))$")
_COMMENT = re.compile(r"\(([^)]*)\)")
_MILL_DIAMETER = re.compile(r"(?:mill diameter|isolation cut width)\s+([0-9.]+)\s*mm")
_CUTTER_DIAMETER = re.compile(r"cutter diameter\s+([0-9.]+)\s*mm")
_BIT_SIZES = re.compile(r"Bit sizes:\s*((?:\[[^\]]*\]\s*)+)")
_DIAMETER = re.compile(r"([0-9]+(?:\.[0-9]+)?)")

_MOTION = frozenset({"G0", "G1", "G2", "G3"})
_GLOBAL_WORDS = frozenset({"F", "N", "S", "T"})
_AXIS_WORDS = frozenset({"X", "Y", "Z"})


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
    max_stepdown_mm: float | None = None
    drill_depths_mm: tuple[tuple[float, float], ...] = ()


@dataclass(frozen=True)
class GcodeLint:
    kind: str
    codes: tuple[str, ...]
    min_z_mm: float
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
    values: Mapping[str, float]


@dataclass
class _State:
    motion: str | None = None
    distance: str | None = None
    units: str | None = None
    feed: float | None = None
    x: float | None = None
    y: float | None = None
    z: float | None = None
    min_z: float | None = None
    max_feed: float | None = None
    max_plunge: float | None = None
    max_spindle: float | None = None
    min_x: float | None = None
    max_x: float | None = None
    min_y: float | None = None
    max_y: float | None = None
    moves: int = 0
    codes: set[str] = field(default_factory=lambda: set[str]())
    cut_levels: set[float] = field(default_factory=lambda: set[float]())
    active_drill_mm: float | None = None
    drill_min_z: dict[float | None, float] = field(
        default_factory=lambda: dict[float | None, float]()
    )
    drill_cut_levels: dict[float | None, set[float]] = field(
        default_factory=lambda: dict[float | None, set[float]]()
    )


def _normalize_g(raw: str) -> str:
    if "." in raw:
        return f"G{float(raw):g}"
    return f"G{int(raw)}"


def _parse_words(code: str, lineno: int, dialect: Dialect) -> _Words:
    gcodes: list[str] = []
    mcodes: list[str] = []
    values: dict[str, float] = {}
    for token in code.split():
        match = _WORD.fullmatch(token)
        if match is None:
            raise GcodeError(f"{GATE}: unsupported token '{token}' on line {lineno}")
        letter = match.group(1)
        raw = match.group(2)
        if letter == "G":
            gcodes.append(_normalize_g(raw))
            continue
        if letter == "M":
            mcodes.append(f"M{int(float(raw))}")
            continue
        if letter not in dialect.words:
            raise GcodeError(f"{GATE}: unsupported word '{token}' on line {lineno}")
        if letter in values:
            raise GcodeError(f"{GATE}: duplicate word '{letter}' on line {lineno}")
        values[letter] = float(raw)
    return _Words(gcodes=tuple(gcodes), mcodes=tuple(mcodes), values=values)


def _spec_for(code: str, dialect: Dialect, lineno: int) -> CommandSpec:
    spec = dialect.g_codes.get(code) or dialect.m_codes.get(code)
    if spec is None:
        kind = "G" if code.startswith("G") else "M"
        raise GcodeError(f"{GATE}: unsupported {kind}-code '{code}' on line {lineno}")
    if not spec.permitted:
        raise GcodeError(
            f"{GATE}: {code} is supported by {dialect.firmware} but not permitted "
            f"by this CAM profile (line {lineno})"
        )
    return spec


def _validate_codes(
    state: _State, words: _Words, dialect: Dialect, lineno: int
) -> tuple[tuple[str, CommandSpec], ...]:
    specs: list[tuple[str, CommandSpec]] = []
    seen_groups: dict[str, str] = {}
    for code in (*words.gcodes, *words.mcodes):
        spec = _spec_for(code, dialect, lineno)
        specs.append((code, spec))
        state.codes.add(code)
        group = dialect.modal_group_of.get(code)
        if group is None:
            continue
        if group in seen_groups:
            raise GcodeError(
                f"{GATE}: {code} conflicts with {seen_groups[group]} in modal group "
                f"'{group}' on line {lineno}"
            )
        seen_groups[group] = code
    return tuple(specs)


def _apply_rates(state: _State, words: _Words, limits: GcodeLimits, lineno: int) -> None:
    spindle = words.values.get("S")
    if spindle is not None:
        if spindle <= 0 or spindle > limits.max_spindle_rpm:
            raise GcodeError(
                f"{GATE}: spindle {spindle:g} rpm is outside 0..{limits.max_spindle_rpm} "
                f"on line {lineno}"
            )
        state.max_spindle = max(state.max_spindle or 0.0, spindle)
    feed = words.values.get("F")
    if feed is not None:
        if feed <= 0 or feed > limits.max_feed_xy_mm_min + _TOLERANCE:
            raise GcodeError(
                f"{GATE}: feed {feed:g} mm/min exceeds max_feed_xy "
                f"{limits.max_feed_xy_mm_min:g} on line {lineno}"
            )
        state.feed = feed
        state.max_feed = max(state.max_feed or 0.0, feed)


def _check_word_placement(
    state: _State,
    words: _Words,
    specs: tuple[tuple[str, CommandSpec], ...],
    lineno: int,
) -> None:
    allowed: set[str] = set()
    for _, spec in specs:
        allowed |= spec.params
    for letter in words.values:
        if letter in _GLOBAL_WORDS or letter in allowed:
            continue
        if not specs and letter in _AXIS_WORDS and state.motion is not None:
            continue
        codes = ", ".join(code for code, _ in specs) or "no command"
        raise GcodeError(f"{GATE}: word '{letter}' is not valid with {codes} on line {lineno}")


def _check_code_requirements(
    words: _Words, specs: tuple[tuple[str, CommandSpec], ...], lineno: int
) -> None:
    for code, spec in specs:
        for required in sorted(spec.requires):
            if required not in words.values:
                raise GcodeError(f"{GATE}: {code} requires word '{required}' on line {lineno}")
        if spec.requires_one_of and not (set(words.values) & spec.requires_one_of):
            choices = ", ".join(sorted(spec.requires_one_of))
            raise GcodeError(f"{GATE}: {code} requires one of {choices} on line {lineno}")
        for letter, permitted_values in spec.values.items():
            value = words.values.get(letter)
            if value is None:
                continue
            if not any(abs(value - item) <= _TOLERANCE for item in permitted_values):
                choices = ", ".join(f"{item:g}" for item in sorted(permitted_values))
                raise GcodeError(
                    f"{GATE}: {code} does not permit {letter}{value:g} "
                    f"(allowed: {choices}) on line {lineno}"
                )


def _apply_modal(state: _State, words: _Words, specs: tuple[tuple[str, CommandSpec], ...]) -> None:
    for code, _ in specs:
        if code in _MOTION:
            state.motion = code
        elif code in {"G90", "G91"}:
            state.distance = code
        elif code in {"G20", "G21"}:
            state.units = code


def _target(state: _State, current: float | None, value: float) -> float:
    if state.distance == "G91":
        return (current or 0.0) + value
    return value


def _bound(value: float | None, target: float, minimum: bool) -> float:
    if value is None:
        return target
    return min(value, target) if minimum else max(value, target)


def _check_drill_z_depth(
    state: _State,
    target: float,
    expected: GcodeExpectation,
    lineno: int,
) -> None:
    if expected.kind != "drill" or not expected.drill_depths_mm:
        return
    if state.active_drill_mm is None:
        raise GcodeError(f"{GATE}: drill Z move on line {lineno} before a drill-change message")
    depths = dict(expected.drill_depths_mm)
    expected_depth = depths.get(state.active_drill_mm)
    if expected_depth is None:
        raise GcodeError(
            f"{GATE}: drill {state.active_drill_mm:g} mm on line {lineno} is not in the "
            "expected drill set"
        )
    if target < expected_depth - _TOLERANCE:
        raise GcodeError(
            f"{GATE}: drill {state.active_drill_mm:g} mm reaches Z{target:g} on line {lineno}, "
            f"below the expected Z{expected_depth:g}"
        )


def _apply_z(
    state: _State,
    target: float,
    limits: GcodeLimits,
    expected: GcodeExpectation,
    lineno: int,
) -> None:
    if not limits.max_z_cut_mm - _TOLERANCE <= target <= limits.z_change_mm + _TOLERANCE:
        raise GcodeError(
            f"{GATE}: Z{target:g} on line {lineno} is outside "
            f"[{limits.max_z_cut_mm:g}, {limits.z_change_mm:g}]"
        )
    _check_drill_z_depth(state, target, expected, lineno)
    state.z = target
    state.min_z = _bound(state.min_z, target, minimum=True)
    state.drill_min_z[state.active_drill_mm] = _bound(
        state.drill_min_z.get(state.active_drill_mm), target, minimum=True
    )


def _check_retract(
    state: _State, xy_move: bool, old_z: float | None, limits: GcodeLimits, lineno: int
) -> None:
    if (
        xy_move
        and state.motion == "G0"
        and (old_z is None or old_z < limits.z_safe_mm - _TOLERANCE)
    ):
        raise GcodeError(
            f"{GATE}: rapid XY move on line {lineno} without a safe retract to "
            f"Z{limits.z_safe_mm:g}"
        )


def _check_plunge(
    state: _State,
    words: _Words,
    xy_move: bool,
    old_z: float | None,
    target_z: float | None,
    limits: GcodeLimits,
    lineno: int,
) -> None:
    if target_z is None or old_z is None or xy_move or state.motion != "G1":
        return
    if target_z >= old_z:
        return
    feed = words.values.get("F", state.feed)
    if feed is None:
        return
    if feed > limits.max_feed_z_mm_min + _TOLERANCE:
        raise GcodeError(
            f"{GATE}: plunge feed {feed:g} mm/min exceeds max_feed_z "
            f"{limits.max_feed_z_mm_min:g} on line {lineno}"
        )
    state.max_plunge = max(state.max_plunge or 0.0, feed)


def _apply_motion(
    state: _State,
    words: _Words,
    limits: GcodeLimits,
    expected: GcodeExpectation,
    lineno: int,
) -> None:
    x = words.values.get("X")
    y = words.values.get("Y")
    z = words.values.get("Z")
    coordinate = x is not None or y is not None or z is not None
    if coordinate and state.motion is None:
        raise GcodeError(f"{GATE}: coordinate before any motion code on line {lineno}")
    if coordinate and state.distance is None:
        raise GcodeError(
            f"{GATE}: distance mode (G90/G91) not set before coordinates on line {lineno}"
        )
    if coordinate and state.units != "G21":
        raise GcodeError(
            f"{GATE}: unit mode G21 (millimetres) not set before coordinates on line {lineno}"
        )
    if not coordinate:
        return
    target_x = None if x is None else _target(state, state.x, x)
    target_y = None if y is None else _target(state, state.y, y)
    target_z = None if z is None else _target(state, state.z, z)
    old_z = state.z
    xy_move = target_x is not None or target_y is not None
    if target_z is not None:
        _apply_z(state, target_z, limits, expected, lineno)
        if target_z < 0:
            state.cut_levels.add(target_z)
            state.drill_cut_levels.setdefault(state.active_drill_mm, set()).add(target_z)
    _check_retract(state, xy_move, old_z, limits, lineno)
    if xy_move and state.motion in {"G1", "G2", "G3"} and state.feed is None:
        raise GcodeError(f"{GATE}: XY move on line {lineno} has no feed rate")
    _check_plunge(state, words, xy_move, old_z, target_z, limits, lineno)
    if target_x is not None:
        state.min_x = _bound(state.min_x, target_x, minimum=True)
        state.max_x = _bound(state.max_x, target_x, minimum=False)
        state.x = target_x
    if target_y is not None:
        state.min_y = _bound(state.min_y, target_y, minimum=True)
        state.max_y = _bound(state.max_y, target_y, minimum=False)
        state.y = target_y
    state.moves += 1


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


def _check_stepdown(
    levels: set[float], expected: GcodeExpectation, label: str | None = None
) -> None:
    limit = expected.max_stepdown_mm
    if limit is None:
        return
    previous = 0.0
    for level in sorted((value for value in levels if value < 0.0), reverse=True):
        if previous - level > limit + _TOLERANCE:
            raise GcodeError(
                f"{GATE}: {label or expected.kind} steps from Z{previous:g} to Z{level:g}, "
                f"exceeding max cut-infeed {limit:g} mm; cut in multiple passes"
            )
        previous = level


def _check_reached_depth(state: _State, expected: GcodeExpectation, min_z: float) -> None:
    if abs(min_z - expected.depth_mm) > _TOLERANCE:
        raise GcodeError(
            f"{GATE}: {expected.kind} reaches Z{min_z:g}, but the constraints require "
            f"Z{expected.depth_mm:g}"
        )
    if expected.kind == "drill" and expected.drill_depths_mm:
        expected_depths = dict(expected.drill_depths_mm)
        for diameter, depth in sorted(expected_depths.items()):
            actual = state.drill_min_z.get(diameter)
            if actual is None:
                raise GcodeError(
                    f"{GATE}: drill {diameter:g} mm has no drilled depth; expected Z{depth:g}"
                )
            if abs(actual - depth) > _TOLERANCE:
                raise GcodeError(
                    f"{GATE}: drill {diameter:g} mm reaches Z{actual:g}, but the constraints "
                    f"require Z{depth:g}"
                )
            _check_stepdown(
                state.drill_cut_levels.get(diameter, set()),
                expected,
                label=f"drill {diameter:g} mm",
            )
    else:
        _check_stepdown(state.cut_levels, expected)


def _check_drill_tool_set(expected: GcodeExpectation, found: tuple[float, ...]) -> None:
    if expected.kind != "drill" or not expected.drill_depths_mm:
        return
    expected_diameters = {diameter for diameter, _depth in expected.drill_depths_mm}
    if expected_diameters != set(found):
        raise GcodeError(
            f"{GATE}: drill tool set {sorted(found)} does not match the expected "
            f"{sorted(expected_diameters)}"
        )


def lint_gcode(
    text: str, limits: GcodeLimits, expected: GcodeExpectation, dialect: Dialect
) -> GcodeLint:
    state = _State()
    comments: list[str] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        for comment in _COMMENT.findall(raw):
            comments.append(comment)
            diameter = parse_drill_change_message(comment)
            if diameter is not None:
                state.active_drill_mm = diameter
        code = _COMMENT.sub("", raw).strip()
        if not code:
            continue
        words = _parse_words(code, lineno, dialect)
        specs = _validate_codes(state, words, dialect, lineno)
        _check_word_placement(state, words, specs, lineno)
        _check_code_requirements(words, specs, lineno)
        _apply_rates(state, words, limits, lineno)
        _apply_modal(state, words, specs)
        _apply_motion(state, words, limits, expected, lineno)
    min_z = _finite(state.min_z, "Z coordinate")
    _check_reached_depth(state, expected, min_z)
    found = _tool_diameters(expected.kind, " ".join(comments))
    _check_diameter(expected.kind, found, expected)
    _check_drill_tool_set(expected, found)
    return GcodeLint(
        kind=expected.kind,
        codes=tuple(sorted(state.codes)),
        min_z_mm=min_z,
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
    "CommandSpec",
    "Dialect",
    "GcodeError",
    "GcodeExpectation",
    "GcodeLimits",
    "GcodeLint",
    "lint_gcode",
    "load_dialect",
]
