from __future__ import annotations

from pathlib import Path

import yaml

from harness.schemas import manifest

EXAMPLE = Path(__file__).parents[2] / "lib" / "machine" / "example" / "serial.yaml"


def _document() -> dict[str, object]:
    loaded = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _errors(document: dict[str, object]) -> list[str]:
    return manifest.validation_errors(document, manifest.SERIAL_SCHEMA)


def test_example_serial_profile_is_valid() -> None:
    assert _errors(_document()) == []


def test_missing_field_is_rejected() -> None:
    document = _document()
    del document["serial_baud"]
    assert any("serial_baud" in error for error in _errors(document))


def test_unknown_field_is_rejected() -> None:
    document = _document()
    document["extra"] = 1
    assert _errors(document)


def test_wrong_type_is_rejected() -> None:
    document = _document()
    document["serial_baud"] = "115200"
    assert _errors(document)


def test_non_positive_baud_is_rejected() -> None:
    document = _document()
    document["serial_baud"] = 0
    assert _errors(document)
