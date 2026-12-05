from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import jsonschema

CHECKER_DIR = Path(__file__).resolve().parent
REGISTRY_FILENAME = "registry.toml"
SCHEMA_DIR = CHECKER_DIR / "schemas"

_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


class CheckerRegistryError(Exception):
    """The generic checker registry or one of its schemas is missing or invalid."""


@dataclass(frozen=True)
class CheckerSpec:
    name: str
    target_schema: dict[str, Any]
    params_schema: dict[str, Any]


def _load_schema(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise CheckerRegistryError(
            f"checker schema '{path}' is missing; restore the committed schema"
        )
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise CheckerRegistryError(f"checker schema '{path}' cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise CheckerRegistryError(f"checker schema '{path}' must be a JSON object")
    schema = cast(dict[str, Any], raw)
    try:
        jsonschema.Draft202012Validator.check_schema(schema)
    except jsonschema.SchemaError as exc:
        raise CheckerRegistryError(f"checker schema '{path}' is invalid: {exc.message}") from exc
    return schema


def load_checkers(registry_path: Path | None = None) -> tuple[CheckerSpec, ...]:
    source = CHECKER_DIR / REGISTRY_FILENAME if registry_path is None else registry_path
    if not source.is_file():
        raise CheckerRegistryError(
            f"checker registry '{source}' is missing; restore the committed registry"
        )
    try:
        raw = cast(object, tomllib.loads(source.read_text(encoding="utf-8")))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise CheckerRegistryError(f"checker registry '{source}' cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise CheckerRegistryError(f"checker registry '{source}' must be a table")
    entries = cast(dict[str, object], raw).get("check")
    if not isinstance(entries, list):
        raise CheckerRegistryError(f"checker registry '{source}' must define [[check]] entries")
    base = source.parent
    checkers: list[CheckerSpec] = []
    seen: set[str] = set()
    for index, entry in enumerate(cast(list[object], entries)):
        if not isinstance(entry, dict):
            raise CheckerRegistryError(f"checker registry entry [{index}] must be a table")
        record = cast(dict[str, object], entry)
        name = record.get("name")
        target = record.get("target_schema")
        params = record.get("params_schema")
        if not isinstance(name, str) or not _NAME_PATTERN.fullmatch(name):
            raise CheckerRegistryError(
                f"checker registry entry [{index}] has an invalid name; use lowercase snake_case"
            )
        if name in seen:
            raise CheckerRegistryError(f"checker registry repeats checker '{name}'")
        seen.add(name)
        if not isinstance(target, str) or not isinstance(params, str):
            raise CheckerRegistryError(f"checker '{name}' must name its target and params schemas")
        checkers.append(
            CheckerSpec(
                name=name,
                target_schema=_load_schema(base / target),
                params_schema=_load_schema(base / params),
            )
        )
    return tuple(checkers)
