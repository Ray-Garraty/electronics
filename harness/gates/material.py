from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.schemas.manifest import BOARD_SCHEMA, ManifestError, validate_document

GATE = "G0"
_BACK_COPPER = frozenset({"floating", "removed", "absent", "ground_plane", "signal"})
_FINISHES = frozenset({"chemical_tin", "bare_copper"})
_COPPER_UM = frozenset({18, 35})


class MaterialError(Exception):
    """The board material contract is missing or inconsistent."""


@dataclass(frozen=True)
class Material:
    substrate: str
    thickness_mm: float
    copper_um_per_side: int
    sides: int
    back_copper: str
    surface_finish: str

    def document(self) -> dict[str, object]:
        return {
            "substrate": self.substrate,
            "thickness_mm": self.thickness_mm,
            "copper_um_per_side": self.copper_um_per_side,
            "sides": self.sides,
            "back_copper": self.back_copper,
            "surface_finish": self.surface_finish,
        }


def _mapping(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise MaterialError(f"{GATE}: {label} must be a mapping")
    return cast(Mapping[str, object], value)


def _string(record: Mapping[str, object], key: str, label: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value:
        raise MaterialError(f"{GATE}: {label}.{key} must be a non-empty string")
    return value


def _number(record: Mapping[str, object], key: str, label: str) -> float:
    value = record.get(key)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise MaterialError(f"{GATE}: {label}.{key} must be a number")
    return float(value)


def _integer(record: Mapping[str, object], key: str, label: str) -> int:
    value = record.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise MaterialError(f"{GATE}: {label}.{key} must be an integer")
    return value


def material_from_mapping(value: object, label: str) -> Material:
    record = _mapping(value, label)
    material = Material(
        substrate=_string(record, "substrate", label),
        thickness_mm=_number(record, "thickness_mm", label),
        copper_um_per_side=_integer(record, "copper_um_per_side", label),
        sides=_integer(record, "sides", label),
        back_copper=_string(record, "back_copper", label),
        surface_finish=_string(record, "surface_finish", label),
    )
    if material.substrate != "FR-4":
        raise MaterialError(f"{GATE}: {label}.substrate must be FR-4")
    if material.thickness_mm <= 0:
        raise MaterialError(f"{GATE}: {label}.thickness_mm must be positive")
    if material.copper_um_per_side not in _COPPER_UM:
        allowed = ", ".join(str(item) for item in sorted(_COPPER_UM))
        raise MaterialError(f"{GATE}: {label}.copper_um_per_side must be one of {allowed}")
    if material.sides not in {1, 2}:
        raise MaterialError(f"{GATE}: {label}.sides must be 1 or 2")
    if material.back_copper not in _BACK_COPPER:
        raise MaterialError(f"{GATE}: {label}.back_copper is not a known handling mode")
    if material.surface_finish not in _FINISHES:
        raise MaterialError(f"{GATE}: {label}.surface_finish is not a known finish")
    if material.sides == 1 and material.back_copper != "absent":
        raise MaterialError(
            f"{GATE}: {label} has one copper side but back_copper={material.back_copper}; "
            "use back_copper: absent"
        )
    if material.sides == 2 and material.back_copper == "absent":
        raise MaterialError(
            f"{GATE}: {label} has two copper sides but back_copper=absent; declare floating, "
            "removed, ground_plane or signal"
        )
    return material


def load_material(board_manifest: Path) -> Material:
    try:
        raw = cast(object, yaml.safe_load(board_manifest.read_text(encoding="utf-8")))
    except yaml.YAMLError as exc:
        raise MaterialError(f"{GATE}: board manifest is not valid YAML: {exc}") from exc
    except OSError as exc:
        raise MaterialError(f"{GATE}: cannot read board manifest: {exc}") from exc
    document = _mapping(raw, "board manifest")
    try:
        validate_document(document, BOARD_SCHEMA, "board manifest")
    except ManifestError as exc:
        raise MaterialError(f"{GATE}: {exc}") from exc
    return material_from_mapping(document.get("material"), "board.yaml material")


__all__ = [
    "Material",
    "MaterialError",
    "load_material",
    "material_from_mapping",
]
