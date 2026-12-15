from __future__ import annotations

import json
import tomllib
from pathlib import Path

from harness.schemas import manifest

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "harness" / "schemas"
REGISTRY = SCHEMA_DIR / "registry.toml"
CONSTANTS = {
    "board": manifest.BOARD_SCHEMA,
    "workspace": manifest.WORKSPACE_SCHEMA,
    "inventory": manifest.INVENTORY_SCHEMA,
    "limits": manifest.LIMITS_SCHEMA,
    "probing": manifest.PROBING_SCHEMA,
    "serial": manifest.SERIAL_SCHEMA,
    "parsed": manifest.PARSED_SCHEMA,
    "invariants": manifest.INVARIANTS_SCHEMA,
    "variant": manifest.VARIANT_SCHEMA,
    "manufacturing_manifest": manifest.MANUFACTURING_MANIFEST_SCHEMA,
    "cam_overrides": manifest.CAM_OVERRIDES_SCHEMA,
    "gcode_dialect": manifest.GCODE_DIALECT_SCHEMA,
    "schematic_layout": manifest.SCHEMATIC_LAYOUT_SCHEMA,
    "circuit": manifest.CIRCUIT_SCHEMA,
    "placement": manifest.PLACEMENT_SCHEMA,
    "routing_loop_summary": manifest.ROUTING_LOOP_SUMMARY_SCHEMA,
}


def _registered() -> set[str]:
    raw = tomllib.loads(REGISTRY.read_text(encoding="utf-8"))
    return {
        entry["schema"]
        for entry in raw.get("mapping", [])
        if isinstance(entry, dict) and isinstance(entry.get("schema"), str)
    }


def _schema_files() -> set[str]:
    return {path.name for path in SCHEMA_DIR.glob("*.schema.json")}


def test_registry_and_constants_reference_existing_schemas() -> None:
    files = _schema_files()
    for name in _registered() | set(CONSTANTS.values()):
        assert name in files
        assert (SCHEMA_DIR / name).is_file()


def test_every_schema_is_registered_and_owned_by_a_constant() -> None:
    files = _schema_files()
    assert files == _registered()
    assert set(CONSTANTS.values()) == files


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
