from __future__ import annotations

import re
from dataclasses import dataclass

from harness.render.cam import format_number

_TOOL_LINE = re.compile(r"^\s*T(\d+)\b")
_G0_LINE = re.compile(r"^\s*G0+\b", re.IGNORECASE)
_RETRACT_LINE = re.compile(r"^\s*G0+\s+Z", re.IGNORECASE)
_XY = re.compile(
    r"X([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s+"
    r"Y([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))"
)
_Z = re.compile(r"Z([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))")
_DRILL_SIZE = re.compile(r"drill size\s+([0-9]+(?:\.[0-9]+)?)\s*mm", re.IGNORECASE)


class DrillRenderError(Exception):
    """The pcb2gcode drill file cannot be rewritten into the safe drill procedure."""


@dataclass(frozen=True)
class DrillTool:
    number: int
    diameter_mm: float
    holes: tuple[tuple[float, float], ...]
    depth_mm: float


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
    return DrillTool(
        number=number,
        diameter_mm=diameter,
        holes=holes,
        depth_mm=min(negative),
    )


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


def _tool_block(
    tool: DrillTool,
    index: int,
    z_safe_mm: float,
    z_change_mm: float,
    feed_mm_min: float,
) -> list[str]:
    step = tool.diameter_mm
    levels = _peck_levels(tool.depth_mm, step)
    first_x, first_y = tool.holes[0]
    lines = [
        f"G00 Z{_coordinate(z_change_mm)} (Retract)",
        f"T{index}",
        "M5      (Spindle stop.)",
        "G04 P1.00000",
        f"(MSG, Change tool bit to drill size {format_number(tool.diameter_mm)}mm)",
        "M0      (Temporary machine stop.)",
        f"G0 X{_coordinate(first_x)} Y{_coordinate(first_y)}",
        "(MSG, Z-probe: touch off on copper, set Z0)",
        "M0      (Temporary machine stop.)",
        f"G0 Z{_coordinate(z_safe_mm)}",
        "M3      (Spindle on clockwise.)",
        f"G1 F{_coordinate(feed_mm_min)}",
        "",
    ]
    for x, y in tool.holes:
        lines.append(f"G0 X{_coordinate(x)} Y{_coordinate(y)}")
        for level in levels:
            lines.append(f"G1 Z{_coordinate(level)}")
            lines.append(f"G0 Z{_coordinate(z_safe_mm)}")
    lines.append("")
    return lines


def render_safe_drill(
    text: str,
    *,
    z_safe_mm: float,
    z_change_mm: float,
    feed_mm_min: float,
) -> str:
    """Rewrite a pcb2gcode drill file into the guarded per-bit drilling procedure."""
    header, blocks = _tool_blocks(text)
    if not blocks:
        return text
    tools = sorted(
        (_parse_tool(number, body) for number, body in blocks),
        key=lambda tool: tool.diameter_mm,
        reverse=True,
    )
    lines = [line for line in header if not _RETRACT_LINE.match(line)]
    if lines and lines[-1].strip():
        lines.append("")
    for index, tool in enumerate(tools, start=1):
        lines.extend(_tool_block(tool, index, z_safe_mm, z_change_mm, feed_mm_min))
    lines.extend(
        [
            f"G00 Z{_coordinate(z_change_mm)} ( All done -- retract )",
            "",
            "M5      (Spindle off.)",
            "G04 P1.000000",
            "M9      (Coolant off.)",
            "M2      (Program end.)",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


__all__ = ["DrillRenderError", "DrillTool", "render_safe_drill"]
