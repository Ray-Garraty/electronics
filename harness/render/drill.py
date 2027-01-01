from __future__ import annotations

import re
from dataclasses import dataclass

from harness.common.gcode_contract import (
    drill_change_message,
    drill_probe_ready_message,
)
from harness.render.cam import format_number

_TOOL_LINE = re.compile(r"^\s*T(\d+)\b")
_G0_LINE = re.compile(r"^\s*G0+\b", re.IGNORECASE)
_SPINDLE_LINE = re.compile(r"^\s*G0+\s+S([0-9.]+)", re.IGNORECASE)
_VERSION_LINE = re.compile(r"^\s*\(\s*pcb2gcode\b", re.IGNORECASE)
_XY = re.compile(
    r"X([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s+"
    r"Y([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))"
)
_Z = re.compile(r"Z([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))")
_DRILL_SIZE = re.compile(r"drill size\s+([0-9]+(?:\.[0-9]+)?)\s*mm", re.IGNORECASE)


class DrillRenderError(Exception):
    """The pcb2gcode drill file cannot be rendered as one safe program."""


@dataclass(frozen=True)
class DrillTool:
    number: int
    diameter_mm: float
    holes: tuple[tuple[float, float], ...]
    depth_mm: float


@dataclass(frozen=True)
class DrillSpec:
    diameter_mm: float
    hole_count: int
    depth_mm: float


@dataclass(frozen=True)
class DrillProgram:
    tools: tuple[DrillSpec, ...]
    text: str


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


def _preamble(header: tuple[str, ...], tools: tuple[DrillSpec, ...]) -> list[str]:
    version = next(
        (line.strip() for line in header if _VERSION_LINE.match(line)),
        "( pcb2gcode )",
    )
    spindle = next(
        (line.strip() for line in header if _SPINDLE_LINE.match(line)),
        None,
    )
    sizes = " ".join(f"[{format_number(tool.diameter_mm)}mm]" for tool in tools)
    lines = [
        version,
        "( Software-independent Gcode )",
        "",
        f"( This file uses {len(tools)} drill bit sizes. )",
        f"( Bit sizes: {sizes} )",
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


def _tool_section(
    tool: DrillTool,
    spec: DrillSpec,
    z_safe_mm: float,
    z_change_mm: float,
    feed_mm_min: float,
    *,
    max_peck_mm: float,
) -> list[str]:
    step = min(tool.diameter_mm, max_peck_mm)
    levels = _peck_levels(spec.depth_mm, step)
    lines = [
        f"(MSG, {drill_change_message(spec.diameter_mm)})",
        "M0      (Temporary machine stop.)",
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
            "",
        ]
    )
    return lines


def render_drill_program(
    text: str,
    *,
    z_safe_mm: float,
    z_change_mm: float,
    feed_mm_min: float,
    max_peck_mm: float,
    registration_drill_diameters_mm: tuple[float, ...] = (),
    registration_depth_mm: float | None = None,
) -> DrillProgram | None:
    """Render one guarded program that pauses before every drill diameter."""
    header, blocks = _tool_blocks(text)
    if not blocks:
        return None
    tools = tuple(
        sorted(
            (_parse_tool(number, body) for number, body in blocks),
            key=lambda tool: tool.diameter_mm,
            reverse=True,
        )
    )
    specs: list[DrillSpec] = []
    depths: list[float] = []
    for tool in tools:
        depth_mm = tool.depth_mm
        if _is_registration(tool.diameter_mm, registration_drill_diameters_mm):
            if registration_depth_mm is None:
                raise DrillRenderError(
                    f"drill tool T{tool.number} ({tool.diameter_mm:g} mm) is a registration "
                    "diameter but no registration depth was supplied"
                )
            depth_mm = registration_depth_mm
        specs.append(
            DrillSpec(
                diameter_mm=tool.diameter_mm,
                hole_count=len(tool.holes),
                depth_mm=depth_mm,
            )
        )
        depths.append(depth_mm)
    lines = _preamble(header, tuple(specs))
    for tool, spec in zip(tools, specs, strict=True):
        lines.extend(
            _tool_section(
                tool,
                spec,
                z_safe_mm,
                z_change_mm,
                feed_mm_min,
                max_peck_mm=max_peck_mm,
            )
        )
    lines.extend(
        [
            "M9      (Coolant off.)",
            "M2      (Program end.)",
            "",
        ]
    )
    return DrillProgram(tools=tuple(specs), text="\n".join(lines) + "\n")


__all__ = [
    "DrillProgram",
    "DrillRenderError",
    "DrillSpec",
    "DrillTool",
    "drill_change_message",
    "drill_probe_ready_message",
    "render_drill_program",
]
