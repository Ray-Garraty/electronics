from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import jsonschema

SCHEMA_DIR = Path(__file__).resolve().parent

BOARD_SCHEMA = "board.schema.json"
WORKSPACE_SCHEMA = "workspace.schema.json"
INVENTORY_SCHEMA = "inventory.schema.json"
LIMITS_SCHEMA = "limits.schema.json"
PROBING_SCHEMA = "probing.schema.json"
SERIAL_SCHEMA = "serial.schema.json"
PARSED_SCHEMA = "parsed.schema.json"
INVARIANTS_SCHEMA = "invariants.schema.json"
VARIANT_SCHEMA = "variant.schema.json"
MANUFACTURING_MANIFEST_SCHEMA = "manufacturing_manifest.schema.json"
CAM_OVERRIDES_SCHEMA = "cam_overrides.schema.json"
GCODE_DIALECT_SCHEMA = "gcode_dialect.schema.json"
SCHEMATIC_LAYOUT_SCHEMA = "schematic_layout.schema.json"
CIRCUIT_SCHEMA = "circuit.schema.json"
PLACEMENT_SCHEMA = "placement.schema.json"
ROUTING_LOOP_SUMMARY_SCHEMA = "routing_loop_summary.schema.json"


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
