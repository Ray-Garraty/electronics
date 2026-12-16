from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import yaml

from harness.schemas.manifest import (
    BOARD_SCHEMA,
    CAM_OVERRIDES_SCHEMA,
    CIRCUIT_SCHEMA,
    GCODE_DIALECT_SCHEMA,
    INVARIANTS_SCHEMA,
    INVENTORY_SCHEMA,
    LIMITS_SCHEMA,
    MANUFACTURING_MANIFEST_SCHEMA,
    PARSED_SCHEMA,
    PLACEMENT_SCHEMA,
    PROBING_SCHEMA,
    ROUTING_LOOP_SUMMARY_SCHEMA,
    SCHEMATIC_LAYOUT_SCHEMA,
    SERIAL_SCHEMA,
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
        ("lib/machine/*/probing.yaml", PROBING_SCHEMA),
        ("lib/machine/*/serial.yaml", SERIAL_SCHEMA),
        ("*/*/fabrication/manufacturing_manifest.json", MANUFACTURING_MANIFEST_SCHEMA),
        ("*/*/cam/overrides.yaml", CAM_OVERRIDES_SCHEMA),
        ("lib/gcode/*.yaml", GCODE_DIALECT_SCHEMA),
        ("*/*/design/circuit.yaml", CIRCUIT_SCHEMA),
        ("*/*/design/schematic_layout.yaml", SCHEMATIC_LAYOUT_SCHEMA),
        ("*/*/design/placement.yaml", PLACEMENT_SCHEMA),
        ("*/*/output/routing-loop/*/summary.json", ROUTING_LOOP_SUMMARY_SCHEMA),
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
        PROBING_SCHEMA,
        SERIAL_SCHEMA,
        MANUFACTURING_MANIFEST_SCHEMA,
        CAM_OVERRIDES_SCHEMA,
        GCODE_DIALECT_SCHEMA,
        SCHEMATIC_LAYOUT_SCHEMA,
        CIRCUIT_SCHEMA,
        PLACEMENT_SCHEMA,
        ROUTING_LOOP_SUMMARY_SCHEMA,
    ):
        jsonschema.Draft202012Validator.check_schema(load_schema(name))


def test_committed_placement_specs_validate() -> None:
    specs = sorted((REPO_ROOT / "boards").glob("*/design/placement.yaml"))
    assert specs, "no committed design/placement.yaml found"
    for path in specs:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert validation_errors(document, PLACEMENT_SCHEMA) == [], path


def test_placement_hard_rule_ids_resolve() -> None:
    for spec in sorted((REPO_ROOT / "boards").glob("*/design/placement.yaml")):
        root = spec.parents[1]
        document = yaml.safe_load(spec.read_text(encoding="utf-8"))
        invariants = yaml.safe_load((root / "spec" / "invariants.yaml").read_text(encoding="utf-8"))
        known = {item["id"] for item in invariants["invariants"]}
        cited = set(document["hard_rules"])
        assert cited <= known, f"{spec}: unknown invariant ids {sorted(cited - known)}"


def test_placement_hard_rules_are_id_references() -> None:
    path = REPO_ROOT / "boards" / "ph_orp_ise" / "design" / "placement.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    document["hard_rules"] = ["INV-017", "INV-021"]
    assert validation_errors(document, PLACEMENT_SCHEMA) == []
    document["hard_rules"] = ["INV-017", "17"]
    assert validation_errors(document, PLACEMENT_SCHEMA) != []
    document["hard_rules"] = [{"id": "INV-017", "source": "TS §3.3", "statement": "text"}]
    assert validation_errors(document, PLACEMENT_SCHEMA) != []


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
    assert (
        validation_errors(_fixture("boards/synth_board/design/circuit.yaml"), CIRCUIT_SCHEMA) == []
    )


def test_committed_circuit_specs_validate_and_resolve_variants() -> None:
    specs = sorted((REPO_ROOT / "boards").glob("*/design/circuit.yaml"))
    for path in specs:
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert validation_errors(document, CIRCUIT_SCHEMA) == [], path
        assert isinstance(document, dict)
        for ref, part in document["parts"].items():
            if isinstance(part, str):
                variant = REPO_ROOT / "lib" / "components" / part / f"{part}.yaml"
            elif "variant" in part:
                variant = (
                    REPO_ROOT / "lib" / "components" / part["variant"] / f"{part['variant']}.yaml"
                )
            else:
                assert part.get("local") is True, (
                    f"{path}: part {ref} is neither a variant nor local"
                )
                continue
            assert variant.is_file(), f"{path}: part {ref} names unknown variant {part}"


def test_circuit_schema_rejects_unknown_top_level_field() -> None:
    document = _fixture("boards/synth_board/design/circuit.yaml")
    assert isinstance(document, dict)
    document["values"] = {}
    assert validation_errors(document, CIRCUIT_SCHEMA)


def test_circuit_schema_requires_local_facts() -> None:
    document = _fixture("boards/synth_board/design/circuit.yaml")
    assert isinstance(document, dict)
    parts = document["parts"]
    assert isinstance(parts, dict)
    local = parts["J9"]
    assert isinstance(local, dict)
    local.pop("footprint")
    assert validation_errors(document, CIRCUIT_SCHEMA)


def test_circuit_schema_restricts_rails_and_pin_refs() -> None:
    document = _fixture("boards/synth_board/design/circuit.yaml")
    assert isinstance(document, dict)
    rails = document["rails"]
    assert isinstance(rails, dict)
    rails["GND"] = "signal"
    assert validation_errors(document, CIRCUIT_SCHEMA)
    rails["GND"] = "gnd"
    nets = document["nets"]
    assert isinstance(nets, dict)
    nets["GND"][0]["extra"] = True
    assert validation_errors(document, CIRCUIT_SCHEMA)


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
        PROBING_SCHEMA,
        SERIAL_SCHEMA,
    ):
        raw = json.loads((REPO_ROOT / "harness" / "schemas" / name).read_text())
        assert isinstance(raw, dict)
