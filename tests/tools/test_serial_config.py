from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.cnc_sender.serial_config import (
    SerialConfigError,
    load_serial_config,
    validate_baud,
)

EXAMPLE = Path(__file__).parents[2] / "lib" / "machine" / "example" / "serial.yaml"

BASE: dict[str, Any] = {
    "schema_version": 1,
    "serial_baud": 115200,
}


def _write(
    tmp_path: Path,
    *,
    remove: tuple[str, ...] = (),
    **overrides: object,
) -> Path:
    document = dict(BASE)
    document.update(overrides)
    for key in remove:
        document.pop(key, None)
    path = tmp_path / "serial.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def test_example_profile_loads_with_its_hash() -> None:
    config = load_serial_config(EXAMPLE)
    assert config.serial_baud == 115200
    assert config.path == EXAMPLE
    assert len(config.sha256) == 64


def test_valid_override_loads(tmp_path: Path) -> None:
    path = _write(tmp_path, serial_baud=250000)
    config = load_serial_config(path)
    assert config.serial_baud == 250000


@pytest.mark.parametrize(
    ("remove", "overrides", "match"),
    [
        (("serial_baud",), {}, "serial_baud"),
        (("schema_version",), {}, "schema_version"),
        ((), {"schema_version": 2}, "schema_version"),
        ((), {"serial_baud": 0}, "serial_baud"),
        ((), {"serial_baud": -1}, "serial_baud"),
        ((), {"serial_baud": "115200"}, "serial_baud"),
        ((), {"serial_baud": True}, "serial_baud"),
        ((), {"extra": 1}, "extra"),
    ],
)
def test_invalid_profiles_fail_closed(
    tmp_path: Path,
    remove: tuple[str, ...],
    overrides: dict[str, object],
    match: str,
) -> None:
    path = _write(tmp_path, remove=remove, **overrides)
    with pytest.raises(SerialConfigError, match=match):
        load_serial_config(path)


def test_malformed_yaml_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "serial.yaml"
    path.write_text("[", encoding="utf-8")
    with pytest.raises(SerialConfigError, match="YAML"):
        load_serial_config(path)


def test_missing_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(SerialConfigError, match="cannot read"):
        load_serial_config(tmp_path / "missing.yaml")


@pytest.mark.parametrize("baud", [1, 9600, 115200, 250000])
def test_validate_baud_accepts_positive_values(baud: int) -> None:
    assert validate_baud(baud) == baud


@pytest.mark.parametrize("baud", [0, -1, -115200])
def test_validate_baud_rejects_nonpositive_values(baud: int) -> None:
    with pytest.raises(SerialConfigError, match="positive"):
        validate_baud(baud)


@pytest.mark.parametrize("baud", [True, 115200.0, "115200", None])
def test_validate_baud_rejects_non_integers(baud: object) -> None:
    with pytest.raises(SerialConfigError, match="integer"):
        validate_baud(baud)
