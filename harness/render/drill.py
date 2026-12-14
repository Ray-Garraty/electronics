from __future__ import annotations

import re
from dataclasses import dataclass

from harness.render.cam import format_number

_TOOL_LINE = re.compile(r"^\s*T(\d+)\b")
_G0_LINE = re.compile(r"^\s*G0+\b", re.IGNORECASE)
_RETRACT_LINE = re.compile(r"^\s*G0+\s+Z", re.IGNORECASE)
_SPINDLE_LINE = re.compile(r"^\s*G0+\s+S([0-9.]+)", re.IGNORECASE)
_VERSION_LINE = re.compile(r"^\s*\(\s*pcb2gcode\b", re.IGNORECASE)
_XY = re.compile(
    r"X([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s+"
    r"Y([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))"
)
_Z = re.compile(r"Z([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))")
_DRILL_SIZE = re.compile(r"drill size\s+([0-9]+(?:\.[0-9]+)?)\s*mm", re.IGNORECASE)


class DrillRenderError(Exception):
    """The pcb2gcode drill file cannot be split into safe per-bit programs."""


@dataclass(frozen=True)
class DrillTool:
    number: int
    diameter_mm: float
    holes: tuple[tuple[float, float], ...]
    depth_mm: float


@dataclass(frozen=True)
class DrillProgram:
    diameter_mm: float
    token: str
    hole_count: int
    depth_mm: float
    text: str


def drill_token(diameter_mm: float) -> str:
    return format_number(diameter_mm).replace(".", "p")


def _tool_blocks(text: str) -> tuple[tuple[str, ...], tuple[tuple[int, tuple[str, ...]], ...]]:
    lines = text.splitlines()
    first = next((index for index, line in enumerate(lines) if _TOOL_LINE.match(line)), None)
    if first is None:
        return tuple(lines), ()
    header = tuple(lines[:first])
    blocks: list[tuple[int, tuple[str, ...]]] = []
    number: int | None = None
    body: list[str] = []
    for line in lines[first:]:
        match = _TOOL_LINE.match(line)
        if match is not None:
            if number is not None:
                blocks.append((number, tuple(body)))
            number = int(match.group(1))
            body = []
        else:
            body.append(line)
    if number is not None:
        blocks.append((number, tuple(body)))
    return header, tuple(blocks)


def _parse_tool(number: int, body: tuple[str, ...]) -> DrillTool:
    text = "\n".join(body)
    size = _DRILL_SIZE.search(text)
    if size is None:
        raise DrillRenderError(f"drill tool T{number} does not declare its diameter")
    diameter = float(size.group(1))
    if diameter <= 0:
        raise DrillRenderError(f"drill tool T{number} has non-positive diameter")
    holes = tuple(
        (float(x), float(y)) for line in body if _G0_LINE.match(line) for x, y in _XY.findall(line)
    )
    if not holes:
        raise DrillRenderError(f"drill tool T{number} has no hole coordinates")
    depths = [float(value) for line in body for value in _Z.findall(line)]
    negative = [value for value in depths if value < 0]
    if not negative:
        raise DrillRenderError(f"drill tool T{number} has no drill depth")
    return DrillTool(number=number, diameter_mm=diameter, holes=holes, depth_mm=min(negative))


def _peck_levels(depth_mm: float, step_mm: float) -> tuple[float, ...]:
    levels: list[float] = []
    level = -step_mm
    while level > depth_mm + 1e-9:
        levels.append(level)
        level -= step_mm
    levels.append(depth_mm)
    return tuple(levels)


def _coordinate(value: float) -> str:
    return f"{value:.5f}"


def _preamble(header: tuple[str, ...], diameter_mm: float) -> list[str]:
    version = next(
        (line.strip() for line in header if _VERSION_LINE.match(line)),
        "( pcb2gcode )",
    )
    spindle = next(
        (line.strip() for line in header if _SPINDLE_LINE.match(line)),
        None,
    )
    lines = [
        version,
        "( Software-independent Gcode )",
        "",
        "( This file uses 1 drill bit sizes. )",
        f"( Bit sizes: [{format_number(diameter_mm)}mm] )",
        "",
        "G94       (Millimeters per minute feed rate.)",
        "G21       (Units == Millimeters.)",
        "G90       (Absolute coordinates.)",
    ]
    if spindle is not None:
        lines.append(spindle)
    lines.append("")
    return lines


def _is_registration(diameter_mm: float, registration_mm: tuple[float, ...]) -> bool:
    return any(abs(diameter_mm - value) <= 1e-9 for value in registration_mm)


def _program(
    tool: DrillTool,
    z_safe_mm: float,
    z_change_mm: float,
    feed_mm_min: float,
    *,
    max_peck_mm: float,
    depth_mm: float,
) -> list[str]:
    step = min(tool.diameter_mm, max_peck_mm)
    levels = _peck_levels(depth_mm, step)
    lines = [
        f"G00 Z{_coordinate(z_safe_mm)} (Retract to safe Z)",
        "M3      (Spindle on clockwise.)",
        f"G1 F{_coordinate(feed_mm_min)}",
        "",
    ]
    for x, y in tool.holes:
        lines.append(f"G0 X{_coordinate(x)} Y{_coordinate(y)}")
        for level in levels:
            lines.append(f"G1 Z{_coordinate(level)}")
            lines.append(f"G0 Z{_coordinate(z_safe_mm)}")
    lines.extend(
        [
            "",
            f"G00 Z{_coordinate(z_change_mm)} ( All done -- retract )",
            "",
            "M5      (Spindle off.)",
            "G04 P1.000000",
            "M9      (Coolant off.)",
            "M2      (Program end.)",
            "",
        ]
    )
    return lines


def _tokens(tools: tuple[DrillTool, ...]) -> tuple[str, ...]:
    counts: dict[str, int] = {}
    tokens: list[str] = []
    for tool in tools:
        token = drill_token(tool.diameter_mm)
        counts[token] = counts.get(token, 0) + 1
        if counts[token] > 1:
            token = f"{token}_{counts[token]}"
        tokens.append(token)
    return tuple(tokens)


def render_drill_files(
    text: str,
    *,
    z_safe_mm: float,
    z_change_mm: float,
    feed_mm_min: float,
    max_peck_mm: float,
    registration_drill_diameters_mm: tuple[float, ...] = (),
    registration_depth_mm: float | None = None,
) -> tuple[DrillProgram, ...]:
    """Split a pcb2gcode drill file into one guarded program per drill diameter."""
    header, blocks = _tool_blocks(text)
    if not blocks:
        return ()
    tools = tuple(
        sorted(
            (_parse_tool(number, body) for number, body in blocks),
            key=lambda tool: tool.diameter_mm,
            reverse=True,
        )
    )
    tokens = _tokens(tools)
    programs: list[DrillProgram] = []
    for tool, token in zip(tools, tokens, strict=True):
        depth_mm = tool.depth_mm
        if _is_registration(tool.diameter_mm, registration_drill_diameters_mm):
            if registration_depth_mm is None:
                raise DrillRenderError(
                    f"drill tool T{tool.number} ({tool.diameter_mm:g} mm) is a registration "
                    "diameter but no registration depth was supplied"
                )
            depth_mm = registration_depth_mm
        lines = _preamble(header, tool.diameter_mm)
        lines.extend(
            _program(
                tool,
                z_safe_mm,
                z_change_mm,
                feed_mm_min,
                max_peck_mm=max_peck_mm,
                depth_mm=depth_mm,
            )
        )
        programs.append(
            DrillProgram(
                diameter_mm=tool.diameter_mm,
                token=token,
                hole_count=len(tool.holes),
                depth_mm=depth_mm,
                text="\n".join(lines) + "\n",
            )
        )
    return tuple(programs)


__all__ = [
    "DrillProgram",
    "DrillRenderError",
    "DrillTool",
    "drill_token",
    "render_drill_files",
]
