from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from harness.gates.material import Material, MaterialError, material_from_mapping

CONSTRAINTS_PATH = Path("design") / "machine_constraints.json"


class ConstraintsError(Exception):
    """The generated machine constraints file is missing, stale or malformed."""


@dataclass(frozen=True)
class LoadedConstraints:
    board_id: str
    machine: str
    constraints_sha256: str
    stock_xy_mm: tuple[float, float]
    z_work_mm: float
    isolation_effective_diameter_mm: float
    isolation_angle_deg: float
    isolation_tip_mm: float
    outline_effective_diameter_mm: float
    min_clearance_mm: float
    min_width_mm: float
    outline_corner_radius_mm: float
    min_annular_ring_mm: float
    drill_diameters_mm: tuple[float, ...]
    material: Material


def canonical_sha(payload: object) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _number(record: dict[str, object], key: str) -> float:
    value = record.get(key)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ConstraintsError(f"design/machine_constraints.json has a non-numeric '{key}'")
    return float(value)


def _numbers(record: dict[str, object], key: str) -> tuple[float, ...]:
    value = record.get(key)
    if not isinstance(value, list):
        raise ConstraintsError(f"design/machine_constraints.json has an invalid '{key}'")
    items = cast(list[object], value)
    values: list[float] = []
    for item in items:
        if not isinstance(item, int | float) or isinstance(item, bool):
            raise ConstraintsError(f"design/machine_constraints.json has a non-numeric '{key}'")
        values.append(float(item))
    return tuple(values)


def _pair(record: dict[str, object], key: str) -> tuple[float, float]:
    values = _numbers(record, key)
    if len(values) != 2:
        raise ConstraintsError(f"design/machine_constraints.json '{key}' must have two values")
    return (values[0], values[1])


def _tool(derived: dict[str, object], key: str) -> dict[str, object]:
    tool = derived.get(key)
    if not isinstance(tool, dict):
        raise ConstraintsError(f"design/machine_constraints.json has no '{key}'")
    return cast(dict[str, object], tool)


def _material(record: dict[str, object]) -> Material:
    try:
        return material_from_mapping(
            record.get("material"), "design/machine_constraints.json derived.material"
        )
    except MaterialError as exc:
        raise ConstraintsError(str(exc)) from exc


def _load_document(path: Path) -> dict[str, object]:
    if not path.is_file():
        raise ConstraintsError("design/machine_constraints.json is missing; run pcb machine derive")
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise ConstraintsError(f"design/machine_constraints.json is not valid JSON: {exc}") from exc
    except OSError as exc:
        raise ConstraintsError(f"design/machine_constraints.json cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConstraintsError("design/machine_constraints.json must be an object")
    return cast(dict[str, object], raw)


def _digest(document: dict[str, object]) -> str:
    machine = document.get("machine")
    derived = document.get("derived")
    stored = document.get("constraints_sha256")
    if not isinstance(machine, str) or not isinstance(derived, dict):
        raise ConstraintsError("design/machine_constraints.json is malformed")
    derived_record = cast(dict[str, object], derived)
    digest = canonical_sha({"schema_version": 1, "machine": machine, "derived": derived_record})
    if stored != digest:
        raise ConstraintsError(
            "design/machine_constraints.json was edited after derivation; run pcb machine derive"
        )
    return digest


def load_constraints(board_root: Path, board_id: str) -> LoadedConstraints:
    document = _load_document(board_root / CONSTRAINTS_PATH)
    declared = document.get("board")
    if declared != board_id:
        raise ConstraintsError(
            "design/machine_constraints.json belongs to another board; run pcb machine derive"
        )
    machine = document.get("machine")
    derived = document.get("derived")
    if not isinstance(machine, str) or not isinstance(derived, dict):
        raise ConstraintsError("design/machine_constraints.json is malformed")
    record = cast(dict[str, object], derived)
    isolation = _tool(record, "isolation_tool")
    outline = _tool(record, "outline_tool")
    return LoadedConstraints(
        board_id=board_id,
        machine=machine,
        constraints_sha256=_digest(document),
        stock_xy_mm=_pair(record, "stock_xy_mm"),
        z_work_mm=_number(record, "z_work_mm"),
        isolation_effective_diameter_mm=_number(isolation, "effective_diameter_mm"),
        isolation_angle_deg=_number(isolation, "angle_deg"),
        isolation_tip_mm=_number(isolation, "tip_mm"),
        outline_effective_diameter_mm=_number(outline, "effective_diameter_mm"),
        min_clearance_mm=_number(record, "min_clearance_mm"),
        min_width_mm=_number(record, "min_width_mm"),
        outline_corner_radius_mm=_number(record, "outline_corner_radius_mm"),
        min_annular_ring_mm=_number(record, "min_annular_ring_mm"),
        drill_diameters_mm=_numbers(record, "drill_diameters_mm"),
        material=_material(record),
    )


__all__ = [
    "CONSTRAINTS_PATH",
    "ConstraintsError",
    "LoadedConstraints",
    "canonical_sha",
    "load_constraints",
]
