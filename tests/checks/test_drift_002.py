from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.schemas import manifest
from scripts.checks.configs import SCHEMA_MAPPINGS

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "harness" / "schemas"


def _schema_files() -> set[str]:
    return {path.name for path in SCHEMA_DIR.glob("*.schema.json")}


def test_every_schema_file_has_a_derived_constant() -> None:
    for name in _schema_files():
        attribute = manifest.constant_name(name)
        assert getattr(manifest, attribute) == name


def test_unknown_schema_constant_fails() -> None:
    name = "NOT_A_REAL_SCHEMA"
    with pytest.raises(AttributeError):
        getattr(manifest, name)


def test_every_schema_is_mapped_once() -> None:
    mapped = [mapping.schema_path for mapping in SCHEMA_MAPPINGS]
    assert len(mapped) == len(set(mapped))
    assert set(mapped) == _schema_files()


def test_mapping_schemas_exist() -> None:
    for mapping in SCHEMA_MAPPINGS:
        assert (SCHEMA_DIR / mapping.schema_path).is_file()


def test_every_schema_declares_its_identity() -> None:
    for path in SCHEMA_DIR.glob("*.schema.json"):
        document = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(document, dict)
        assert document.get("$schema") == "https://json-schema.org/draft/2020-12/schema"
        assert document.get("$id")
        assert document.get("title")
        assert document.get("type") == "object"


def test_load_schema_reads_every_schema_file() -> None:
    for name in _schema_files():
        schema = manifest.load_schema(name)
        assert schema["$id"]
