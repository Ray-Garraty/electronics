from __future__ import annotations

from pathlib import Path

import yaml

from harness.schemas import manifest

EXAMPLE = Path(__file__).parents[2] / "lib" / "machine" / "example" / "probing.yaml"


def _document() -> dict[str, object]:
    loaded = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _errors(document: dict[str, object]) -> list[str]:
    return manifest.validation_errors(document, manifest.PROBING_SCHEMA)


def test_example_probing_profile_is_valid() -> None:
    assert _errors(_document()) == []


def test_missing_field_is_rejected() -> None:
    document = _document()
    del document["grid_points_x"]
    assert any("grid_points_x" in error for error in _errors(document))


def test_unknown_field_is_rejected() -> None:
    document = _document()
    document["extra"] = 1
    assert _errors(document)


def test_wrong_type_is_rejected() -> None:
    document = _document()
    document["method"] = 1
    assert _errors(document)


def test_non_bit_method_is_rejected() -> None:
    document = _document()
    document["method"] = "plate"
    assert _errors(document)
