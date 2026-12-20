"""Load the required, default-free serial link configuration for one machine.

The baud rate is a firmware contract, not a process limit: it must equal the
``BAUD_RATE`` compiled into the controller. It is owned by
``lib/machine/<profile>/serial.yaml``; a missing or malformed field is an error,
not a default. Mirrors :mod:`tools.cnc_sender.probe_config`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.common.hashing import sha256_bytes
from harness.schemas.manifest import SERIAL_SCHEMA, ManifestError, validate_document


class SerialConfigError(ValueError):
    """A serial link profile is missing, malformed or unsafe."""


@dataclass(frozen=True)
class SerialConfig:
    schema_version: int
    serial_baud: int
    path: Path
    sha256: str


def validate_baud(baud: object) -> int:
    """Return a validated positive integer baud rate; reject silent defaults."""
    if not isinstance(baud, int) or isinstance(baud, bool):
        raise SerialConfigError("baud rate must be an integer")
    if baud <= 0:
        raise SerialConfigError("baud rate must be positive")
    return baud


def _integer(document: Mapping[str, object], key: str) -> int:
    value = document.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise SerialConfigError(f"{key} must be an integer")
    return value


def load_serial_config(path: Path) -> SerialConfig:
    """Read and validate one serial link profile."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SerialConfigError(f"cannot read serial profile '{path}': {exc}") from exc
    try:
        document = cast(object, yaml.safe_load(raw.decode("utf-8")))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        raise SerialConfigError(f"serial profile '{path}' is not valid YAML: {exc}") from exc
    if not isinstance(document, dict):
        raise SerialConfigError(f"serial profile '{path}' must be a mapping")
    record = cast(Mapping[str, object], document)
    try:
        validate_document(record, SERIAL_SCHEMA, str(path))
    except ManifestError as exc:
        raise SerialConfigError(str(exc)) from exc
    config = SerialConfig(
        schema_version=_integer(record, "schema_version"),
        serial_baud=_integer(record, "serial_baud"),
        path=path,
        sha256=sha256_bytes(raw),
    )
    if config.schema_version != 1:
        raise SerialConfigError("schema_version must be 1")
    if config.serial_baud <= 0:
        raise SerialConfigError("serial_baud must be positive")
    return config


__all__ = ["SerialConfig", "SerialConfigError", "load_serial_config", "validate_baud"]
