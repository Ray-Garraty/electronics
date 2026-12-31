from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import yaml

from harness.common.hashing import canonical_sha, sha256_file
from harness.common.identifiers import ID_PATTERN
from harness.gates.material import Material, MaterialError, load_material
from harness.resolve.context import BOARD_FILENAME
from harness.schemas.manifest import (
    INVENTORY_SCHEMA,
    LIMITS_SCHEMA,
    PARSED_SCHEMA,
    ManifestError,
    validate_document,
)

GATE = "G0"
MACHINE_DIR = Path("lib") / "machine"
INVENTORY_FILENAME = "inventory.yaml"
LIMITS_FILENAME = "limits.yaml"
PARSED_FILENAME = Path("spec") / "parsed.json"

_CACHE_TOLERANCE = 1e-6


class MachineError(Exception):
    """A machine profile or Stage 0 input cannot satisfy G0."""


@dataclass(frozen=True)
class MillTool:
    id: str
    kind: str
    use: str
    is_default: bool
    angle_deg: float | None
    tip_mm: float | None
    diameter_mm: float | None
    cached_effective_diameter_mm: float | None


@dataclass(frozen=True)
class Drill:
    diameter_mm: float


@dataclass(frozen=True)
class Inventory:
    mills: tuple[MillTool, ...]
    drills: tuple[Drill, ...]


@dataclass(frozen=True)
class Limits:
    machine: str
    max_feed_xy: float
    max_feed_z: float
    safe_z: float
    z_change: float
    max_z_work: float
    max_z_cut: float
    max_cut_infeed_mm: float
    max_peck_mm: float
    spoilboard_penetration_mm: float
    max_spindle_rpm: int
    gcode_dialect: str
    require_height_map: bool
    default_z_work: float
    stock_xy_mm: tuple[float, float]
    min_annular_ring_mm: float
    min_copper_width_mm: float
    limit_pulloff_mm: float | None = None
    limit_pulloff_feed: float | None = None
    travel_x_mm: float | None = None
    travel_y_mm: float | None = None
    travel_z_mm: float | None = None


@dataclass(frozen=True)
class MachineConstraints:
    board_id: str
    machine: str
    z_work_mm: float
    isolation_tool: MillTool
    isolation_effective_diameter_mm: float
    outline_tool: MillTool
    outline_effective_diameter_mm: float
    min_clearance_mm: float
    min_width_mm: float
    outline_corner_radius_mm: float
    min_annular_ring_mm: float
    stock_xy_mm: tuple[float, float]
    drill_diameters_mm: tuple[float, ...]
    inputs: Mapping[str, str]
    material: Material | None = None
    constraints_sha256: str = ""
    min_clearance_override_mm: float | None = None
    min_track_width_override_mm: float | None = None

    @property
    def effective_min_clearance_mm(self) -> float:
        return _effective_minimum(self.min_clearance_mm, self.min_clearance_override_mm)

    @property
    def effective_min_width_mm(self) -> float:
        return _effective_minimum(self.min_width_mm, self.min_track_width_override_mm)

    def derived(self) -> dict[str, object]:
        isolation = {
            "id": self.isolation_tool.id,
            "type": self.isolation_tool.kind,
            "angle_deg": self.isolation_tool.angle_deg,
            "tip_mm": self.isolation_tool.tip_mm,
            "effective_diameter_mm": self.isolation_effective_diameter_mm,
        }
        outline = {
            "id": self.outline_tool.id,
            "type": self.outline_tool.kind,
            "diameter_mm": self.outline_tool.diameter_mm,
            "effective_diameter_mm": self.outline_effective_diameter_mm,
        }
        return {
            "z_work_mm": self.z_work_mm,
            "isolation_tool": isolation,
            "outline_tool": outline,
            "min_clearance_mm": self.min_clearance_mm,
            "min_width_mm": self.min_width_mm,
            "min_clearance_override_mm": self.min_clearance_override_mm,
            "min_track_width_override_mm": self.min_track_width_override_mm,
            "effective_min_clearance_mm": self.effective_min_clearance_mm,
            "effective_min_width_mm": self.effective_min_width_mm,
            "outline_corner_radius_mm": self.outline_corner_radius_mm,
            "min_annular_ring_mm": self.min_annular_ring_mm,
            "stock_xy_mm": list(self.stock_xy_mm),
            "drill_diameters_mm": list(self.drill_diameters_mm),
            "material": None if self.material is None else self.material.document(),
        }

    def document(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "board": self.board_id,
            "machine": self.machine,
            "derived": self.derived(),
            "inputs": dict(self.inputs),
            "constraints_sha256": self.constraints_sha256,
        }


def vbit_effective_diameter_mm(tip_mm: float, angle_deg: float, z_work_mm: float) -> float:
    if z_work_mm >= 0:
        raise MachineError("z_work must be negative")
    return tip_mm + 2.0 * abs(z_work_mm) * math.tan(math.radians(angle_deg / 2.0))


def endmill_effective_diameter_mm(diameter_mm: float) -> float:
    return diameter_mm


def annular_ring_mm(pad_diameter_mm: float, drill_diameter_mm: float) -> float:
    return (pad_diameter_mm - drill_diameter_mm) / 2.0


def board_fits_stock(
    envelope_mm: tuple[float, float],
    stock_mm: tuple[float, float],
) -> bool:
    width, height = envelope_mm
    stock_width, stock_height = stock_mm
    direct = width <= stock_width and height <= stock_height
    rotated = height <= stock_width and width <= stock_height
    return direct or rotated


def _quantize(value: float) -> float:
    return round(value, 6)


def _load_file(path: Path, label: str) -> object:
    if not path.is_file():
        raise MachineError(f"{label} '{path}' is missing; restore it or ask the operator")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise MachineError(f"{label} '{path}' cannot be read: {exc}") from exc
    try:
        if path.suffix == ".json":
            return cast(object, json.loads(text))
        return cast(object, yaml.safe_load(text))
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise MachineError(f"{label} '{path}' is not valid: {exc}") from exc


def _validated_document(path: Path, label: str, schema: str) -> dict[str, object]:
    raw = _load_file(path, label)
    try:
        validate_document(raw, schema, str(path))
    except ManifestError as exc:
        raise MachineError(f"{GATE}: {exc}") from exc
    if not isinstance(raw, dict):
        raise MachineError(f"{label} '{path}' must be a mapping")
    return cast(dict[str, object], raw)


def _as_float(value: object, label: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise MachineError(f"{GATE}: {label} must be a number")
    return float(value)


def _as_int(value: object, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise MachineError(f"{GATE}: {label} must be an integer")
    return value


def _as_bool(value: object, label: str) -> bool:
    if not isinstance(value, bool):
        raise MachineError(f"{GATE}: {label} must be a boolean")
    return value


def _as_string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise MachineError(f"{GATE}: {label} must be a non-empty string")
    return value


def _optional_float(record: Mapping[str, object], key: str, label: str) -> float | None:
    if key not in record:
        return None
    return _as_float(record[key], f"{label}.{key}")


def _xy(record: Mapping[str, object], key: str, label: str) -> tuple[float, float]:
    raw = record.get(key)
    if not isinstance(raw, list) or len(cast(list[object], raw)) != 2:
        raise MachineError(f"{GATE}: {label}.{key} must contain exactly two numbers")
    items = cast(list[object], raw)
    return (
        _as_float(items[0], f"{label}.{key}[0]"),
        _as_float(items[1], f"{label}.{key}[1]"),
    )


def _mill(record: Mapping[str, object], index: int) -> MillTool:
    label = f"mill[{index}]"
    return MillTool(
        id=_as_string(record.get("id"), f"{label}.id"),
        kind=_as_string(record.get("type"), f"{label}.type"),
        use=_as_string(record.get("use"), f"{label}.use"),
        is_default=_as_bool(record.get("default", False), f"{label}.default"),
        angle_deg=_optional_float(record, "angle_deg", label),
        tip_mm=_optional_float(record, "tip_mm", label),
        diameter_mm=_optional_float(record, "diameter_mm", label),
        cached_effective_diameter_mm=_optional_float(record, "effective_diameter_mm", label),
    )


def load_inventory(path: Path) -> Inventory:
    document = _validated_document(path, "inventory", INVENTORY_SCHEMA)
    raw_mills = document.get("mills")
    raw_drills = document.get("drills")
    if not isinstance(raw_mills, list) or not isinstance(raw_drills, list):
        raise MachineError(f"{GATE}: inventory '{path}' has an invalid tool list")
    mill_items = cast(list[object], raw_mills)
    drill_items = cast(list[object], raw_drills)
    mills = tuple(
        _mill(cast(dict[str, object], item), index) for index, item in enumerate(mill_items)
    )
    seen: set[str] = set()
    for tool in mills:
        if tool.id in seen:
            raise MachineError(f"{GATE}: inventory '{path}' repeats mill id '{tool.id}'")
        seen.add(tool.id)
    drills: list[Drill] = []
    for index, item in enumerate(drill_items):
        record = cast(dict[str, object], item)
        drills.append(Drill(diameter_mm=_as_float(record.get("diameter_mm"), f"drill[{index}]")))
    return Inventory(mills=mills, drills=tuple(drills))


def load_limits(path: Path) -> Limits:
    document = _validated_document(path, "limits", LIMITS_SCHEMA)
    return Limits(
        machine=_as_string(document.get("machine"), "limits.machine"),
        max_feed_xy=_as_float(document.get("max_feed_xy"), "limits.max_feed_xy"),
        max_feed_z=_as_float(document.get("max_feed_z"), "limits.max_feed_z"),
        safe_z=_as_float(document.get("safe_z"), "limits.safe_z"),
        z_change=_as_float(document.get("z_change"), "limits.z_change"),
        max_z_work=_as_float(document.get("max_z_work"), "limits.max_z_work"),
        max_z_cut=_as_float(document.get("max_z_cut"), "limits.max_z_cut"),
        max_cut_infeed_mm=_as_float(document.get("max_cut_infeed_mm"), "limits.max_cut_infeed_mm"),
        max_peck_mm=_as_float(document.get("max_peck_mm"), "limits.max_peck_mm"),
        spoilboard_penetration_mm=_as_float(
            document.get("spoilboard_penetration_mm"), "limits.spoilboard_penetration_mm"
        ),
        max_spindle_rpm=_as_int(document.get("max_spindle_rpm"), "limits.max_spindle_rpm"),
        gcode_dialect=_as_string(document.get("gcode_dialect"), "limits.gcode_dialect"),
        require_height_map=_as_bool(
            document.get("require_height_map"), "limits.require_height_map"
        ),
        default_z_work=_as_float(document.get("default_z_work"), "limits.default_z_work"),
        stock_xy_mm=_xy(document, "stock_xy_mm", "limits"),
        min_annular_ring_mm=_as_float(
            document.get("min_annular_ring_mm"), "limits.min_annular_ring_mm"
        ),
        min_copper_width_mm=_as_float(
            document.get("min_copper_width_mm"), "limits.min_copper_width_mm"
        ),
        limit_pulloff_mm=_optional_float(document, "limit_pulloff_mm", "limits"),
        limit_pulloff_feed=_optional_float(document, "limit_pulloff_feed", "limits"),
        travel_x_mm=_optional_float(document, "travel_x_mm", "limits"),
        travel_y_mm=_optional_float(document, "travel_y_mm", "limits"),
        travel_z_mm=_optional_float(document, "travel_z_mm", "limits"),
    )


def load_board_envelope(path: Path) -> tuple[float, float]:
    document = _validated_document(path, "parsed specification", PARSED_SCHEMA)
    return _xy(document, "board_envelope_mm", "parsed")


def profile_paths(repo_root: Path, machine: str) -> tuple[Path, Path]:
    if not ID_PATTERN.fullmatch(machine):
        raise MachineError(f"{GATE}: machine id '{machine}' must be lowercase snake_case")
    base = repo_root / MACHINE_DIR / machine
    return base / INVENTORY_FILENAME, base / LIMITS_FILENAME


def _select_tool(inventory: Inventory, use: str, expected_kind: str) -> MillTool:
    matches = [tool for tool in inventory.mills if tool.use == use]
    if not matches:
        raise MachineError(f"{GATE}: inventory has no mill with use '{use}'")
    defaults = [tool for tool in matches if tool.is_default]
    if len(defaults) > 1:
        names = ", ".join(tool.id for tool in defaults)
        raise MachineError(
            f"{GATE}: inventory marks multiple '{use}' mills as default ({names}); keep one"
        )
    if defaults:
        tool = defaults[0]
    elif len(matches) == 1:
        tool = matches[0]
    else:
        names = ", ".join(tool.id for tool in matches)
        raise MachineError(
            f"{GATE}: inventory has {len(matches)} '{use}' mills ({names}) but none is "
            "default; mark one 'default: true'"
        )
    if tool.kind != expected_kind:
        raise MachineError(
            f"{GATE}: '{use}' tool '{tool.id}' must be a {expected_kind}, got {tool.kind}"
        )
    return tool


def select_inventory_mill(inventory: Inventory, tool_id: str) -> MillTool:
    for tool in inventory.mills:
        if tool.id == tool_id:
            return tool
    raise MachineError(f"{GATE}: inventory has no mill with id '{tool_id}'")


def select_isolation_mill(inventory: Inventory, tool_id: str) -> MillTool:
    tool = select_inventory_mill(inventory, tool_id)
    if tool.use != "isolation":
        raise MachineError(f"{GATE}: mill '{tool.id}' has use '{tool.use}', not 'isolation'")
    if tool.kind != "V-bit":
        raise MachineError(f"{GATE}: isolation mill '{tool.id}' must be a V-bit, got {tool.kind}")
    if tool.angle_deg is None or tool.tip_mm is None:
        raise MachineError(f"{GATE}: isolation mill '{tool.id}' has no angle or tip")
    return tool


def isolation_mill_diameter_mm(tool: MillTool, z_work_mm: float) -> float:
    if tool.use != "isolation" or tool.kind != "V-bit":
        raise MachineError(f"{GATE}: mill '{tool.id}' is not an isolation V-bit")
    if tool.angle_deg is None or tool.tip_mm is None:
        raise MachineError(f"{GATE}: isolation mill '{tool.id}' has no angle or tip")
    return _quantize(vbit_effective_diameter_mm(tool.tip_mm, tool.angle_deg, z_work_mm))


def resolve_z_work(
    limits: Limits,
    cam_overrides: Mapping[str, float],
) -> float:
    unknown = sorted(set(cam_overrides) - {"z_work"})
    if unknown:
        raise MachineError(
            f"{GATE}: unsupported cam override(s) {', '.join(unknown)}; ask the operator"
        )
    if "z_work" in cam_overrides:
        value = cam_overrides["z_work"]
        source = "board cam_overrides.z_work"
    else:
        value = limits.default_z_work
        source = "limits.default_z_work"
    if not limits.max_z_work <= value < 0:
        raise MachineError(
            f"{GATE}: {source}={value} violates max_z_work <= z_work < 0 "
            f"({limits.max_z_work} <= z_work < 0)"
        )
    return value


def _check_cached(tool: MillTool, derived: float) -> None:
    cached = tool.cached_effective_diameter_mm
    if cached is None:
        return
    if abs(cached - derived) > _CACHE_TOLERANCE:
        raise MachineError(
            f"{GATE}: tool '{tool.id}' carries effective_diameter_mm={cached}, "
            f"but the derivation gives {derived}; remove the transcribed value"
        )


def _check_limits(limits: Limits) -> None:
    if not limits.max_z_cut < limits.max_z_work:
        raise MachineError(
            f"{GATE}: max_z_cut={limits.max_z_cut} must be deeper than "
            f"max_z_work={limits.max_z_work}"
        )


def _check_material(material: Material, limits: Limits, z_work: float) -> None:
    if abs(limits.max_z_cut) <= material.thickness_mm:
        raise MachineError(
            f"{GATE}: max_z_cut={limits.max_z_cut} does not cut through "
            f"material.thickness_mm={material.thickness_mm}; ask the operator for a "
            "deeper cut limit or thinner stock"
        )
    copper_mm = material.copper_um_per_side / 1000.0
    if abs(z_work) <= copper_mm:
        raise MachineError(
            f"{GATE}: z_work={z_work} does not clear copper "
            f"({material.copper_um_per_side} um); ask the operator for a deeper isolation "
            "depth"
        )


def _effective_minimum(base: float, override: float | None) -> float:
    if override is None:
        return base
    return max(base, override)


def effective_minima_mm(derived: Mapping[str, object]) -> tuple[float, float]:
    clearance = _as_float(derived.get("min_clearance_mm"), "derived.min_clearance_mm")
    width = _as_float(derived.get("min_width_mm"), "derived.min_width_mm")
    raw_clearance = derived.get("min_clearance_override_mm")
    raw_width = derived.get("min_track_width_override_mm")
    clearance_override = (
        None
        if raw_clearance is None
        else _as_float(raw_clearance, "derived.min_clearance_override_mm")
    )
    width_override = (
        None if raw_width is None else _as_float(raw_width, "derived.min_track_width_override_mm")
    )
    return (
        _effective_minimum(clearance, clearance_override),
        _effective_minimum(width, width_override),
    )


def _board_minima_overrides(board_manifest: Path) -> tuple[float | None, float | None]:
    raw = _load_file(board_manifest, "board manifest")
    if not isinstance(raw, dict):
        raise MachineError(f"{GATE}: board manifest must be a mapping")
    record = cast(Mapping[str, object], raw)
    clearance = _optional_float(record, "min_clearance_mm", "board manifest")
    width = _optional_float(record, "min_track_width_mm", "board manifest")
    if clearance is not None and clearance <= 0:
        raise MachineError(f"{GATE}: board manifest min_clearance_mm must be positive")
    if width is not None and width <= 0:
        raise MachineError(f"{GATE}: board manifest min_track_width_mm must be positive")
    return clearance, width


def _derive(
    repo_root: Path,
    machine: str,
    board_id: str,
    cam_overrides: Mapping[str, float],
    board_manifest: Path | None,
    material: Material | None = None,
    *,
    clearance_override_mm: float | None = None,
    track_width_override_mm: float | None = None,
) -> MachineConstraints:
    inventory_path, limits_path = profile_paths(repo_root, machine)
    inventory = load_inventory(inventory_path)
    limits = load_limits(limits_path)
    _check_limits(limits)
    z_work = resolve_z_work(limits, cam_overrides)
    if material is not None:
        _check_material(material, limits, z_work)
    isolation = _select_tool(inventory, "isolation", "V-bit")
    outline = _select_tool(inventory, "outline", "endmill")
    if isolation.angle_deg is None or isolation.tip_mm is None:
        raise MachineError(f"{GATE}: isolation tool '{isolation.id}' has no angle or tip")
    if outline.diameter_mm is None:
        raise MachineError(f"{GATE}: outline tool '{outline.id}' has no diameter")
    isolation_diameter = isolation_mill_diameter_mm(isolation, z_work)
    outline_diameter = _quantize(endmill_effective_diameter_mm(outline.diameter_mm))
    _check_cached(isolation, isolation_diameter)
    _check_cached(outline, outline_diameter)
    derived_clearance = isolation_diameter
    derived_width = limits.min_copper_width_mm
    if clearance_override_mm is not None and clearance_override_mm < derived_clearance:
        raise MachineError(
            f"{GATE}: board manifest min_clearance_mm={clearance_override_mm:g} is below "
            f"the derived minimum {derived_clearance:g} mm; remove it or raise it"
        )
    if track_width_override_mm is not None and track_width_override_mm < derived_width:
        raise MachineError(
            f"{GATE}: board manifest min_track_width_mm={track_width_override_mm:g} is below "
            f"the derived minimum {derived_width:g} mm; remove it or raise it"
        )
    inputs = {
        "inventory_sha256": sha256_file(inventory_path),
        "limits_sha256": sha256_file(limits_path),
    }
    if board_manifest is not None:
        inputs["board_sha256"] = sha256_file(board_manifest)
    constraints = MachineConstraints(
        board_id=board_id,
        machine=machine,
        z_work_mm=z_work,
        isolation_tool=isolation,
        isolation_effective_diameter_mm=isolation_diameter,
        outline_tool=outline,
        outline_effective_diameter_mm=outline_diameter,
        min_clearance_mm=derived_clearance,
        min_width_mm=derived_width,
        outline_corner_radius_mm=_quantize(outline_diameter / 2.0),
        min_annular_ring_mm=limits.min_annular_ring_mm,
        stock_xy_mm=limits.stock_xy_mm,
        drill_diameters_mm=tuple(drill.diameter_mm for drill in inventory.drills),
        inputs=inputs,
        material=material,
        min_clearance_override_mm=clearance_override_mm,
        min_track_width_override_mm=track_width_override_mm,
    )
    digest = canonical_sha(
        {"schema_version": 1, "machine": machine, "derived": constraints.derived()}
    )
    return replace(constraints, constraints_sha256=digest)


def derive_for_board(
    repo_root: Path,
    board_id: str,
    machine: str,
    cam_overrides: Mapping[str, float],
    board_manifest: Path,
) -> MachineConstraints:
    try:
        material = load_material(board_manifest)
    except MaterialError as exc:
        raise MachineError(str(exc)) from exc
    clearance_override, track_width_override = _board_minima_overrides(board_manifest)
    return _derive(
        repo_root,
        machine,
        board_id,
        cam_overrides,
        board_manifest,
        material,
        clearance_override_mm=clearance_override,
        track_width_override_mm=track_width_override,
    )


def derive_for_profile(repo_root: Path, machine: str) -> MachineConstraints:
    return _derive(repo_root, machine, "", {}, None)


def check_g0(
    repo_root: Path,
    board_id: str,
    machine: str,
    cam_overrides: Mapping[str, float],
    board_root: Path,
) -> MachineConstraints:
    constraints = derive_for_board(
        repo_root,
        board_id,
        machine,
        cam_overrides,
        board_root / BOARD_FILENAME,
    )
    envelope = load_board_envelope(board_root / PARSED_FILENAME)
    if not board_fits_stock(envelope, constraints.stock_xy_mm):
        raise MachineError(
            f"{GATE}: board envelope {envelope[0]}x{envelope[1]} mm does not fit stock "
            f"{constraints.stock_xy_mm[0]}x{constraints.stock_xy_mm[1]} mm; ask the operator"
        )
    return constraints
