from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from firmware.grbl_cnc3020.grbl_build import (
    DEFAULT_CONFIG,
    DEFAULT_SERIAL,
    BuildError,
    check_baud_rate,
    load_config,
)

REPO_ROOT = Path(__file__).parents[2]


def test_committed_config_matches_serial_profile() -> None:
    check_baud_rate(load_config(DEFAULT_CONFIG), DEFAULT_SERIAL)


def test_baud_rate_mismatch_fails() -> None:
    config = load_config(DEFAULT_CONFIG)
    drifted = replace(
        config,
        required_defines=tuple(
            line.replace("BAUD_RATE 115200", "BAUD_RATE 57600") for line in config.required_defines
        ),
    )
    with pytest.raises(BuildError, match="does not match serial_baud"):
        check_baud_rate(drifted, DEFAULT_SERIAL)


def test_missing_baud_rate_fails() -> None:
    config = load_config(DEFAULT_CONFIG)
    stripped = replace(
        config,
        required_defines=tuple(line for line in config.required_defines if "BAUD_RATE" not in line),
        required_macros=tuple(line for line in config.required_macros if "BAUD_RATE" not in line),
    )
    with pytest.raises(BuildError, match="no BAUD_RATE"):
        check_baud_rate(stripped, DEFAULT_SERIAL)


def test_serial_profile_mismatch_uses_the_file(tmp_path: Path) -> None:
    serial = tmp_path / "serial.yaml"
    serial.write_text("schema_version: 1\nserial_baud: 250000\n", encoding="utf-8")
    with pytest.raises(BuildError, match="serial_baud 250000"):
        check_baud_rate(load_config(DEFAULT_CONFIG), serial)
