from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import jsonschema

SCHEMA_DIR = Path(__file__).resolve().parent
SCHEMA_SUFFIX = ".schema.json"


def schema_files() -> tuple[str, ...]:
    return tuple(sorted(path.name for path in SCHEMA_DIR.glob(f"*{SCHEMA_SUFFIX}")))


def constant_name(schema_file: str) -> str:
    return schema_file.removesuffix(SCHEMA_SUFFIX).upper() + "_SCHEMA"


def __getattr__(name: str) -> str:
    if name.endswith("_SCHEMA"):
        candidate = name.removesuffix("_SCHEMA").lower() + SCHEMA_SUFFIX
        if (SCHEMA_DIR / candidate).is_file():
            return candidate
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class ManifestError(Exception):
    """A manifest cannot be validated against its registered schema."""


def load_schema(name: str) -> dict[str, Any]:
    path = SCHEMA_DIR / name
    if not path.is_file():
        raise ManifestError(
            f"schema '{name}' is missing from {SCHEMA_DIR}; restore the committed schema"
        )
    raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    if not isinstance(raw, dict):
        raise ManifestError(f"schema '{name}' must be a JSON object")
    return cast(dict[str, Any], raw)


def _location(error: jsonschema.ValidationError) -> str:
    if not error.absolute_path:
        return "<document>"
    return ".".join(str(part) for part in error.absolute_path)


def validation_errors(document: Any, schema_name: str) -> list[str]:
    validator: Any = jsonschema.Draft202012Validator(load_schema(schema_name))
    errors = sorted(
        validator.iter_errors(document),
        key=lambda item: [str(part) for part in item.absolute_path],
    )
    return [f"{_location(error)}: {error.message}" for error in errors]


def validate_document(document: Any, schema_name: str, source: str) -> None:
    errors = validation_errors(document, schema_name)
    if not errors:
        return
    details = "; ".join(errors)
    raise ManifestError(f"{source} does not match {schema_name}: {details}")
