from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import jsonschema

CHECKER_DIR = Path(__file__).resolve().parent
SCHEMA_DIR = CHECKER_DIR / "schemas"
TARGET_SUFFIX = ".target.schema.json"
PARAMS_SUFFIX = ".params.schema.json"

_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


class CheckerRegistryError(Exception):
    """The generic checker schema directory or one of its pairs is missing or invalid."""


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


def _pairs(base: Path, suffix: str) -> dict[str, Path]:
    return {path.name.removesuffix(suffix): path for path in base.glob(f"*{suffix}")}


def load_checkers(schema_dir: Path | None = None) -> tuple[CheckerSpec, ...]:
    base = SCHEMA_DIR if schema_dir is None else schema_dir
    if not base.is_dir():
        raise CheckerRegistryError(f"checker schema directory '{base}' is missing")
    targets = _pairs(base, TARGET_SUFFIX)
    params = _pairs(base, PARAMS_SUFFIX)
    if targets.keys() != params.keys():
        missing_params = sorted(targets.keys() - params.keys())
        missing_targets = sorted(params.keys() - targets.keys())
        details: list[str] = []
        if missing_params:
            details.append("missing params schema for " + ", ".join(missing_params))
        if missing_targets:
            details.append("missing target schema for " + ", ".join(missing_targets))
        raise CheckerRegistryError("checker schema pairs are incomplete: " + "; ".join(details))
    checkers: list[CheckerSpec] = []
    for name in sorted(targets):
        if not _NAME_PATTERN.fullmatch(name):
            raise CheckerRegistryError(
                f"checker schema pair '{name}' has an invalid name; use lowercase snake_case"
            )
        checkers.append(
            CheckerSpec(
                name=name,
                target_schema=_load_schema(targets[name]),
                params_schema=_load_schema(params[name]),
            )
        )
    return tuple(checkers)
