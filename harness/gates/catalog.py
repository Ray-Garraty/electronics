from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.schemas.manifest import VARIANT_SCHEMA, ManifestError, validate_document

CATALOG_DIR = Path("lib") / "components"

_VARIANT_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")


class CatalogError(Exception):
    """A catalog variant is missing or violates the component contract."""


@dataclass(frozen=True)
class PackageGeometry:
    mount: str
    pin_pitch_mm: float
    pad_width_mm: float
    pad_diameter_mm: float | None
    drill_diameter_mm: float | None
    envelope_mm: tuple[float, float]

    @property
    def pin_gap_mm(self) -> float:
        return self.pin_pitch_mm - self.pad_width_mm


@dataclass(frozen=True)
class Variant:
    id: str
    package: str
    symbol: str
    footprint: str
    pin_map: Mapping[str, str]
    mechanical_pads: tuple[str, ...]
    datasheet: str
    geometry: PackageGeometry


def _load_yaml(path: Path) -> object:
    if not path.is_file():
        raise CatalogError(f"catalog variant file '{path}' is missing; restore it")
    try:
        return cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as exc:
        raise CatalogError(f"catalog variant file '{path}' is not valid YAML: {exc}") from exc
    except OSError as exc:
        raise CatalogError(f"catalog variant file '{path}' cannot be read: {exc}") from exc


def _as_string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise CatalogError(f"{label} must be a non-empty string")
    return value


def _as_float(value: object, label: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise CatalogError(f"{label} must be a number")
    return float(value)


def _optional_float(record: Mapping[str, object], key: str, label: str) -> float | None:
    value = record.get(key)
    if value is None:
        return None
    return _as_float(value, f"{label}.{key}")


def _xy(record: Mapping[str, object], key: str, label: str) -> tuple[float, float]:
    raw = record.get(key)
    if not isinstance(raw, list) or len(cast(list[object], raw)) != 2:
        raise CatalogError(f"{label}.{key} must contain exactly two numbers")
    items = cast(list[object], raw)
    return (
        _as_float(items[0], f"{label}.{key}[0]"),
        _as_float(items[1], f"{label}.{key}[1]"),
    )


def _pin(value: object, label: str) -> str:
    if isinstance(value, bool):
        raise CatalogError(f"{label} must be a pin or pad number")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str) and value:
        return value
    raise CatalogError(f"{label} must be a non-empty string or an integer")


def _pin_map(record: Mapping[str, object]) -> tuple[Mapping[str, str], tuple[str, ...]]:
    raw = record.get("pin_map")
    if not isinstance(raw, dict):
        raise CatalogError("pin_map must be a mapping")
    pin_map: dict[str, str] = {}
    pads: dict[str, str] = {}
    for raw_key, raw_value in cast(dict[object, object], raw).items():
        pin = _pin(raw_key, "pin_map key")
        pad = _pin(raw_value, f"pin_map[{pin}]")
        if pin in pin_map:
            raise CatalogError(f"pin_map repeats symbol pin '{pin}'")
        if pad in pads:
            raise CatalogError(
                f"pin_map is not a bijection: pad '{pad}' is mapped from both "
                f"'{pads[pad]}' and '{pin}'"
            )
        pin_map[pin] = pad
        pads[pad] = pin
    raw_mechanical = record.get("mechanical_pads")
    if not isinstance(raw_mechanical, list):
        raise CatalogError("mechanical_pads must be a list")
    mechanical: list[str] = []
    for index, item in enumerate(cast(list[object], raw_mechanical)):
        mechanical.append(_pin(item, f"mechanical_pads[{index}]"))
    if len(set(mechanical)) != len(mechanical):
        raise CatalogError("mechanical_pads repeats a pad number")
    overlap = sorted(set(mechanical) & set(pads))
    if overlap:
        raise CatalogError(
            f"mechanical_pads must be unmapped, but {', '.join(overlap)} is also in pin_map"
        )
    return pin_map, tuple(mechanical)


def _geometry(record: Mapping[str, object]) -> PackageGeometry:
    raw = record.get("package_geometry")
    if not isinstance(raw, dict):
        raise CatalogError("package_geometry must be a mapping")
    geometry = cast(dict[str, object], raw)
    mount = _as_string(geometry.get("mount"), "package_geometry.mount")
    pin_pitch = _as_float(geometry.get("pin_pitch_mm"), "package_geometry.pin_pitch_mm")
    pad_width = _as_float(geometry.get("pad_width_mm"), "package_geometry.pad_width_mm")
    pad_diameter = _optional_float(geometry, "pad_diameter_mm", "package_geometry")
    drill = _optional_float(geometry, "drill_diameter_mm", "package_geometry")
    envelope = _xy(geometry, "envelope_mm", "package_geometry")
    if mount == "smd":
        if pad_diameter is not None or drill is not None:
            raise CatalogError(
                "package_geometry for an smd variant must set pad_diameter_mm and "
                "drill_diameter_mm to null"
            )
    elif mount == "through_hole":
        if pad_diameter is None or drill is None:
            raise CatalogError(
                "package_geometry for a through_hole variant must set pad_diameter_mm "
                "and drill_diameter_mm"
            )
        if pad_diameter <= drill:
            raise CatalogError("package_geometry pad_diameter_mm must exceed drill_diameter_mm")
    else:
        raise CatalogError(f"package_geometry.mount '{mount}' must be smd or through_hole")
    if pin_pitch <= pad_width:
        raise CatalogError("package_geometry pin_pitch_mm must exceed pad_width_mm")
    return PackageGeometry(
        mount=mount,
        pin_pitch_mm=pin_pitch,
        pad_width_mm=pad_width,
        pad_diameter_mm=pad_diameter,
        drill_diameter_mm=drill,
        envelope_mm=envelope,
    )


def load_variant(repo_root: Path, variant_id: str) -> Variant:
    if not _VARIANT_PATTERN.fullmatch(variant_id):
        raise CatalogError(f"variant id '{variant_id}' must be lowercase snake_case")
    path = repo_root / CATALOG_DIR / variant_id / f"{variant_id}.yaml"
    raw = _load_yaml(path)
    if not isinstance(raw, dict):
        raise CatalogError(f"catalog variant file '{path}' must be a mapping")
    document = cast(dict[str, object], raw)
    try:
        validate_document(document, VARIANT_SCHEMA, str(path))
    except ManifestError as exc:
        raise CatalogError(str(exc)) from exc
    declared = document.get("id")
    if declared != variant_id:
        raise CatalogError(
            f"catalog variant file '{path}' declares id '{declared}', expected '{variant_id}'"
        )
    pin_map, mechanical_pads = _pin_map(document)
    return Variant(
        id=variant_id,
        package=_as_string(document.get("package"), "package"),
        symbol=_as_string(document.get("symbol"), "symbol"),
        footprint=_as_string(document.get("footprint"), "footprint"),
        pin_map=pin_map,
        mechanical_pads=mechanical_pads,
        datasheet=_as_string(document.get("datasheet"), "datasheet"),
        geometry=_geometry(document),
    )
