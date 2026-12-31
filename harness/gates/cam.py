from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.common.hashing import require_sha256_file
from harness.common.toolchain import require_tool
from harness.gates.constraints import ConstraintsError, LoadedConstraints, load_constraints
from harness.gates.decisions import Decision, DecisionError, require_approval
from harness.gates.fabrication import MANIFEST_PATH
from harness.gates.gcode import (
    Dialect,
    GcodeError,
    GcodeExpectation,
    GcodeLimits,
    GcodeLint,
    lint_gcode,
    load_dialect,
)
from harness.gates.machine import (
    MACHINE_DIR,
    Limits,
    MachineConstraints,
    MachineError,
    board_fits_stock,
    load_limits,
    profile_paths,
)
from harness.gates.pcb import BOARD_PATH
from harness.render.cam import MillprojectError, format_number, render_millproject
from harness.render.drill import DrillProgram, DrillRenderError, render_drill_files
from harness.schemas.manifest import (
    CAM_OVERRIDES_SCHEMA,
    MANUFACTURING_MANIFEST_SCHEMA,
    ManifestError,
    validate_document,
)
from scripts.postprocessing.gcode_multipass import DEFAULT_LEVELS, multipass
from scripts.postprocessing.gcode_soft_plunge import soft_plunge

GATE = "G7"
TEMPLATE_FILENAME = "millproject.template"
GCODE_DIR = Path("gcode")
MILLPROJECT_PATH = GCODE_DIR / "millproject"
ISOLATION_PATH = GCODE_DIR / "isolation_top.nc"
ISOLATION_BACK_PATH = GCODE_DIR / "isolation_back.nc"
DRILL_PATH = GCODE_DIR / "drill.nc"
OUTLINE_PATH = GCODE_DIR / "outline.nc"
REPORT_PATH = GCODE_DIR / "cam_report.md"
OVERRIDES_PATH = Path("cam") / "overrides.yaml"
TIMEOUT_SECONDS = 300

_KNOWN_OVERRIDES = ("mill_feed", "cut_feed", "drill_feed", "spindle_rpm")


class CamError(Exception):
    """The Stage 7 CAM outputs cannot be produced or fail G7."""


@dataclass(frozen=True)
class CamSettings:
    mill_feed_mm_min: float
    cut_feed_mm_min: float
    drill_feed_mm_min: float
    spindle_rpm: int


@dataclass(frozen=True)
class G6Source:
    copper_front: Path
    outline: Path
    drill: Path
    board_size_mm: tuple[float, float]
    copper_back: Path | None = None


@dataclass(frozen=True)
class DrillArtifact:
    path: Path
    diameter_mm: float
    hole_count: int
    depth_mm: float
    lint: GcodeLint


@dataclass(frozen=True)
class G7Result:
    board_sha256: str
    constraints_sha256: str
    millproject_path: Path
    millproject_sha256: str
    isolation_path: Path
    drills: tuple[DrillArtifact, ...]
    outline_path: Path
    isolation: GcodeLint
    outline: GcodeLint
    dialect_id: str
    dialect_sha256: str
    generator_flags: tuple[str, ...]
    settings: CamSettings
    board_xy_mm: tuple[float, float]
    board_size_mm: tuple[float, float]
    report_path: Path
    approval: Decision
    isolation_back_path: Path | None = None
    isolation_back: GcodeLint | None = None
    mirror_axis_mm: float = 0.0


_PCB2GCODE_HINT = (
    f"{GATE}: pcb2gcode is missing; run scripts/provision/dev_pc/toolchain.sh pcb2gcode"
)


def _board_path(board_root: Path) -> Path:
    board = board_root / BOARD_PATH
    if not board.is_file():
        raise CamError(f"{GATE}: design/board.kicad_pcb is missing; author the layout")
    return board


def _limit(name: str, value: object) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise CamError(f"{GATE}: cam override '{name}' must be a number")
    return float(value)


def load_cam_overrides(path: Path) -> dict[str, object]:
    if not path.is_file():
        return {}
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as exc:
        raise CamError(f"{GATE}: cam/overrides.yaml is not valid YAML: {exc}") from exc
    except OSError as exc:
        raise CamError(f"{GATE}: cam/overrides.yaml cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise CamError(f"{GATE}: cam/overrides.yaml must be a mapping")
    document = cast(dict[str, object], raw)
    try:
        validate_document(document, CAM_OVERRIDES_SCHEMA, "cam/overrides.yaml")
    except ManifestError as exc:
        raise CamError(f"{GATE}: {exc}") from exc
    return document


def _override_values(document: dict[str, object]) -> dict[str, float]:
    return {name: _limit(name, document[name]) for name in _KNOWN_OVERRIDES if name in document}


def _registration_diameters(document: dict[str, object]) -> tuple[float, ...]:
    raw = document.get("registration_drill_diameters_mm", [])
    if not isinstance(raw, list):
        raise CamError(f"{GATE}: cam override 'registration_drill_diameters_mm' must be a list")
    return tuple(
        _limit("registration_drill_diameters_mm", item) for item in cast(list[object], raw)
    )


def load_cam_settings(document: dict[str, object], limits: Limits) -> CamSettings:
    overrides = _override_values(document)
    mill_feed = overrides.get("mill_feed", limits.max_feed_xy)
    cut_feed = overrides.get("cut_feed", limits.max_feed_xy)
    drill_feed = overrides.get("drill_feed", limits.max_feed_z)
    spindle = overrides.get("spindle_rpm", float(limits.max_spindle_rpm))
    _within("mill_feed", mill_feed, limits.max_feed_xy)
    _within("cut_feed", cut_feed, limits.max_feed_xy)
    _within("drill_feed", drill_feed, limits.max_feed_z)
    _within("spindle_rpm", spindle, float(limits.max_spindle_rpm))
    return CamSettings(
        mill_feed_mm_min=mill_feed,
        cut_feed_mm_min=cut_feed,
        drill_feed_mm_min=drill_feed,
        spindle_rpm=int(spindle),
    )


def _within(name: str, value: float, maximum: float) -> None:
    if value <= 0 or value > maximum:
        raise CamError(f"{GATE}: cam override '{name}'={value:g} is outside (0, {maximum:g}]")


def load_g6_source(
    board_root: Path, board_sha: str, constraints_sha: str | None = None
) -> G6Source:
    path = board_root / MANIFEST_PATH
    if not path.is_file():
        raise CamError(
            f"{GATE}: fabrication/manufacturing_manifest.json is missing; run pcb gerbers"
        )
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise CamError(f"{GATE}: manufacturing manifest is not valid JSON: {exc}") from exc
    except OSError as exc:
        raise CamError(f"{GATE}: manufacturing manifest cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise CamError(f"{GATE}: manufacturing manifest must be an object")
    document = cast(dict[str, object], raw)
    try:
        validate_document(document, MANUFACTURING_MANIFEST_SCHEMA, "manufacturing manifest")
    except ManifestError as exc:
        raise CamError(f"{GATE}: {exc}") from exc
    if document.get("board_sha256") != board_sha:
        raise CamError(
            f"{GATE}: fabrication outputs belong to a different board than the G5-approved design"
        )
    if constraints_sha is not None and document.get("constraints_sha256") != constraints_sha:
        raise CamError(
            f"{GATE}: fabrication outputs use different machine constraints than G5; "
            "re-run pcb gerbers"
        )
    layers = _layers(board_root, document)
    drill = _file_entry(board_root, document, "drill")
    front = layers.get("copper") or layers.get("copper_front")
    if front is None or "outline" not in layers:
        raise CamError(f"{GATE}: manufacturing manifest lacks front copper or outline")
    return G6Source(
        copper_front=front,
        copper_back=layers.get("copper_back"),
        outline=layers["outline"],
        drill=drill,
        board_size_mm=_board_size(document),
    )


def _board_size(document: dict[str, object]) -> tuple[float, float]:
    raw = document.get("outline")
    if not isinstance(raw, dict):
        raise CamError(f"{GATE}: manufacturing manifest has no outline entry")
    outline = cast(dict[str, object], raw)
    raw_bbox = outline.get("bbox_mm")
    if not isinstance(raw_bbox, list):
        raise CamError(f"{GATE}: manufacturing manifest outline bbox is malformed")
    bbox = cast(list[object], raw_bbox)
    if len(bbox) != 2:
        raise CamError(f"{GATE}: manufacturing manifest outline bbox is malformed")
    size: list[float] = []
    for value in bbox:
        if not isinstance(value, int | float) or isinstance(value, bool):
            raise CamError(f"{GATE}: manufacturing manifest outline bbox is malformed")
        size.append(float(value))
    return (size[0], size[1])


def _layers(board_root: Path, document: dict[str, object]) -> dict[str, Path]:
    raw = document.get("layers")
    if not isinstance(raw, list):
        raise CamError(f"{GATE}: manufacturing manifest has no layer list")
    layers: dict[str, Path] = {}
    for item in cast(list[object], raw):
        if not isinstance(item, dict):
            raise CamError(f"{GATE}: manufacturing manifest layer entry is malformed")
        entry = cast(dict[str, object], item)
        function = entry.get("function")
        file = entry.get("file")
        digest = entry.get("sha256")
        if not isinstance(function, str) or not isinstance(file, str):
            raise CamError(f"{GATE}: manufacturing manifest layer lacks function or file")
        path = Path(file)
        if require_sha256_file(board_root / path, CamError, GATE) != digest:
            raise CamError(f"{GATE}: '{file}' was modified after G6; re-run pcb gerbers")
        layers[function] = path
    if not ({"copper", "copper_front"} & set(layers)) or "outline" not in layers:
        raise CamError(f"{GATE}: manufacturing manifest lacks front copper or outline layer")
    return layers


def _file_entry(board_root: Path, document: dict[str, object], key: str) -> Path:
    raw = document.get(key)
    if not isinstance(raw, dict):
        raise CamError(f"{GATE}: manufacturing manifest has no '{key}' entry")
    entry = cast(dict[str, object], raw)
    file = entry.get("file")
    digest = entry.get("sha256")
    if not isinstance(file, str):
        raise CamError(f"{GATE}: manufacturing manifest '{key}' has no file")
    path = Path(file)
    if require_sha256_file(board_root / path, CamError, GATE) != digest:
        raise CamError(f"{GATE}: '{file}' was modified after G6; re-run pcb gerbers")
    return path


def _require_g5(board_root: Path, board_sha: str, constraints_sha: str) -> Decision:
    try:
        return require_approval(
            board_root,
            "G5",
            {"board_sha256": board_sha, "constraints_sha256": constraints_sha},
            GATE,
            labels={
                "board_sha256": "design/board.kicad_pcb hash",
                "constraints_sha256": "derived machine constraints hash",
            },
        )
    except DecisionError as exc:
        raise CamError(str(exc)) from exc


def render_millproject_text(
    repo_root: Path,
    machine: str,
    constraints: LoadedConstraints | MachineConstraints,
    limits: Limits,
    settings: CamSettings,
    mirror_axis_mm: float,
) -> str:
    template = repo_root / MACHINE_DIR / machine / TEMPLATE_FILENAME
    if not template.is_file():
        raise CamError(f"{GATE}: machine profile template '{template}' is missing")
    try:
        text = template.read_text(encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot read '{template}': {exc}") from exc
    values = {
        "MILL_DIAMETER": format_number(constraints.isolation_effective_diameter_mm),
        "DRILL_DIAMETER": ",".join(
            format_number(value) for value in constraints.drill_diameters_mm
        ),
        "Z_WORK": format_number(constraints.z_work_mm),
        "OUTLINE_DIAMETER": format_number(constraints.outline_effective_diameter_mm),
        "Z_SAFE": format_number(limits.safe_z),
        "Z_CHANGE": format_number(limits.z_change),
        "Z_CUT": format_number(limits.max_z_cut),
        "Z_DRILL": format_number(limits.max_z_cut),
        "CUT_INFEED": format_number(limits.max_cut_infeed_mm),
        "MILL_FEED": format_number(settings.mill_feed_mm_min),
        "CUT_FEED": format_number(settings.cut_feed_mm_min),
        "DRILL_FEED": format_number(settings.drill_feed_mm_min),
        "SPINDLE_RPM": str(settings.spindle_rpm),
        "MIRROR_AXIS": format_number(mirror_axis_mm),
    }
    try:
        return render_millproject(text, values)
    except MillprojectError as exc:
        raise CamError(f"{GATE}: {exc}") from exc


def _render_millproject(
    repo_root: Path,
    machine: str,
    board_root: Path,
    constraints: LoadedConstraints | MachineConstraints,
    limits: Limits,
    settings: CamSettings,
    mirror_axis_mm: float,
    path: Path | None = None,
) -> Path:
    rendered = render_millproject_text(
        repo_root, machine, constraints, limits, settings, mirror_axis_mm
    )
    target = board_root / MILLPROJECT_PATH if path is None else path
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.write_text(rendered, encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot write '{target}': {exc}") from exc
    return target


def _pcb2gcode_command(
    board_root: Path, millproject: Path, source: G6Source, staging: Path, dialect: Dialect
) -> list[str]:
    command = [
        require_tool("pcb2gcode", CamError, _PCB2GCODE_HINT),
        "--config",
        str(millproject),
        *dialect.generator_flags,
        "--front",
        str(board_root / source.copper_front),
        "--outline",
        str(board_root / source.outline),
        "--drill",
        str(board_root / source.drill),
        "--output-dir",
        str(staging),
        "--front-output",
        "isolation_top.nc",
        "--drill-output",
        "drill.nc",
        "--outline-output",
        "outline.nc",
    ]
    if source.copper_back is not None:
        command.extend(
            [
                "--back",
                str(board_root / source.copper_back),
                "--back-output",
                "isolation_back.nc",
            ]
        )
    return command


def _pcb2gcode_version() -> str:
    try:
        result = subprocess.run(  # noqa: S603  # G7: explicit argv, trusted pcb2gcode binary
            [require_tool("pcb2gcode", CamError, _PCB2GCODE_HINT), "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    version = result.stdout.strip().splitlines()
    return version[0] if version else "unknown"


def run_pcb2gcode(
    board_root: Path,
    millproject: Path,
    source: G6Source,
    dialect: Dialect,
    output_dir: Path,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    command = _pcb2gcode_command(board_root, millproject, source, output_dir, dialect)
    try:
        result = subprocess.run(  # noqa: S603  # G7: explicit argv, trusted pcb2gcode binary
            command,
            cwd=board_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise CamError(f"{GATE}: pcb2gcode exceeded the {TIMEOUT_SECONDS} s limit") from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "unknown error"
        raise CamError(f"{GATE}: pcb2gcode failed: {detail}")
    expected = ["isolation_top.nc", "drill.nc", "outline.nc"]
    if source.copper_back is not None:
        expected.insert(1, "isolation_back.nc")
    for name in expected:
        if not (output_dir / name).is_file():
            raise CamError(f"{GATE}: pcb2gcode did not produce {name}")


def _run_pcb2gcode(board_root: Path, millproject: Path, source: G6Source, dialect: Dialect) -> None:
    directory = board_root / GCODE_DIR
    directory.mkdir(parents=True, exist_ok=True)
    staging = directory / ".pcb2gcode"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir()
    try:
        run_pcb2gcode(board_root, millproject, source, dialect, staging)
        expected = [
            ("isolation_top.nc", ISOLATION_PATH),
            ("drill.nc", DRILL_PATH),
            ("outline.nc", OUTLINE_PATH),
        ]
        if source.copper_back is not None:
            expected.insert(1, ("isolation_back.nc", ISOLATION_BACK_PATH))
        for name, target in expected:
            (staging / name).replace(board_root / target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


DRILL_GLOB = "drill_*.nc"
_TOOL_CHANGE_MSG = re.compile(
    r"^\(MSG, Change tool bit to mill diameter [0-9.]+mm\)$", re.MULTILINE
)


def rewrite_isolation_tool_banner(
    text: str, tip_mm: float, angle_deg: float, effective_diameter_mm: float
) -> str:
    tip = format_number(tip_mm)
    angle = format_number(angle_deg)
    width = format_number(effective_diameter_mm)
    banner = (
        f"(MSG, Change tool bit to V-bit {tip} мм, {angle}°)\n( isolation cut width {width} mm )"
    )
    replaced, count = _TOOL_CHANGE_MSG.subn(banner, text, count=1)
    if count != 1:
        raise CamError(f"{GATE}: isolation tool-change message not found")
    return replaced


def _rewrite_isolation_tool(board_root: Path, path: Path, constraints: LoadedConstraints) -> None:
    target = board_root / path
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot read '{path}': {exc}") from exc
    try:
        replaced = rewrite_isolation_tool_banner(
            text,
            constraints.isolation_tip_mm,
            constraints.isolation_angle_deg,
            constraints.isolation_effective_diameter_mm,
        )
    except CamError as exc:
        raise CamError(f"{exc} in '{path}'") from exc
    try:
        target.write_text(replaced, encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot write '{path}': {exc}") from exc


def _apply_soft_plunge(board_root: Path, path: Path) -> None:
    target = board_root / path
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot read '{path}': {exc}") from exc
    try:
        target.write_text(soft_plunge(text), encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot write '{path}': {exc}") from exc


def _apply_multipass(board_root: Path, path: Path) -> None:
    target = board_root / path
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot read '{path}': {exc}") from exc
    try:
        generated, _ = multipass(text, list(DEFAULT_LEVELS))
    except ValueError as exc:
        raise CamError(f"{GATE}: multi-pass failed for '{path}': {exc}") from exc
    try:
        target.write_text(generated, encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot write '{path}': {exc}") from exc


def _split_drill(
    board_root: Path,
    limits: Limits,
    settings: CamSettings,
    *,
    registration_drill_diameters_mm: tuple[float, ...],
    registration_depth_mm: float | None,
) -> tuple[DrillProgram, ...]:
    path = board_root / DRILL_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot read '{DRILL_PATH}': {exc}") from exc
    try:
        programs = render_drill_files(
            text,
            z_safe_mm=limits.safe_z,
            z_change_mm=limits.z_change,
            feed_mm_min=settings.drill_feed_mm_min,
            max_peck_mm=limits.max_peck_mm,
            registration_drill_diameters_mm=registration_drill_diameters_mm,
            registration_depth_mm=registration_depth_mm,
        )
    except DrillRenderError as exc:
        raise CamError(f"{GATE}: {exc}") from exc
    directory = board_root / GCODE_DIR
    for stale in directory.glob(DRILL_GLOB):
        stale.unlink()
    for program in programs:
        target = directory / f"drill_{program.token}.nc"
        try:
            target.write_text(program.text, encoding="utf-8")
        except OSError as exc:
            raise CamError(
                f"{GATE}: cannot write '{target.relative_to(board_root)}': {exc}"
            ) from exc
    try:
        path.unlink()
    except OSError as exc:
        raise CamError(f"{GATE}: cannot remove scratch '{DRILL_PATH}': {exc}") from exc
    return programs


def _numbered(index: int, name: str) -> Path:
    return GCODE_DIR / f"{index:02d}_{name}"


def _finalize_outputs(
    board_root: Path, programs: tuple[DrillProgram, ...], *, with_back: bool
) -> tuple[Path, Path | None, tuple[Path, ...], Path]:
    directory = board_root / GCODE_DIR
    order = 1
    isolation = _numbered(order, "isolation_top.nc")
    order += 1
    drill_paths: list[Path] = []
    for program in programs:
        drill_paths.append(_numbered(order, f"drill_{program.token}.nc"))
        order += 1
    isolation_back = None
    if with_back:
        isolation_back = _numbered(order, "isolation_back.nc")
        order += 1
    outline = _numbered(order, "outline.nc")
    for stale in directory.glob("[0-9][0-9]_*.nc"):
        stale.unlink()
    try:
        (board_root / ISOLATION_PATH).replace(board_root / isolation)
        for program, target in zip(programs, drill_paths, strict=True):
            (directory / f"drill_{program.token}.nc").replace(board_root / target)
        if isolation_back is not None:
            (board_root / ISOLATION_BACK_PATH).replace(board_root / isolation_back)
        (board_root / OUTLINE_PATH).replace(board_root / outline)
    except OSError as exc:
        raise CamError(f"{GATE}: cannot rename G-code outputs: {exc}") from exc
    return isolation, isolation_back, tuple(drill_paths), outline


def _lint(
    board_root: Path,
    limits: Limits,
    constraints: LoadedConstraints,
    dialect: Dialect,
    *,
    isolation: Path,
    isolation_back: Path | None,
    outline: Path,
) -> tuple[GcodeLint, GcodeLint | None, GcodeLint]:
    gcode_limits = GcodeLimits(
        max_z_cut_mm=limits.max_z_cut,
        z_safe_mm=limits.safe_z,
        z_change_mm=limits.z_change,
        max_feed_xy_mm_min=limits.max_feed_xy,
        max_feed_z_mm_min=limits.max_feed_z,
        max_spindle_rpm=limits.max_spindle_rpm,
    )
    isolation_expectation = GcodeExpectation(
        kind="isolation",
        depth_mm=constraints.z_work_mm,
        diameter_mm=constraints.min_clearance_mm,
    )
    expectations = [(isolation, isolation_expectation)]
    if isolation_back is not None:
        expectations.append((isolation_back, isolation_expectation))
    expectations.append(
        (
            outline,
            GcodeExpectation(
                kind="outline",
                depth_mm=limits.max_z_cut,
                diameter_mm=constraints.outline_effective_diameter_mm,
                max_stepdown_mm=limits.max_cut_infeed_mm,
            ),
        )
    )
    results: list[GcodeLint] = []
    for path, expected in expectations:
        try:
            text = (board_root / path).read_text(encoding="utf-8")
        except OSError as exc:
            raise CamError(f"{GATE}: cannot read '{path}': {exc}") from exc
        try:
            results.append(lint_gcode(text, gcode_limits, expected, dialect))
        except GcodeError as exc:
            raise CamError(str(exc)) from exc
    if isolation_back is not None:
        return results[0], results[1], results[2]
    return results[0], None, results[1]


def _lint_drill(
    board_root: Path,
    limits: Limits,
    constraints: LoadedConstraints,
    dialect: Dialect,
    path: Path,
    *,
    depth_mm: float,
) -> GcodeLint:
    gcode_limits = GcodeLimits(
        max_z_cut_mm=min(limits.max_z_cut, depth_mm),
        z_safe_mm=limits.safe_z,
        z_change_mm=limits.z_change,
        max_feed_xy_mm_min=limits.max_feed_xy,
        max_feed_z_mm_min=limits.max_feed_z,
        max_spindle_rpm=limits.max_spindle_rpm,
    )
    expected = GcodeExpectation(
        kind="drill",
        depth_mm=depth_mm,
        drill_diameters_mm=constraints.drill_diameters_mm,
        max_stepdown_mm=limits.max_peck_mm,
    )
    full = board_root / path
    try:
        text = full.read_text(encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot read '{path}': {exc}") from exc
    try:
        return lint_gcode(text, gcode_limits, expected, dialect)
    except GcodeError as exc:
        raise CamError(str(exc)) from exc


def _board_xy(
    isolation: GcodeLint,
    drills: tuple[DrillArtifact, ...],
    outline: GcodeLint,
    isolation_back: GcodeLint | None = None,
) -> tuple[float, float]:
    lints = [isolation, *(artifact.lint for artifact in drills), outline]
    if isolation_back is not None:
        lints.append(isolation_back)
    min_x = min(item.min_x_mm for item in lints)
    max_x = max(item.max_x_mm for item in lints)
    min_y = min(item.min_y_mm for item in lints)
    max_y = max(item.max_y_mm for item in lints)
    return (max_x - min_x, max_y - min_y)


def _check_corner_radius(constraints: LoadedConstraints) -> None:
    radius = constraints.outline_effective_diameter_mm / 2.0
    if abs(radius - constraints.outline_corner_radius_mm) > 1e-6:
        raise CamError(
            f"{GATE}: outline corner radius {constraints.outline_corner_radius_mm:g} does not "
            f"match half the outline diameter ({radius:g})"
        )


def _check_stock(board_xy: tuple[float, float], constraints: LoadedConstraints) -> None:
    if not board_fits_stock(board_xy, constraints.stock_xy_mm):
        raise CamError(
            f"{GATE}: toolpath {board_xy[0]:g}x{board_xy[1]:g} mm does not fit stock "
            f"{constraints.stock_xy_mm[0]:g}x{constraints.stock_xy_mm[1]:g} mm"
        )


def _write_report(
    board_root: Path,
    board_id: str,
    board_sha: str,
    constraints: LoadedConstraints,
    board_size_mm: tuple[float, float],
    millproject: Path,
    dialect: Dialect,
    isolation_path: Path,
    isolation: GcodeLint,
    isolation_back_path: Path | None,
    isolation_back: GcodeLint | None,
    drills: tuple[DrillArtifact, ...],
    outline_path: Path,
    outline: GcodeLint,
    mirror_axis_mm: float,
) -> Path:
    flags = " ".join(dialect.generator_flags)
    lines = [
        "# CAM report",
        "",
        "- gate: G7",
        f"- board: {board_id}",
        f"- board_sha256: {board_sha}",
        f"- constraints_sha256: {constraints.constraints_sha256}",
        f"- board_size_mm: {board_size_mm[0]:g} x {board_size_mm[1]:g}",
        f"- material: {constraints.material.substrate} "
        f"{constraints.material.thickness_mm:g} mm, "
        f"{constraints.material.copper_um_per_side} um/side, "
        f"{constraints.material.sides} sides, back={constraints.material.back_copper}, "
        f"finish={constraints.material.surface_finish}",
        f"- millproject_sha256: {require_sha256_file(millproject, CamError, GATE)}",
        f"- gcode_dialect: {dialect.dialect}",
        f"- gcode_dialect_sha256: {dialect.sha256}",
        f"- pcb2gcode_version: {_pcb2gcode_version()}",
        f"- pcb2gcode_flags: {flags}",
        f"- mirror_axis_mm: {mirror_axis_mm:g}",
        "- parser_errors: 0",
        "",
        "| file | sha256 | min_z_mm | max_feed_mm_min | moves |",
        "|---|---|---|---|---|",
    ]
    rows = [(isolation_path.as_posix(), isolation)]
    if isolation_back is not None and isolation_back_path is not None:
        rows.append((isolation_back_path.as_posix(), isolation_back))
    rows.extend((artifact.path.as_posix(), artifact.lint) for artifact in drills)
    rows.append((outline_path.as_posix(), outline))
    for name, lint in rows:
        digest = require_sha256_file(board_root / name, CamError, GATE)
        lines.append(
            f"| {name} | {digest} | {lint.min_z_mm:g} | {lint.max_feed_mm_min:g} | {lint.moves} |"
        )
    lines.append("")
    path = board_root / REPORT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text("\n".join(lines), encoding="utf-8")
    except OSError as exc:
        raise CamError(f"{GATE}: cannot write gcode/cam_report.md: {exc}") from exc
    return path


def check_g7(repo_root: Path, board_root: Path, board_id: str, machine: str) -> G7Result:
    try:
        constraints = load_constraints(board_root, board_id)
    except ConstraintsError as exc:
        raise CamError(f"{GATE}: {exc}") from exc
    board_sha = require_sha256_file(_board_path(board_root), CamError, GATE)
    approval = _require_g5(board_root, board_sha, constraints.constraints_sha256)
    try:
        _, limits_path = profile_paths(repo_root, machine)
        limits = load_limits(limits_path)
    except MachineError as exc:
        raise CamError(f"{GATE}: {exc}") from exc
    try:
        dialect = load_dialect(repo_root, limits.gcode_dialect)
    except GcodeError as exc:
        raise CamError(str(exc)) from exc
    source = load_g6_source(board_root, board_sha, constraints.constraints_sha256)
    overrides = load_cam_overrides(board_root / OVERRIDES_PATH)
    settings = load_cam_settings(overrides, limits)
    registration_diameters = _registration_diameters(overrides)
    registration_depth = (
        -(constraints.material.thickness_mm + limits.spoilboard_penetration_mm)
        if registration_diameters
        else None
    )
    mirror_axis = 0.0
    if source.copper_back is not None:
        probe = _render_millproject(
            repo_root, machine, board_root, constraints, limits, settings, mirror_axis
        )
        _run_pcb2gcode(board_root, probe, source, dialect)
        _, _, probe_outline = _lint(
            board_root,
            limits,
            constraints,
            dialect,
            isolation=ISOLATION_PATH,
            isolation_back=ISOLATION_BACK_PATH,
            outline=OUTLINE_PATH,
        )
        mirror_axis = (probe_outline.min_x_mm + probe_outline.max_x_mm) / 2.0
    millproject = _render_millproject(
        repo_root, machine, board_root, constraints, limits, settings, mirror_axis
    )
    _run_pcb2gcode(board_root, millproject, source, dialect)
    programs = _split_drill(
        board_root,
        limits,
        settings,
        registration_drill_diameters_mm=registration_diameters,
        registration_depth_mm=registration_depth,
    )
    isolation_path, isolation_back_path, drill_paths, outline_path = _finalize_outputs(
        board_root, programs, with_back=source.copper_back is not None
    )
    _rewrite_isolation_tool(board_root, isolation_path, constraints)
    if isolation_back_path is not None:
        _rewrite_isolation_tool(board_root, isolation_back_path, constraints)
    _apply_multipass(board_root, isolation_path)
    _apply_soft_plunge(board_root, isolation_path)
    if isolation_back_path is not None:
        _apply_multipass(board_root, isolation_back_path)
        _apply_soft_plunge(board_root, isolation_back_path)
    _check_corner_radius(constraints)
    isolation, isolation_back, outline = _lint(
        board_root,
        limits,
        constraints,
        dialect,
        isolation=isolation_path,
        isolation_back=isolation_back_path,
        outline=outline_path,
    )
    drills = tuple(
        DrillArtifact(
            path=drill_paths[index],
            diameter_mm=program.diameter_mm,
            hole_count=program.hole_count,
            depth_mm=program.depth_mm,
            lint=_lint_drill(
                board_root,
                limits,
                constraints,
                dialect,
                drill_paths[index],
                depth_mm=program.depth_mm,
            ),
        )
        for index, program in enumerate(programs)
    )
    board_xy = _board_xy(isolation, drills, outline, isolation_back)
    _check_stock(board_xy, constraints)
    report = _write_report(
        board_root,
        board_id,
        board_sha,
        constraints,
        source.board_size_mm,
        millproject,
        dialect,
        isolation_path,
        isolation,
        isolation_back_path,
        isolation_back,
        drills,
        outline_path,
        outline,
        mirror_axis,
    )
    return G7Result(
        board_sha256=board_sha,
        constraints_sha256=constraints.constraints_sha256,
        millproject_path=millproject,
        millproject_sha256=require_sha256_file(millproject, CamError, GATE),
        isolation_path=board_root / isolation_path,
        isolation_back_path=(
            board_root / isolation_back_path if isolation_back_path is not None else None
        ),
        drills=drills,
        outline_path=board_root / outline_path,
        isolation=isolation,
        isolation_back=isolation_back,
        outline=outline,
        dialect_id=dialect.dialect,
        dialect_sha256=dialect.sha256,
        generator_flags=dialect.generator_flags,
        settings=settings,
        board_xy_mm=board_xy,
        board_size_mm=source.board_size_mm,
        report_path=report,
        approval=approval,
        mirror_axis_mm=mirror_axis,
    )


__all__ = [
    "DRILL_PATH",
    "GATE",
    "GCODE_DIR",
    "ISOLATION_BACK_PATH",
    "ISOLATION_PATH",
    "MILLPROJECT_PATH",
    "OUTLINE_PATH",
    "REPORT_PATH",
    "CamError",
    "CamSettings",
    "DrillArtifact",
    "G7Result",
    "check_g7",
    "load_cam_settings",
]
