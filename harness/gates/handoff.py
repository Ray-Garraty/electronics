from __future__ import annotations

import csv
import hashlib
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from harness.gates.cam import CamError, G7Result, check_g7
from harness.gates.constraints import ConstraintsError, LoadedConstraints, load_constraints
from harness.gates.decisions import Decision, DecisionError, require_approval
from harness.gates.fabrication import BOM_PATH
from harness.gates.machine import Limits, MachineError, load_limits, profile_paths
from harness.render.handoff import RunbookData, RunbookFile, render_runbook, runbook_sha256

GATE = "G8"
RUNBOOK_PATH = Path("gcode") / "runbook.md"
POSTMORTEM_PATH = Path("reports") / "postmortem.md"
_ORIGIN_TOLERANCE = 1e-3


class HandoffError(Exception):
    """The Stage 8 runbook cannot be produced or G8 is not confirmed."""


@dataclass(frozen=True)
class G8Result:
    board_sha256: str
    constraints_sha256: str
    runbook_path: Path
    runbook_sha256: str
    postmortem_path: Path
    isolation_sha256: str
    drill_sha256: dict[str, str]
    outline_sha256: str
    approval: Decision
    isolation_back_sha256: str | None = None


def _sha256_file(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        raise HandoffError(f"{GATE}: cannot hash '{path}': {exc}") from exc


def _relative(board_root: Path, path: Path) -> str:
    return path.relative_to(board_root).as_posix()


def _require_postmortem(board_root: Path) -> Path:
    path = board_root / POSTMORTEM_PATH
    if not path.is_file():
        raise HandoffError(
            f"{GATE}: reports/postmortem.md is missing; mill and assemble the board, "
            "then record the postmortem before approving G8"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HandoffError(f"{GATE}: cannot read reports/postmortem.md: {exc}") from exc
    if not text.strip():
        raise HandoffError(
            f"{GATE}: reports/postmortem.md is empty; record the mill and assembly notes "
            "before approving G8"
        )
    return path


def _assembly_bom(board_root: Path) -> tuple[str, tuple[tuple[str, str, int, str], ...]]:
    path = board_root / BOM_PATH
    if not path.is_file():
        raise HandoffError(f"{GATE}: fabrication/bom_assembly.csv is missing; run pcb gerbers")
    try:
        rows = list(csv.reader(path.read_text(encoding="utf-8").splitlines()))
    except OSError as exc:
        raise HandoffError(f"{GATE}: cannot read fabrication/bom_assembly.csv: {exc}") from exc
    if not rows or rows[0] != ["value", "footprint", "quantity", "refs"]:
        raise HandoffError(
            f"{GATE}: fabrication/bom_assembly.csv has an unexpected header; run pcb gerbers"
        )
    items: list[tuple[str, str, int, str]] = []
    for index, row in enumerate(rows[1:], start=2):
        if len(row) != 4:
            raise HandoffError(
                f"{GATE}: fabrication/bom_assembly.csv line {index} is malformed; run pcb gerbers"
            )
        try:
            quantity = int(row[2])
        except ValueError as exc:
            raise HandoffError(
                f"{GATE}: fabrication/bom_assembly.csv line {index} has a non-integer quantity"
            ) from exc
        items.append((row[0], row[1], quantity, row[3]))
    return _relative(board_root, path), tuple(items)


def _toolpath_bounds(g7: G7Result) -> tuple[tuple[float, float], tuple[float, float]]:
    lints = [g7.isolation, *(artifact.lint for artifact in g7.drills), g7.outline]
    if g7.isolation_back is not None:
        lints.append(g7.isolation_back)
    x_bounds = (
        min(item.min_x_mm for item in lints),
        max(item.max_x_mm for item in lints),
    )
    y_bounds = (
        min(item.min_y_mm for item in lints),
        max(item.max_y_mm for item in lints),
    )
    return x_bounds, y_bounds


def _swept_stock_bounds(g7: G7Result) -> tuple[float, float]:
    lints = [g7.isolation, *(artifact.lint for artifact in g7.drills), g7.outline]
    if g7.isolation_back is not None:
        lints.append(g7.isolation_back)
    max_x = 0.0
    max_y = 0.0
    for lint in lints:
        radius = max(lint.tool_diameters_mm, default=0.0) / 2.0
        max_x = max(max_x, lint.max_x_mm + radius)
        max_y = max(max_y, lint.max_y_mm + radius)
    return (float(math.ceil(max_x - 1e-9)), float(math.ceil(max_y - 1e-9)))


def _check_origin(
    x_bounds: tuple[float, float],
    y_bounds: tuple[float, float],
    constraints: LoadedConstraints,
) -> None:
    stock = constraints.stock_xy_mm
    if x_bounds[0] < -_ORIGIN_TOLERANCE or y_bounds[0] < -_ORIGIN_TOLERANCE:
        raise HandoffError(
            f"{GATE}: CAM toolpaths use negative coordinates "
            f"(X{x_bounds[0]:g}, Y{y_bounds[0]:g}); add 'zero-start = 1' to the "
            "machine millproject template and re-run pcb gcode"
        )
    if x_bounds[1] > stock[0] + _ORIGIN_TOLERANCE or y_bounds[1] > stock[1] + _ORIGIN_TOLERANCE:
        raise HandoffError(
            f"{GATE}: CAM toolpaths reach X{x_bounds[1]:g} Y{y_bounds[1]:g} mm but the stock "
            f"is {stock[0]:g}x{stock[1]:g} mm; re-zero the machine profile stock"
        )


def _runbook_data(
    g7: G7Result,
    constraints: LoadedConstraints,
    limits: Limits,
    process: str,
    board_root: Path,
    assembly_bom_path: str,
    assembly_items: tuple[tuple[str, str, int, str], ...],
    generated_at: str,
) -> RunbookData:
    files: list[RunbookFile] = [
        RunbookFile(
            order=1,
            path=_relative(board_root, g7.isolation_path),
            operation="isolation",
            tool="isolation V-bit",
            diameters_mm=(constraints.isolation_effective_diameter_mm,),
            depth_mm=constraints.z_work_mm,
            feed_mm_min=g7.settings.mill_feed_mm_min,
            spindle_rpm=g7.settings.spindle_rpm,
            sha256=_sha256_file(g7.isolation_path),
            angle_deg=constraints.isolation_angle_deg,
            tip_mm=constraints.isolation_tip_mm,
        )
    ]
    for artifact in g7.drills:
        files.append(
            RunbookFile(
                order=len(files) + 1,
                path=artifact.path.as_posix(),
                operation="drill",
                tool="drill bits",
                diameters_mm=(artifact.diameter_mm,),
                depth_mm=limits.max_z_cut,
                feed_mm_min=g7.settings.drill_feed_mm_min,
                spindle_rpm=g7.settings.spindle_rpm,
                sha256=_sha256_file(board_root / artifact.path),
            )
        )
    if g7.isolation_back_path is not None:
        files.append(
            RunbookFile(
                order=len(files) + 1,
                path=_relative(board_root, g7.isolation_back_path),
                operation="isolation_back",
                tool="isolation V-bit",
                diameters_mm=(constraints.isolation_effective_diameter_mm,),
                depth_mm=constraints.z_work_mm,
                feed_mm_min=g7.settings.mill_feed_mm_min,
                spindle_rpm=g7.settings.spindle_rpm,
                sha256=_sha256_file(g7.isolation_back_path),
                angle_deg=constraints.isolation_angle_deg,
                tip_mm=constraints.isolation_tip_mm,
            )
        )
    files.append(
        RunbookFile(
            order=len(files) + 1,
            path=_relative(board_root, g7.outline_path),
            operation="outline",
            tool="outline endmill",
            diameters_mm=(constraints.outline_effective_diameter_mm,),
            depth_mm=limits.max_z_cut,
            feed_mm_min=g7.settings.cut_feed_mm_min,
            spindle_rpm=g7.settings.spindle_rpm,
            sha256=_sha256_file(g7.outline_path),
        )
    )
    x_bounds, y_bounds = _toolpath_bounds(g7)
    recommended_stock = _swept_stock_bounds(g7)
    return RunbookData(
        board_id=constraints.board_id,
        process=process,
        machine=constraints.machine,
        board_sha256=g7.board_sha256,
        constraints_sha256=constraints.constraints_sha256,
        material_substrate=constraints.material.substrate,
        material_thickness_mm=constraints.material.thickness_mm,
        copper_um_per_side=constraints.material.copper_um_per_side,
        material_sides=constraints.material.sides,
        back_copper=constraints.material.back_copper,
        surface_finish=constraints.material.surface_finish,
        board_size_mm=g7.board_size_mm,
        mirror_axis_mm=g7.mirror_axis_mm,
        toolpath_x_mm=x_bounds,
        toolpath_y_mm=y_bounds,
        recommended_stock_mm=recommended_stock,
        z_work_mm=constraints.z_work_mm,
        z_safe_mm=limits.safe_z,
        z_change_mm=limits.z_change,
        max_z_cut_mm=limits.max_z_cut,
        spindle_rpm=g7.settings.spindle_rpm,
        max_feed_xy_mm_min=limits.max_feed_xy,
        max_feed_z_mm_min=limits.max_feed_z,
        require_height_map=limits.require_height_map,
        gcode_dialect=limits.gcode_dialect,
        files=tuple(files),
        drill_tools=tuple((artifact.diameter_mm, artifact.hole_count) for artifact in g7.drills),
        assembly_bom_path=assembly_bom_path,
        assembly_items=assembly_items,
        generated_at=generated_at,
    )


def _write_runbook(board_root: Path, text: str) -> Path:
    path = board_root / RUNBOOK_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise HandoffError(f"{GATE}: cannot write gcode/runbook.md: {exc}") from exc
    return path


def check_g8(
    repo_root: Path,
    board_root: Path,
    board_id: str,
    machine: str,
    process: str,
) -> G8Result:
    try:
        g7 = check_g7(repo_root, board_root, board_id, machine)
    except CamError as exc:
        raise HandoffError(str(exc)) from exc
    try:
        constraints = load_constraints(board_root, board_id)
        _, limits_path = profile_paths(repo_root, machine)
        limits = load_limits(limits_path)
    except (ConstraintsError, MachineError) as exc:
        raise HandoffError(f"{GATE}: {exc}") from exc
    postmortem = _require_postmortem(board_root)
    assembly_bom_path, assembly_items = _assembly_bom(board_root)
    x_bounds, y_bounds = _toolpath_bounds(g7)
    _check_origin(x_bounds, y_bounds, constraints)
    generated_at = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    data = _runbook_data(
        g7,
        constraints,
        limits,
        process,
        board_root,
        assembly_bom_path,
        assembly_items,
        generated_at,
    )
    runbook = _write_runbook(board_root, render_runbook(data))
    isolation_sha = _sha256_file(g7.isolation_path)
    outline_sha = _sha256_file(g7.outline_path)
    try:
        runbook_text = runbook.read_text(encoding="utf-8")
    except OSError as exc:
        raise HandoffError(f"{GATE}: cannot read gcode/runbook.md: {exc}") from exc
    runbook_sha = runbook_sha256(runbook_text)
    drill_sha = {
        f"{artifact.path.stem}_sha256": _sha256_file(board_root / artifact.path)
        for artifact in g7.drills
    }
    hashes: dict[str, str] = {
        "board_sha256": g7.board_sha256,
        "constraints_sha256": constraints.constraints_sha256,
        "isolation_sha256": isolation_sha,
        **drill_sha,
        "outline_sha256": outline_sha,
        "runbook_sha256": runbook_sha,
    }
    labels = {
        "board_sha256": "design/board.kicad_pcb hash",
        "constraints_sha256": "derived machine constraints hash",
        "isolation_sha256": f"{_relative(board_root, g7.isolation_path)} hash",
        "outline_sha256": f"{_relative(board_root, g7.outline_path)} hash",
        "runbook_sha256": "gcode/runbook.md hash (excluding generation timestamp)",
    }
    for artifact in g7.drills:
        labels[f"{artifact.path.stem}_sha256"] = f"{artifact.path.as_posix()} hash"
    isolation_back_sha: str | None = None
    if g7.isolation_back_path is not None:
        isolation_back_sha = _sha256_file(g7.isolation_back_path)
        hashes["isolation_back_sha256"] = isolation_back_sha
        labels["isolation_back_sha256"] = f"{_relative(board_root, g7.isolation_back_path)} hash"
    try:
        approval = require_approval(board_root, "G8", hashes, GATE, labels=labels)
    except DecisionError as exc:
        raise HandoffError(str(exc)) from exc
    return G8Result(
        board_sha256=g7.board_sha256,
        constraints_sha256=constraints.constraints_sha256,
        runbook_path=runbook,
        runbook_sha256=runbook_sha,
        postmortem_path=postmortem,
        isolation_sha256=isolation_sha,
        drill_sha256=drill_sha,
        outline_sha256=outline_sha,
        approval=approval,
        isolation_back_sha256=isolation_back_sha,
    )


__all__ = [
    "GATE",
    "POSTMORTEM_PATH",
    "RUNBOOK_PATH",
    "G8Result",
    "HandoffError",
    "check_g8",
]
