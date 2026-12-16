from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import jsonschema
import yaml

from harness.schemas.manifest import BOARD_SCHEMA, ManifestError, load_schema, validate_document

GATE = "G0"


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


def _material_schema() -> dict[str, Any]:
    properties = cast(dict[str, object], load_schema(BOARD_SCHEMA).get("properties", {}))
    material = properties.get("material")
    if not isinstance(material, dict):
        raise MaterialError(f"{GATE}: {BOARD_SCHEMA} has no material schema")
    return cast(dict[str, Any], material)


def _schema_error(material: Material) -> str | None:
    validator: Any = jsonschema.Draft202012Validator(_material_schema())
    errors = sorted(validator.iter_errors(material.document()), key=lambda item: list(item.path))
    return errors[0].message if errors else None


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
    error = _schema_error(material)
    if error is not None:
        raise MaterialError(f"{GATE}: {label} violates {BOARD_SCHEMA}: {error}")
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
