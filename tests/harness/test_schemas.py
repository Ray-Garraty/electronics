from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import yaml

from harness.schemas.manifest import (
    BOARD_SCHEMA,
    CAM_OVERRIDES_SCHEMA,
    GCODE_DIALECT_SCHEMA,
    INVARIANTS_SCHEMA,
    INVENTORY_SCHEMA,
    LIMITS_SCHEMA,
    MANUFACTURING_MANIFEST_SCHEMA,
    PARSED_SCHEMA,
    PLACEMENT_SCHEMA,
    SCHEMATIC_LAYOUT_SCHEMA,
    VARIANT_SCHEMA,
    WORKSPACE_SCHEMA,
    load_schema,
    validation_errors,
)
from scripts.checks.configs import load_registry

FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"
REPO_ROOT = Path(__file__).parents[2]
REGISTRY = REPO_ROOT / "harness" / "schemas" / "registry.toml"


def _fixture(name: str) -> object:
    return yaml.safe_load((FIXTURE / name).read_text(encoding="utf-8"))


def test_registry_maps_workspace_and_board() -> None:
    mappings = load_registry(REGISTRY)
    assert {(item.pattern, item.schema_path) for item in mappings} == {
        ("workspace.yaml", WORKSPACE_SCHEMA),
        ("*/*/board.yaml", BOARD_SCHEMA),
        ("*/*/spec/parsed.json", PARSED_SCHEMA),
        ("*/*/spec/invariants.yaml", INVARIANTS_SCHEMA),
        ("lib/components/*/*.yaml", VARIANT_SCHEMA),
        ("lib/machine/*/inventory.yaml", INVENTORY_SCHEMA),
        ("lib/machine/*/limits.yaml", LIMITS_SCHEMA),
        ("*/*/fabrication/manufacturing_manifest.json", MANUFACTURING_MANIFEST_SCHEMA),
        ("*/*/cam/overrides.yaml", CAM_OVERRIDES_SCHEMA),
        ("lib/gcode/*.yaml", GCODE_DIALECT_SCHEMA),
        ("*/*/design/schematic_layout.yaml", SCHEMATIC_LAYOUT_SCHEMA),
        ("*/*/design/placement.yaml", PLACEMENT_SCHEMA),
    }


def test_registered_schemas_are_valid() -> None:
    for name in (
        WORKSPACE_SCHEMA,
        BOARD_SCHEMA,
        PARSED_SCHEMA,
        INVARIANTS_SCHEMA,
        VARIANT_SCHEMA,
        INVENTORY_SCHEMA,
        LIMITS_SCHEMA,
        MANUFACTURING_MANIFEST_SCHEMA,
        CAM_OVERRIDES_SCHEMA,
        GCODE_DIALECT_SCHEMA,
        SCHEMATIC_LAYOUT_SCHEMA,
        PLACEMENT_SCHEMA,
    ):
        jsonschema.Draft202012Validator.check_schema(load_schema(name))


def test_fixture_manifests_validate() -> None:
    assert validation_errors(_fixture("workspace.yaml"), WORKSPACE_SCHEMA) == []
    assert validation_errors(_fixture("boards/synth_board/board.yaml"), BOARD_SCHEMA) == []
    assert (
        validation_errors(_fixture("boards/synth_board/spec/invariants.yaml"), INVARIANTS_SCHEMA)
        == []
    )
    assert validation_errors(_fixture("boards/synth_board/spec/parsed.json"), PARSED_SCHEMA) == []
    assert (
        validation_errors(_fixture("lib/components/synth_opamp/synth_opamp.yaml"), VARIANT_SCHEMA)
        == []
    )


def test_board_schema_rejects_missing_required_field() -> None:
    document = _fixture("boards/synth_board/board.yaml")
    assert isinstance(document, dict)
    document.pop("machine")
    assert validation_errors(document, BOARD_SCHEMA)


def test_board_schema_requires_material() -> None:
    document = _fixture("boards/synth_board/board.yaml")
    assert isinstance(document, dict)
    document.pop("material")
    assert validation_errors(document, BOARD_SCHEMA)


def test_board_material_must_match_copper_sides() -> None:
    document = _fixture("boards/synth_board/board.yaml")
    assert isinstance(document, dict)
    material = document["material"]
    assert isinstance(material, dict)
    material["sides"] = 1
    material["back_copper"] = "floating"
    assert validation_errors(document, BOARD_SCHEMA)
    material["back_copper"] = "absent"
    assert validation_errors(document, BOARD_SCHEMA) == []


def test_workspace_schema_rejects_unknown_field() -> None:
    document = {"active_board": "synth_board", "extra": True}
    assert validation_errors(document, WORKSPACE_SCHEMA)


def test_schema_files_are_json_objects() -> None:
    for name in (
        WORKSPACE_SCHEMA,
        BOARD_SCHEMA,
        PARSED_SCHEMA,
        INVARIANTS_SCHEMA,
        VARIANT_SCHEMA,
        INVENTORY_SCHEMA,
        LIMITS_SCHEMA,
    ):
        raw = json.loads((REPO_ROOT / "harness" / "schemas" / name).read_text())
        assert isinstance(raw, dict)
