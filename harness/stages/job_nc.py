from __future__ import annotations

import shutil
from dataclasses import dataclass, replace
from pathlib import Path

from harness.common.gcode_z import word_values
from harness.common.hashing import sha256_file
from harness.gates.cam import (
    DEFAULT_LEVELS,
    OVERRIDES_PATH,
    CamError,
    CamSettings,
    G6Source,
    load_cam_overrides,
    load_cam_settings,
    load_g6_source,
    render_millproject_text,
    rewrite_isolation_tool_banner,
    run_pcb2gcode,
)
from harness.gates.fabrication import FabricationError, export_process_layers
from harness.gates.gcode import Dialect, load_dialect
from harness.gates.machine import (
    Limits,
    MachineConstraints,
    MachineError,
    derive_for_board,
    isolation_mill_diameter_mm,
    load_inventory,
    load_limits,
    profile_paths,
    select_isolation_mill,
)
from harness.gates.pcb import BOARD_PATH
from harness.resolve.context import BOARD_FILENAME, Context, ResolveError, resolve_context
from scripts.postprocessing.gcode_multipass import multipass
from scripts.postprocessing.gcode_soft_plunge import soft_plunge

OUTPUT_DIR = Path("output") / "jobs"
LAYERS_DIR = OUTPUT_DIR / "_layers"


class JobNcError(Exception):
    """An operator-selected isolation NC job cannot be generated."""


@dataclass(frozen=True)
class IsolationJobNc:
    board_id: str
    tool_id: str
    effective_diameter_mm: float
    top_path: Path
    back_path: Path | None

    def document(self, repo_root: Path) -> dict[str, object]:
        root = repo_root.resolve()
        try:
            top = self.top_path.resolve().relative_to(root).as_posix()
            back = (
                None
                if self.back_path is None
                else self.back_path.resolve().relative_to(root).as_posix()
            )
        except ValueError as exc:
            raise JobNcError(f"generated path is outside repository: {exc}") from exc
        return {
            "board": self.board_id,
            "tool": self.tool_id,
            "effective_diameter_mm": self.effective_diameter_mm,
            "isolation_top": top,
            "isolation_back": back,
        }


@dataclass(frozen=True)
class _Prepared:
    context: Context
    source: G6Source
    constraints: MachineConstraints
    limits: Limits
    settings: CamSettings
    dialect: Dialect
    tip_mm: float
    angle_deg: float
    diameter: float


def _clean(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)


def _outline_x_center(path: Path) -> float:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise JobNcError(f"cannot read probe outline '{path}': {exc}") from exc
    xs = [value for line in lines for value in word_values(line, "X")]
    if not xs:
        raise JobNcError("probe outline has no X moves")
    return (min(xs) + max(xs)) / 2.0


def _source_layers(board_root: Path, process_id: str) -> G6Source:
    exported = export_process_layers(board_root, process_id, board_root / LAYERS_DIR)
    layers = {item.layer.function: item.path for item in exported.layers}
    front = layers.get("copper") or layers.get("copper_front")
    back = layers.get("copper_back")
    outline = layers.get("outline")
    if front is None or outline is None:
        raise JobNcError("exported process layers lack front copper or outline")
    return G6Source(
        copper_front=front,
        copper_back=back,
        outline=outline,
        drill=exported.drill_path,
        board_size_mm=(0.0, 0.0),
    )


def _load_source(board_root: Path, process_id: str) -> G6Source:
    try:
        board_sha = sha256_file(board_root / BOARD_PATH)
        return load_g6_source(board_root, board_sha)
    except (OSError, CamError):
        try:
            return _source_layers(board_root, process_id)
        except FabricationError as exc:
            raise JobNcError(str(exc)) from exc


def _write_millproject(
    repo_root: Path,
    machine: str,
    constraints: MachineConstraints,
    limits: Limits,
    settings: CamSettings,
    mirror_axis_mm: float,
    path: Path,
) -> Path:
    text = render_millproject_text(
        repo_root,
        machine,
        constraints,
        limits,
        settings,
        mirror_axis_mm,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise JobNcError(f"cannot write '{path}': {exc}") from exc
    return path


def _prepare_job(repo_root: Path, board_id: str, tool_id: str) -> _Prepared:
    try:
        context = resolve_context(repo_root, board=board_id)
    except ResolveError as exc:
        raise JobNcError(str(exc)) from exc
    board_root = context.root
    try:
        inventory_path, limits_path = profile_paths(repo_root, context.machine)
        inventory = load_inventory(inventory_path)
        tool = select_isolation_mill(inventory, tool_id)
        limits = load_limits(limits_path)
        base = derive_for_board(
            repo_root,
            board_id,
            context.machine,
            context.cam_overrides,
            board_root / BOARD_FILENAME,
        )
        diameter = isolation_mill_diameter_mm(tool, base.z_work_mm)
        tip_mm = tool.tip_mm
        angle_deg = tool.angle_deg
        if tip_mm is None or angle_deg is None:
            raise JobNcError(f"isolation mill '{tool.id}' has no angle or tip")
        constraints = replace(
            base,
            isolation_tool=tool,
            isolation_effective_diameter_mm=diameter,
            min_clearance_mm=diameter,
        )
        overrides = load_cam_overrides(board_root / OVERRIDES_PATH)
        settings = load_cam_settings(overrides, limits)
        dialect = load_dialect(repo_root, limits.gcode_dialect)
    except (MachineError, CamError, OSError) as exc:
        raise JobNcError(str(exc)) from exc
    source = _load_source(board_root, context.process)
    return _Prepared(
        context=context,
        source=source,
        constraints=constraints,
        limits=limits,
        settings=settings,
        dialect=dialect,
        tip_mm=tip_mm,
        angle_deg=angle_deg,
        diameter=diameter,
    )


def _start_millproject(
    repo_root: Path,
    prepared: _Prepared,
    job_dir: Path,
    *,
    board_root: Path,
) -> tuple[float, Path]:
    mirror_axis = 0.0
    if prepared.source.copper_back is not None:
        probe_dir = job_dir / ".probe"
        _clean(probe_dir)
        probe = _write_millproject(
            repo_root,
            prepared.context.machine,
            prepared.constraints,
            prepared.limits,
            prepared.settings,
            0.0,
            job_dir / "millproject.probe",
        )
        try:
            run_pcb2gcode(board_root, probe, prepared.source, prepared.dialect, probe_dir)
            mirror_axis = _outline_x_center(probe_dir / "outline.nc")
        finally:
            _clean(probe_dir)
    millproject = _write_millproject(
        repo_root,
        prepared.context.machine,
        prepared.constraints,
        prepared.limits,
        prepared.settings,
        mirror_axis,
        job_dir / "millproject",
    )
    return mirror_axis, millproject


def _postprocess_isolation(
    path: Path, prepared: _Prepared, tip_mm: float, angle_deg: float
) -> None:
    text = path.read_text(encoding="utf-8")
    text = rewrite_isolation_tool_banner(text, tip_mm, angle_deg, prepared.diameter)
    text, _ = multipass(text, list(DEFAULT_LEVELS))
    path.write_text(soft_plunge(text), encoding="utf-8")


def generate_isolation_job(repo_root: Path, board_id: str, tool_id: str) -> IsolationJobNc:
    prepared = _prepare_job(repo_root, board_id, tool_id)
    board_root = prepared.context.root
    job_dir = board_root / OUTPUT_DIR / tool_id
    top_path = job_dir / "isolation_top.nc"
    back_path = job_dir / "isolation_back.nc"
    try:
        job_dir.mkdir(parents=True, exist_ok=True)
        for stale in (top_path, back_path):
            if stale.exists():
                stale.unlink()
        _, millproject = _start_millproject(repo_root, prepared, job_dir, board_root=board_root)
        staging = job_dir / ".pcb2gcode"
        _clean(staging)
        try:
            run_pcb2gcode(board_root, millproject, prepared.source, prepared.dialect, staging)
            staged = [(staging / "isolation_top.nc", top_path)]
            if prepared.source.copper_back is not None:
                staged.append((staging / "isolation_back.nc", back_path))
            for source_path, _target in staged:
                _postprocess_isolation(source_path, prepared, prepared.tip_mm, prepared.angle_deg)
            for source_path, target in staged:
                source_path.replace(target)
        finally:
            _clean(staging)
    except (CamError, OSError, ValueError) as exc:
        raise JobNcError(str(exc)) from exc
    return IsolationJobNc(
        board_id=board_id,
        tool_id=tool_id,
        effective_diameter_mm=prepared.diameter,
        top_path=top_path,
        back_path=back_path if prepared.source.copper_back is not None else None,
    )
