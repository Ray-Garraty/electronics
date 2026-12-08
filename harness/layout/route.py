from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from harness.layout.board import strip_routing
from harness.layout.tools import LayoutToolError, load_board, pcbnew, save_board

FREEROUTING_TIMEOUT_SECONDS = 900
_OUTCOME = re.compile(r"final score: [0-9.]+ \((\d+) unrouted and (\d+) violations\)")
_DEFAULT_CLEARANCE_MM = 0.15
_DEFAULT_WIDTH_MM = 0.4


@dataclass(frozen=True)
class RouteResult:
    board_path: Path
    dsn_path: Path
    ses_path: Path
    log_path: Path
    passes: int
    unrouted: int
    violations: int


def find_freerouting() -> str:
    binary = shutil.which("freerouting")
    if binary is None:
        raise LayoutToolError(
            "freerouting is missing; run bash scripts/provision/dev_pc/toolchain.sh freerouting"
        )
    return binary


def _constraints(board_root: Path) -> dict[str, object]:
    path = board_root / "design" / "machine_constraints.json"
    if not path.is_file():
        raise LayoutToolError(f"{path} is missing; run pcb machine derive")
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise LayoutToolError(f"{path} cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise LayoutToolError(f"{path} must contain an object")
    return cast(dict[str, object], raw)


def _derived_float(document: dict[str, object], key: str) -> float:
    derived = document.get("derived")
    if not isinstance(derived, dict):
        raise LayoutToolError("machine_constraints.json has no derived object")
    value = cast(dict[str, object], derived).get(key)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise LayoutToolError(f"machine_constraints.json derived.{key} must be a number")
    return float(value)


def _project(board_root: Path) -> dict[str, object]:
    projects = sorted((board_root / "design").glob("*.kicad_pro"))
    if len(projects) != 1:
        raise LayoutToolError(
            f"{board_root / 'design'} must contain exactly one .kicad_pro; found {len(projects)}"
        )
    try:
        raw = cast(object, json.loads(projects[0].read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise LayoutToolError(f"{projects[0]} cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise LayoutToolError(f"{projects[0]} must contain an object")
    return cast(dict[str, object], raw)


def _mapping(value: object) -> dict[str, object] | None:
    return cast(dict[str, object], value) if isinstance(value, dict) else None


def _project_minima(board_root: Path) -> tuple[float, float]:
    document = _project(board_root)
    board = _mapping(document.get("board"))
    settings = _mapping(board.get("design_settings")) if board is not None else None
    rules = _mapping(settings.get("rules")) if settings is not None else None
    net_settings = _mapping(document.get("net_settings"))
    classes = net_settings.get("classes") if net_settings is not None else None
    clearances: list[float] = []
    widths: list[float] = []
    if rules is not None:
        clearance = rules.get("min_clearance")
        width = rules.get("min_track_width")
        if isinstance(clearance, int | float) and not isinstance(clearance, bool):
            clearances.append(float(clearance))
        if isinstance(width, int | float) and not isinstance(width, bool):
            widths.append(float(width))
    if isinstance(classes, list):
        for item in cast(list[object], classes):
            record = _mapping(item)
            if record is None:
                continue
            clearance = record.get("clearance")
            width = record.get("track_width")
            if isinstance(clearance, int | float) and not isinstance(clearance, bool):
                clearances.append(float(clearance))
            if isinstance(width, int | float) and not isinstance(width, bool):
                widths.append(float(width))
    return (
        max(clearances, default=0.0),
        max(widths, default=0.0),
    )


def _effective(board_root: Path) -> tuple[float, float]:
    constraints = _constraints(board_root)
    clearance = max(
        _derived_float(constraints, "min_clearance_mm"),
        _project_minima(board_root)[0],
        _DEFAULT_CLEARANCE_MM,
    )
    width = max(
        _derived_float(constraints, "min_width_mm"),
        _project_minima(board_root)[1],
        _DEFAULT_WIDTH_MM,
    )
    return clearance, width


def _configure(board: Any, board_root: Path) -> tuple[float, float]:
    module = pcbnew()
    clearance, width = _effective(board_root)
    settings = board.GetDesignSettings()
    settings.m_MinClearance = module.FromMM(clearance)
    settings.m_TrackMinWidth = module.FromMM(width)
    classes = board.GetAllNetClasses()
    if "Default" not in classes:
        raise LayoutToolError("board has no Default netclass")
    netclass = classes["Default"]
    netclass.SetClearance(module.FromMM(clearance))
    netclass.SetTrackWidth(module.FromMM(width))
    return clearance, width


def export_dsn(board_path: Path, dsn_path: Path, board_root: Path) -> Path:
    module = pcbnew()
    board = load_board(board_path)
    _configure(board, board_root)
    dsn_path.parent.mkdir(parents=True, exist_ok=True)
    if not module.ExportSpecctraDSN(board, str(dsn_path.resolve())):
        raise LayoutToolError(f"KiCad could not export a Specctra DSN to {dsn_path}")
    return dsn_path


def run_freerouting(
    dsn_path: Path,
    ses_path: Path,
    passes: int,
    log_path: Path,
) -> tuple[int, int]:
    if passes < 1:
        raise LayoutToolError("routing passes must be >= 1")
    binary = find_freerouting()
    ses_path.parent.mkdir(parents=True, exist_ok=True)
    command = [binary, "-de", str(dsn_path.resolve()), "-do", str(ses_path.resolve())]
    command.extend(["-mp", str(passes)])
    try:
        completed = subprocess.run(  # noqa: S603  # argv is explicit and tool path is provisioned
            command,
            cwd=dsn_path.parent,
            capture_output=True,
            text=True,
            check=False,
            timeout=FREEROUTING_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise LayoutToolError(f"freerouting exceeded {FREEROUTING_TIMEOUT_SECONDS} s") from exc
    output = completed.stdout + completed.stderr
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(output, encoding="utf-8")
    if completed.returncode != 0:
        tail = "\n".join(output.strip().splitlines()[-10:])
        raise LayoutToolError(f"freerouting failed (exit {completed.returncode}):\n{tail}")
    if not ses_path.is_file():
        raise LayoutToolError("freerouting finished without writing a session file")
    matches = _OUTCOME.findall(output)
    if not matches:
        raise LayoutToolError("freerouting did not report an unrouted/violation count")
    unrouted, violations = matches[-1]
    return int(unrouted), int(violations)


def import_ses(board_path: Path, ses_path: Path, output_path: Path) -> Path:
    module = pcbnew()
    board = load_board(board_path)
    if not module.ImportSpecctraSES(board, str(ses_path.resolve())):
        raise LayoutToolError(f"KiCad could not import {ses_path}")
    save_board(board, output_path)
    return output_path


def route_board(
    board_path: Path,
    board_root: Path,
    work_dir: Path,
    passes: int = 60,
    output_path: Path | None = None,
) -> RouteResult:
    board_path = board_path.resolve()
    board_root = board_root.resolve()
    output_path = (output_path or board_path).resolve()
    work_dir = work_dir.resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    unrouted_board = work_dir / "unrouted.kicad_pcb"
    strip_routing(board_path, unrouted_board)
    dsn_path = work_dir / "board.dsn"
    ses_path = work_dir / "board.ses"
    log_path = work_dir / "freerouting.log"
    export_dsn(unrouted_board, dsn_path, board_root)
    unrouted, violations = run_freerouting(dsn_path, ses_path, passes, log_path)
    import_ses(unrouted_board, ses_path, output_path)
    return RouteResult(
        board_path=output_path,
        dsn_path=dsn_path,
        ses_path=ses_path,
        log_path=log_path,
        passes=passes,
        unrouted=unrouted,
        violations=violations,
    )


def drc_counts(board_path: Path, board_root: Path, work_dir: Path) -> tuple[int, int, int]:
    from harness.gates.drc import DrcError, run_drc

    staging = work_dir / "drc"
    if staging.exists():
        shutil.rmtree(staging)
    design = staging / "design"
    design.mkdir(parents=True)
    shutil.copy2(board_path, design / "board.kicad_pcb")
    projects = sorted((board_root / "design").glob("*.kicad_pro"))
    if len(projects) != 1:
        raise LayoutToolError("board root must contain exactly one .kicad_pro")
    shutil.copy2(projects[0], design / "board.kicad_pro")
    rules = board_root / "design" / "rules.kicad_dru"
    if not rules.is_file():
        raise LayoutToolError(f"{rules} is missing; run pcb machine derive")
    shutil.copy2(rules, design / "rules.kicad_dru")
    try:
        report = run_drc(staging.resolve())
    except DrcError as exc:
        raise LayoutToolError(str(exc)) from exc
    return len(report.errors), len(report.warnings), report.unconnected
