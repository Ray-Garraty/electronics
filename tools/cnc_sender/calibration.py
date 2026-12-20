"""Linear-movement calibration: steps/mm math and the machine-profile update.

The calibration run homes every axis and jogs the selected axis to its negative
limit; the operator measures the real travel. Only the explicit save action
writes the corrected ``$10x`` to EEPROM and the measured travel to the machine
profile, so a calculation alone never mutates the machine or the repository.
"""

from __future__ import annotations

import math
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from tools.cnc_sender.limits_config import load_limits_config

STEPS_SETTING_KEYS: dict[str, int] = {"X": 100, "Y": 101, "Z": 102}


class CalibrationError(ValueError):
    """A calibration value or profile update is invalid."""


@dataclass(frozen=True)
class CalibrationReference:
    """The measured-run baseline the actual travel is entered against."""

    axis: str
    commanded_mm: float
    old_steps_per_mm: float


@dataclass(frozen=True)
class PreparedTravelProfile:
    """Validated profile update bytes with the prior state for rollback."""

    path: Path
    prior: bytes
    updated: bytes
    mode: int


def axis_letter(value: str) -> str:
    axis = value.strip().upper()
    if axis not in STEPS_SETTING_KEYS:
        raise CalibrationError("axis must be one of X, Y, Z")
    return axis


def _positive(value: float, label: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed) or parsed <= 0:
        raise CalibrationError(f"{label} must be a positive finite number")
    return parsed


def validate_steps_per_mm(value: float) -> float:
    return _positive(value, "steps/mm")


def validate_travel_mm(value: float) -> float:
    return _positive(value, "travel, mm")


def compute_steps_per_mm(old_steps_per_mm: float, commanded_mm: float, actual_mm: float) -> float:
    """Return the corrected steps/mm: ``old * commanded / actual``."""
    old = _positive(old_steps_per_mm, "current steps/mm")
    commanded = _positive(commanded_mm, "commanded travel")
    actual = _positive(actual_mm, "actual travel")
    return old * commanded / actual


def _write_atomic_bytes(path: Path, data: bytes, mode: int) -> None:
    """Write bytes to a same-directory temp file, fsync it and replace ``path``."""
    temp_path: Path | None = None
    try:
        descriptor, temp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
        )
        temp_path = Path(temp_name)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_path, mode)
        os.replace(temp_path, path)
        temp_path = None
    except OSError as exc:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise CalibrationError(f"cannot write machine profile '{path}': {exc}") from exc


def _restore_bytes(path: Path, prior: bytes, mode: int) -> None:
    _write_atomic_bytes(path, prior, mode)


def _profile_prior(path: Path) -> tuple[bytes, int]:
    try:
        prior = path.read_bytes()
        prior_mode = stat.S_IMODE(path.stat().st_mode)
    except OSError as exc:
        raise CalibrationError(f"cannot read machine profile '{path}': {exc}") from exc
    if prior_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH) == 0:
        raise CalibrationError(f"cannot write machine profile '{path}': profile is read-only")
    return prior, prior_mode


def _render_travel_profile(path: Path, prior: bytes, key: str, actual: float) -> bytes:
    try:
        raw = prior.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CalibrationError(f"machine profile '{path}' is not valid UTF-8: {exc}") from exc
    pattern = re.compile(
        rf"^(\s*{re.escape(key)}\s*:\s*)([+-]?(?:\d+(?:\.\d*)?|\.\d+))",
        re.MULTILINE,
    )
    updated, count = pattern.subn(lambda match: f"{match.group(1)}{actual:.3f}", raw, count=1)
    if count != 1:
        raise CalibrationError(f"machine profile '{path}' has no single {key} value")
    return updated.encode("utf-8")


def _validate_profile_bytes(path: Path, data: bytes) -> None:
    temp_path: Path | None = None
    try:
        descriptor, temp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".check", dir=path.parent
        )
        temp_path = Path(temp_name)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        load_limits_config(temp_path)
    except CalibrationError:
        raise
    except Exception as exc:
        raise CalibrationError(
            f"machine profile '{path}' failed reload validation and was rolled back: {exc}"
        ) from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def prepare_travel_profile_update(path: Path, axis: str, actual_mm: float) -> PreparedTravelProfile:
    """Validate the profile and render updated bytes without touching the target."""
    resolved = axis_letter(axis)
    actual = validate_travel_mm(actual_mm)
    key = f"travel_{resolved.lower()}_mm"
    prior, prior_mode = _profile_prior(path)
    updated = _render_travel_profile(path, prior, key, actual)
    _validate_profile_bytes(path, updated)
    return PreparedTravelProfile(path=path, prior=prior, updated=updated, mode=prior_mode)


def apply_travel_profile_update(prepared: PreparedTravelProfile) -> None:
    """Atomically replace the profile with the prepared bytes and reload-validate."""
    _write_atomic_bytes(prepared.path, prepared.updated, prepared.mode)
    try:
        load_limits_config(prepared.path)
    except Exception as exc:
        _restore_bytes(prepared.path, prepared.prior, prepared.mode)
        raise CalibrationError(
            f"machine profile '{prepared.path}' failed reload validation and was rolled back: {exc}"
        ) from exc


def restore_travel_profile(prepared: PreparedTravelProfile) -> None:
    """Atomically restore the prior profile bytes captured before the update."""
    _write_atomic_bytes(prepared.path, prepared.prior, prepared.mode)


def update_travel_profile(path: Path, axis: str, actual_mm: float) -> None:
    """Atomically write the measured travel to ``travel_<axis>_mm`` and reload-validate."""
    prepared = prepare_travel_profile_update(path, axis, actual_mm)
    apply_travel_profile_update(prepared)


__all__ = [
    "STEPS_SETTING_KEYS",
    "CalibrationError",
    "CalibrationReference",
    "PreparedTravelProfile",
    "apply_travel_profile_update",
    "axis_letter",
    "compute_steps_per_mm",
    "prepare_travel_profile_update",
    "restore_travel_profile",
    "update_travel_profile",
    "validate_steps_per_mm",
    "validate_travel_mm",
]
