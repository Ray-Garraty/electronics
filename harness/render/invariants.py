from __future__ import annotations

from collections.abc import Mapping
from typing import cast

import yaml

RENDERED_FILENAME = "invariants.md"


def _mapping(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a mapping")
    return cast(dict[str, object], value)


def _invariants(document: Mapping[str, object]) -> list[dict[str, object]]:
    raw = document.get("invariants")
    if not isinstance(raw, list):
        raise ValueError("invariants must be a list")
    return [cast(dict[str, object], item) for item in cast(list[object], raw)]


def _text(record: Mapping[str, object], key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    return value


def _details(invariant: Mapping[str, object]) -> str:
    payload = {
        "target": _mapping(invariant.get("target"), "target"),
        "params": _mapping(invariant.get("params"), "params"),
    }
    return yaml.safe_dump(payload, sort_keys=True, default_flow_style=False).rstrip()


def render_markdown(document: Mapping[str, object]) -> str:
    version = document.get("schema_version")
    invariants = _invariants(document)
    lines = [
        "# Architectural Invariants",
        "",
        "Generated from `spec/invariants.yaml` by `pcb invariants render`. Do not edit.",
        "",
        f"Schema version: {version}",
        f"Invariants: {len(invariants)}",
        "",
    ]
    for invariant in invariants:
        lines.extend(
            [
                f"## {_text(invariant, 'id')}",
                "",
                f"- **TS clause:** {_text(invariant, 'ts_clause')}",
                f"- **Phase:** {_text(invariant, 'phase')}",
                f"- **Check:** `{_text(invariant, 'check')}`",
                f"- **Statement:** {_text(invariant, 'statement')}",
                "",
                "```yaml",
                _details(invariant),
                "```",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"
