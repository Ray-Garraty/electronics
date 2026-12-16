from __future__ import annotations

import argparse
import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import jsonschema
import yaml

from harness.schemas.manifest import SCHEMA_DIR, load_schema
from scripts.checks.findings import Finding, report

RULE_SYNTAX = "CFG-001"
RULE_SCHEMA = "CFG-002"


@dataclass(frozen=True)
class SchemaMapping:
    pattern: str
    schema_path: str
    excludes: tuple[str, ...] = ()


# Config path -> JSON Schema mapping (CFG-002). Each schema file has exactly one
# mapping; a board/config change adds a schema, never a separate registry file.
SCHEMA_MAPPINGS: tuple[SchemaMapping, ...] = (
    SchemaMapping("workspace.yaml", "workspace.schema.json"),
    SchemaMapping("*/*/board.yaml", "board.schema.json"),
    SchemaMapping("*/*/spec/parsed.json", "parsed.schema.json"),
    SchemaMapping("*/*/spec/invariants.yaml", "invariants.schema.json"),
    SchemaMapping(
        "lib/components/*/*.yaml",
        "variant.schema.json",
        (
            "lib/components/*/params.yaml",
            "lib/components/*/datasheets/*.yaml",
        ),
    ),
    SchemaMapping("lib/machine/*/inventory.yaml", "inventory.schema.json"),
    SchemaMapping("lib/machine/*/limits.yaml", "limits.schema.json"),
    SchemaMapping("lib/gcode/*.yaml", "gcode_dialect.schema.json"),
    SchemaMapping(
        "*/*/fabrication/manufacturing_manifest.json", "manufacturing_manifest.schema.json"
    ),
    SchemaMapping("*/*/cam/overrides.yaml", "cam_overrides.schema.json"),
    SchemaMapping("*/*/design/circuit.yaml", "circuit.schema.json"),
    SchemaMapping("*/*/design/schematic_layout.yaml", "schematic_layout.schema.json"),
    SchemaMapping("*/*/design/placement.yaml", "placement.schema.json"),
    SchemaMapping("*/*/output/routing-loop/*/summary.json", "routing_loop_summary.schema.json"),
    SchemaMapping("lib/machine/*/probing.yaml", "probing.schema.json"),
    SchemaMapping("lib/machine/*/serial.yaml", "serial.schema.json"),
)


def parse_document(path: str, text: str) -> object:
    if path.endswith(".json"):
        return cast(object, json.loads(text))
    return cast(object, yaml.safe_load(text))


def check_syntax(path: str, text: str) -> tuple[object | None, Finding | None]:
    try:
        return parse_document(path, text), None
    except json.JSONDecodeError as exc:
        return None, Finding(RULE_SYNTAX, path, exc.lineno, f"does not parse as JSON: {exc.msg}")
    except yaml.YAMLError as exc:
        return None, Finding(RULE_SYNTAX, path, 1, f"does not parse as YAML: {exc}")


def check_schema(path: str, data: Any, schema: dict[str, Any]) -> list[Finding]:
    validator: Any = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(data), key=lambda item: list(item.path))
    return [Finding(RULE_SCHEMA, path, 1, f"schema: {error.message}") for error in errors]


def _load_schema(schema_dir: Path, name: str) -> dict[str, Any]:
    if schema_dir == SCHEMA_DIR:
        return load_schema(name)
    path = schema_dir / name
    loaded = cast(object, json.loads(path.read_text(encoding="utf-8")))
    if not isinstance(loaded, dict):
        raise ValueError(f"schema '{path}' must be a JSON object")
    return cast(dict[str, Any], loaded)


def check_files(
    files: list[str],
    mappings: tuple[SchemaMapping, ...] = SCHEMA_MAPPINGS,
    schema_dir: Path = SCHEMA_DIR,
) -> list[Finding]:
    schemas: dict[str, dict[str, Any]] = {}
    findings: list[Finding] = []
    for name in files:
        path = Path(name)
        if not path.is_file():
            continue
        data, syntax_finding = check_syntax(name, path.read_text(encoding="utf-8"))
        if syntax_finding is not None:
            findings.append(syntax_finding)
            continue
        for mapping in mappings:
            if not fnmatch.fnmatch(name, mapping.pattern):
                continue
            if any(fnmatch.fnmatch(name, excluded) for excluded in mapping.excludes):
                continue
            if mapping.schema_path not in schemas:
                schemas[mapping.schema_path] = _load_schema(schema_dir, mapping.schema_path)
            findings.extend(check_schema(name, data, schemas[mapping.schema_path]))
    return findings


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CFG-001/CFG-002 config check")
    parser.add_argument("files", nargs="*")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    return report(check_files(cast(list[str], args.files)))


if __name__ == "__main__":
    raise SystemExit(main())
