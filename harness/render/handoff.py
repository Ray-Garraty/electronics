from __future__ import annotations

from dataclasses import dataclass

from harness.render.cam import format_number


@dataclass(frozen=True)
class RunbookFile:
    order: int
    path: str
    operation: str
    tool: str
    diameters_mm: tuple[float, ...]
    depth_mm: float
    feed_mm_min: float
    spindle_rpm: int
    sha256: str


@dataclass(frozen=True)
class RunbookData:
    board_id: str
    process: str
    machine: str
    board_sha256: str
    constraints_sha256: str
    material_substrate: str
    material_thickness_mm: float
    copper_um_per_side: int
    material_sides: int
    back_copper: str
    surface_finish: str
    stock_xy_mm: tuple[float, float]
    toolpath_x_mm: tuple[float, float]
    toolpath_y_mm: tuple[float, float]
    z_work_mm: float
    z_safe_mm: float
    z_change_mm: float
    max_z_cut_mm: float
    spindle_rpm: int
    max_feed_xy_mm_min: float
    max_feed_z_mm_min: float
    require_height_map: bool
    gcode_dialect: str
    files: tuple[RunbookFile, ...]
    assembly_bom_path: str
    assembly_items: tuple[tuple[str, str, int, str], ...]


def _diameters(values: tuple[float, ...]) -> str:
    if not values:
        return "none"
    return ", ".join(format_number(value) for value in values)


def _file_rows(files: tuple[RunbookFile, ...]) -> list[str]:
    lines = [
        "| Order | File | Operation | Tool | Diameter (mm) | Depth (mm) | Feed (mm/min) "
        "| Spindle (rpm) | SHA-256 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    lines.extend(
        f"| {item.order} | `{item.path}` | {item.operation} | {item.tool} "
        f"| {_diameters(item.diameters_mm)} | {format_number(item.depth_mm)} "
        f"| {format_number(item.feed_mm_min)} | {item.spindle_rpm} | `{item.sha256}` |"
        for item in files
    )
    return lines


def _assembly_rows(items: tuple[tuple[str, str, int, str], ...]) -> list[str]:
    if not items:
        return ["No placeable parts are listed in the assembly BOM."]
    lines = [
        "| Value | Footprint | Quantity | References |",
        "|---|---|---|---|",
    ]
    for value, footprint, quantity, refs in items:
        lines.append(f"| {value} | `{footprint}` | {quantity} | {refs} |")
    return lines


def _back_copper_text(value: str) -> str:
    if value == "floating":
        return "left in place but electrically unconnected; do not treat it as GND"
    if value == "removed":
        return "removed before milling; verify no foil remains around holes"
    if value == "ground_plane":
        return "used as a GND plane; verify the connection and hole clearances"
    if value == "signal":
        return (
            "patterned with routing (components on the front only); not a shield, not tied to GND"
        )
    if value == "absent":
        return "absent (single-sided stock)"
    return value


def _surface_finish_steps(data: RunbookData) -> list[str]:
    if data.surface_finish == "chemical_tin":
        return [
            "1. Clean the milled copper with IPA or a mild abrasive and remove all dust.",
            "2. Apply chemical tin following the manufacturer's instructions.",
            "3. Rinse and dry before soldering.",
            "4. Wear gloves and eye protection, ventilate, and dispose of the spent solution "
            "as instructed.",
        ]
    return [
        "No chemical finish is declared. Clean and flux the copper immediately before "
        "soldering; bare copper oxidizes."
    ]


def _height_map(data: RunbookData) -> list[str]:
    if not data.require_height_map:
        return [
            "The profile does not require a height map. Confirm the copper surface is flat",
            f"within the isolation depth ({format_number(abs(data.z_work_mm))} mm) before running.",
        ]
    low_x = format_number(data.toolpath_x_mm[0])
    high_x = format_number(data.toolpath_x_mm[1])
    low_y = format_number(data.toolpath_y_mm[0])
    high_y = format_number(data.toolpath_y_mm[1])
    return [
        "1. Install the probe and clamp the stock.",
        "2. Open the Universal GCode Sender height-map wizard.",
        f"3. Set the probe area to X{low_x}..{high_x} mm and Y{low_y}..{high_y} mm.",
        "4. Probe the surface and apply the map before installing the cutting tool.",
        f"5. Confirm the mapped residual error stays below {format_number(abs(data.z_work_mm))} mm.",
    ]


def _confirm_block(data: RunbookData, files: tuple[RunbookFile, ...]) -> list[str]:
    by_path = {item.path: item.sha256 for item in files}
    return [
        "```yaml",
        "gate: G8",
        "approved: true",
        "date: <date>",
        "actor: <operator>",
        "rationale: <what was milled and assembled>",
        f'board_sha256: "{data.board_sha256}"',
        f'constraints_sha256: "{data.constraints_sha256}"',
        f'isolation_sha256: "{by_path["gcode/isolation.nc"]}"',
        *(
            [f'isolation_back_sha256: "{by_path["gcode/isolation_back.nc"]}"']
            if "gcode/isolation_back.nc" in by_path
            else []
        ),
        f'drill_sha256: "{by_path["gcode/drill.nc"]}"',
        f'outline_sha256: "{by_path["gcode/outline.nc"]}"',
        'runbook_sha256: "<printed by pcb handoff>"',
        "```",
    ]


def render_runbook(data: RunbookData) -> str:
    isolation = next(item for item in data.files if item.operation == "isolation")
    lines = [
        "# Fabrication runbook",
        "",
        "Generated from the G7 CAM outputs by `pcb handoff`. Do not edit; re-run the gate.",
        "",
        f"- Board: `{data.board_id}`",
        f"- Process: `{data.process}`",
        f"- Machine: `{data.machine}`",
        f"- Board SHA-256: `{data.board_sha256}`",
        f"- Constraints SHA-256: `{data.constraints_sha256}`",
        f"- Stock: {format_number(data.stock_xy_mm[0])} x {format_number(data.stock_xy_mm[1])} mm",
        f"- Material: {data.material_substrate} {format_number(data.material_thickness_mm)} mm, "
        f"{data.copper_um_per_side} um copper/side, {data.material_sides} copper side(s)",
        f"- Back copper: {data.back_copper} ({_back_copper_text(data.back_copper)})",
        f"- Surface finish: {data.surface_finish}",
        f"- Toolpath X: {format_number(data.toolpath_x_mm[0])}.."
        f"{format_number(data.toolpath_x_mm[1])} mm",
        f"- Toolpath Y: {format_number(data.toolpath_y_mm[0])}.."
        f"{format_number(data.toolpath_y_mm[1])} mm",
        f"- Isolation depth: {format_number(data.z_work_mm)} mm",
        f"- Safe Z: {format_number(data.z_safe_mm)} mm",
        f"- Tool-change Z: {format_number(data.z_change_mm)} mm",
        f"- Maximum cut depth: {format_number(data.max_z_cut_mm)} mm",
        f"- Spindle: {data.spindle_rpm} rpm",
        f"- GRBL-safe G-code dialect: `{data.gcode_dialect}`",
        f"- Height map required: {'yes' if data.require_height_map else 'no'}",
        "",
        "## 1. Before you start",
        "",
        f"1. Clamp stock of at least {format_number(data.stock_xy_mm[0])} x "
        f"{format_number(data.stock_xy_mm[1])} mm.",
        "2. Confirm the emergency stop is reachable and the spindle turns freely.",
        "3. Send the files with Universal GCode Sender (UGS).",
        "4. Confirm no file contains a G81 canned cycle.",
        "",
        "## 2. Zeroing",
        "",
        "1. Jog to the lower-left corner of the clamped stock and set X/Y work zero there.",
        f"2. The toolpath stays inside X{format_number(data.toolpath_x_mm[0])}.."
        f"{format_number(data.toolpath_x_mm[1])} mm and Y"
        f"{format_number(data.toolpath_y_mm[0])}.."
        f"{format_number(data.toolpath_y_mm[1])} mm of that zero.",
        f"3. Install the isolation tool and touch off Z on the copper surface at "
        f"{format_number(isolation.diameters_mm[0])} mm effective diameter.",
        "4. Set Z work zero and raise to safe Z.",
        "",
        "## 3. Height map",
        "",
        *_height_map(data),
        "",
        "## 4. File order and tool changes",
        "",
        *_file_rows(data.files),
        "",
        *(
            [
                "1. Run `gcode/isolation.nc` on the front side.",
                "2. Flip the stock using the four corner mounting holes as registration datums "
                "and run `gcode/isolation_back.nc`.",
                "3. Change to each drill diameter listed for `gcode/drill.nc`, re-zero Z, and run it.",
                "4. Run `gcode/outline.nc` last so the board stays attached while milling.",
                "5. On every tool change raise to the tool-change Z, swap the bit, re-zero Z, then resume.",
            ]
            if data.back_copper == "signal"
            else [
                "1. Run `gcode/isolation.nc` first.",
                "2. Change to each drill diameter listed for `gcode/drill.nc`, re-zero Z, and run it.",
                "3. Run `gcode/outline.nc` last so the board stays attached while milling.",
                "4. On every tool change raise to the tool-change Z, swap the bit, re-zero Z, then resume.",
            ]
        ),
        "",
        *(
            [
                "## 4a. Flip and registration",
                "",
                "1. Remove the front tool, raise Z to safe Z, and stop the spindle.",
                "2. Flip the stock using the four corner mounting holes as registration datums.",
                "3. Re-probe the back copper surface and apply the height map before the back cut.",
                "",
            ]
            if data.back_copper == "signal"
            else []
        ),
        "## 5. Run",
        "",
        "1. Stream each file to completion in the order above.",
        f"2. Keep a hand on the emergency stop and watch for Z excursions below "
        f"{format_number(data.max_z_cut_mm)} mm.",
        f"3. Keep XY feeds at or below {format_number(data.max_feed_xy_mm_min)} mm/min and "
        f"Z feeds at or below {format_number(data.max_feed_z_mm_min)} mm/min.",
        "",
        "## 6. Assembly",
        "",
        f"Assembly BOM: `{data.assembly_bom_path}`",
        "",
        *_assembly_rows(data.assembly_items),
        "",
        "### Surface finish",
        "",
        *_surface_finish_steps(data),
        "",
        "## 7. Verification",
        "",
        "1. Inspect the isolation for shorts and incomplete cuts.",
        "2. Confirm every drill hit matches the assembly.",
        "3. Confirm the outline separates the board cleanly and the edges are deburred.",
        "4. Dry-fit the parts against the assembly BOM before soldering.",
        "",
        "## 8. Rollback",
        "",
        "1. Stop the job, raise Z to safe Z, stop the spindle, and return to a safe position.",
        "2. Do not hand-edit NC files. Re-run `pcb gcode`, then `pcb handoff`.",
        "3. If the geometry is wrong, return to G5 or G7; never widen a machine limit.",
        "4. If a part is wrong, return to G2; if a net is wrong, return to G3.",
        "",
        "## 9. Operator confirmation (G8)",
        "",
        "After a successful mill and assembly, record this approval in `spec/decisions.md`",
        "with `approved: true`, the date, actor, rationale and the hashes below.",
        "",
        *_confirm_block(data, data.files),
        "",
    ]
    return "\n".join(lines)


__all__ = ["RunbookData", "RunbookFile", "render_runbook"]
