"""Load the required, default-free machine limits for manual motion.

Only ``safe_z``, ``max_feed_xy``, ``max_feed_z``, ``max_probe_feed_z_mm_min`` and
the optional measured ``travel_x_mm``/``travel_y_mm``/``travel_z_mm`` and
``limit_pulloff_mm`` are consumed here; every value comes from
``lib/machine/<profile>/limits.yaml`` and a missing or malformed required field is
an error, not a default (plan 006 D-10, plan 014 C-2). The loader is sender-side
and mirrors ``probe_config.py``; the CAM gates keep their own
``harness.gates.machine`` reader.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.common.hashing import sha256_bytes
from harness.schemas.manifest import LIMITS_SCHEMA, ManifestError, validate_document


class LimitsConfigError(ValueError):
    """A machine limits profile is missing, malformed or unsafe."""


@dataclass(frozen=True)
class LimitsConfig:
    safe_z: float
    max_feed_xy: float
    max_feed_z: float
    max_probe_feed_z_mm_min: float
    max_spindle_rpm: int
    max_z_work: float
    path: Path
    sha256: str
    travel_x_mm: float | None = None
    travel_y_mm: float | None = None
    travel_z_mm: float | None = None
    limit_pulloff_mm: float | None = None


def _number(document: Mapping[str, object], key: str) -> float:
    value = document.get(key)
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise LimitsConfigError(f"{key} must be a number")
    parsed = float(value)
    if not math.isfinite(parsed):
        raise LimitsConfigError(f"{key} must be finite")
    return parsed


def _optional_number(document: Mapping[str, object], key: str) -> float | None:
    if key not in document:
        return None
    return _number(document, key)


def load_limits_config(path: Path) -> LimitsConfig:
    """Read and validate one machine limits profile."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise LimitsConfigError(f"cannot read machine limits '{path}': {exc}") from exc
    try:
        document = cast(object, yaml.safe_load(raw.decode("utf-8")))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise LimitsConfigError(f"machine limits '{path}' are not valid YAML: {exc}") from exc
    if not isinstance(document, dict):
        raise LimitsConfigError(f"machine limits '{path}' must be a mapping")
    record = cast(Mapping[str, object], document)
    try:
        validate_document(record, LIMITS_SCHEMA, str(path))
    except ManifestError as exc:
        raise LimitsConfigError(str(exc)) from exc
    return LimitsConfig(
        safe_z=_number(record, "safe_z"),
        max_feed_xy=_number(record, "max_feed_xy"),
        max_feed_z=_number(record, "max_feed_z"),
        max_probe_feed_z_mm_min=_number(record, "max_probe_feed_z_mm_min"),
        max_spindle_rpm=int(_number(record, "max_spindle_rpm")),
        max_z_work=_number(record, "max_z_work"),
        path=path,
        sha256=sha256_bytes(raw),
        travel_x_mm=_optional_number(record, "travel_x_mm"),
        travel_y_mm=_optional_number(record, "travel_y_mm"),
        travel_z_mm=_optional_number(record, "travel_z_mm"),
        limit_pulloff_mm=_optional_number(record, "limit_pulloff_mm"),
    )


__all__ = ["LimitsConfig", "LimitsConfigError", "load_limits_config"]
