"""Load the required, default-free probing profile for one machine.

Every field comes from ``lib/machine/<profile>/probing.yaml``; a missing field
is an error, not a default (plan 005 D-5). The loader is sender-side so the CAM
gates do not depend on Stage 7 probing values.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.common.hashing import sha256_bytes
from harness.schemas.manifest import PROBING_SCHEMA, ManifestError, validate_document
from tools.cnc_sender.limits_config import LimitsConfig

BITS_AS_PROBE = "bit_as_probe"


class ProbeConfigError(ValueError):
    """A probing profile is missing, malformed or unsafe."""


@dataclass(frozen=True)
class ProbeConfig:
    schema_version: int
    method: str
    reference_x_mm: float
    reference_y_mm: float
    safe_z_mm: float
    probe_depth_mm: float
    probe_feed_mm_min: float
    grid_points_x: int
    grid_points_y: int
    border_margin_mm: float
    interpolation_points_x: int
    interpolation_points_y: int
    interpolation_kind: int
    path: Path
    sha256: str


def _number(document: Mapping[str, object], key: str) -> float:
    return _finite_field(document.get(key), key)


def _finite_field(value: object, key: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ProbeConfigError(f"{key} must be a number")
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ProbeConfigError(f"{key} must be finite")
    return parsed


def _integer(document: Mapping[str, object], key: str) -> int:
    value = document.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ProbeConfigError(f"{key} must be an integer")
    return value


def _string(document: Mapping[str, object], key: str) -> str:
    value = document.get(key)
    if not isinstance(value, str) or not value:
        raise ProbeConfigError(f"{key} must be a non-empty string")
    return value


def _validate_identity(config: ProbeConfig) -> None:
    if config.schema_version != 1:
        raise ProbeConfigError("schema_version must be 1")
    if config.method != BITS_AS_PROBE:
        raise ProbeConfigError(f"method must be '{BITS_AS_PROBE}'")


def _validate_motion(config: ProbeConfig) -> None:
    safe_z = _finite_field(config.safe_z_mm, "safe_z_mm")
    depth = _finite_field(config.probe_depth_mm, "probe_depth_mm")
    feed = _finite_field(config.probe_feed_mm_min, "probe_feed_mm_min")
    if safe_z <= 0:
        raise ProbeConfigError("safe_z_mm must be positive")
    if depth >= 0:
        raise ProbeConfigError("probe_depth_mm must be negative")
    if depth >= safe_z:
        raise ProbeConfigError("probe_depth_mm must be below safe_z_mm")
    if feed <= 0:
        raise ProbeConfigError("probe_feed_mm_min must be positive")


def _validate_grid(config: ProbeConfig) -> None:
    if config.grid_points_x < 2 or config.grid_points_y < 2:
        raise ProbeConfigError("grid must have at least two points per axis")
    if config.border_margin_mm < 0:
        raise ProbeConfigError("border_margin_mm must be non-negative")
    if config.interpolation_points_x < 2 or config.interpolation_points_y < 2:
        raise ProbeConfigError("interpolation grid must have at least two points per axis")
    if config.interpolation_kind < 0:
        raise ProbeConfigError("interpolation_kind must be non-negative")


def _validate_values(config: ProbeConfig) -> None:
    _validate_identity(config)
    _validate_motion(config)
    _validate_grid(config)


def validate_probe_limits(config: ProbeConfig, limits: LimitsConfig) -> None:
    """Fail closed unless the probing profile fits the machine limits (plan 014 C-2)."""
    _validate_motion(config)
    cap = _finite_field(limits.max_probe_feed_z_mm_min, "max_probe_feed_z_mm_min")
    if cap <= 0:
        raise ProbeConfigError("max_probe_feed_z_mm_min must be positive")
    if config.probe_feed_mm_min > cap:
        raise ProbeConfigError(
            f"probe_feed_mm_min {config.probe_feed_mm_min:g} exceeds "
            f"max_probe_feed_z_mm_min {cap:g}"
        )
    travel_z = limits.travel_z_mm
    if travel_z is not None:
        travel = _finite_field(travel_z, "travel_z_mm")
        if travel <= 0:
            raise ProbeConfigError("travel_z_mm must be positive")
        required = config.safe_z_mm - config.probe_depth_mm
        if required > travel:
            raise ProbeConfigError(
                f"safe_z_mm - probe_depth_mm ({required:g}) exceeds travel_z_mm {travel:g}"
            )


def load_probe_config(path: Path) -> ProbeConfig:
    """Read and validate one probing profile."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ProbeConfigError(f"cannot read probing profile '{path}': {exc}") from exc
    try:
        document = cast(object, yaml.safe_load(raw.decode("utf-8")))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ProbeConfigError(f"probing profile '{path}' is not valid YAML: {exc}") from exc
    if not isinstance(document, dict):
        raise ProbeConfigError(f"probing profile '{path}' must be a mapping")
    record = cast(Mapping[str, object], document)
    try:
        validate_document(record, PROBING_SCHEMA, str(path))
    except ManifestError as exc:
        raise ProbeConfigError(str(exc)) from exc
    config = ProbeConfig(
        schema_version=_integer(record, "schema_version"),
        method=_string(record, "method"),
        reference_x_mm=_number(record, "reference_x_mm"),
        reference_y_mm=_number(record, "reference_y_mm"),
        safe_z_mm=_number(record, "safe_z_mm"),
        probe_depth_mm=_number(record, "probe_depth_mm"),
        probe_feed_mm_min=_number(record, "probe_feed_mm_min"),
        grid_points_x=_integer(record, "grid_points_x"),
        grid_points_y=_integer(record, "grid_points_y"),
        border_margin_mm=_number(record, "border_margin_mm"),
        interpolation_points_x=_integer(record, "interpolation_points_x"),
        interpolation_points_y=_integer(record, "interpolation_points_y"),
        interpolation_kind=_integer(record, "interpolation_kind"),
        path=path,
        sha256=sha256_bytes(raw),
    )
    _validate_values(config)
    return config


__all__ = [
    "BITS_AS_PROBE",
    "ProbeConfig",
    "ProbeConfigError",
    "load_probe_config",
    "validate_probe_limits",
]
