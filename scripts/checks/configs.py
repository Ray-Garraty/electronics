from __future__ import annotations

import argparse
import fnmatch
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import jsonschema
import yaml

from scripts.checks.findings import Finding, report

RULE_SYNTAX = "CFG-001"
RULE_SCHEMA = "CFG-002"


@dataclass(frozen=True)
class SchemaMapping:
    pattern: str
    schema_path: str
    excludes: tuple[str, ...] = ()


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


def load_registry(path: Path) -> list[SchemaMapping]:
    if not path.is_file():
        return []
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    entries = raw.get("mapping", [])
    if not isinstance(entries, list):
        return []
    mappings: list[SchemaMapping] = []
    for entry in cast(list[object], entries):
        if not isinstance(entry, dict):
            continue
        record = cast(dict[str, object], entry)
        pattern = record.get("pattern")
        schema_path = record.get("schema")
        if not isinstance(pattern, str) or not isinstance(schema_path, str):
            continue
        raw_exclude = record.get("exclude", [])
        excludes: tuple[str, ...] = ()
        if isinstance(raw_exclude, str):
            excludes = (raw_exclude,)
        elif isinstance(raw_exclude, list):
            excludes = tuple(
                item for item in cast(list[object], raw_exclude) if isinstance(item, str) and item
            )
        mappings.append(SchemaMapping(pattern, schema_path, excludes))
    return mappings


def check_files(files: list[str], registry_path: Path) -> list[Finding]:
    mappings = load_registry(registry_path)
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
            schema_file = registry_path.parent / mapping.schema_path
            if mapping.schema_path not in schemas:
                loaded = cast(object, json.loads(schema_file.read_text(encoding="utf-8")))
                if not isinstance(loaded, dict):
                    continue
                schemas[mapping.schema_path] = cast(dict[str, Any], loaded)
            findings.extend(check_schema(name, data, schemas[mapping.schema_path]))
    return findings


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CFG-001/CFG-002 config check")
    parser.add_argument("--registry", default="harness/schemas/registry.toml")
    parser.add_argument("files", nargs="*")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    registry_path = Path(cast(str, args.registry))
    return report(check_files(cast(list[str], args.files), registry_path))


if __name__ == "__main__":
    raise SystemExit(main())
