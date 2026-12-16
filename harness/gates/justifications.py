"""Validated design/justifications.yaml loader shared by G3 and G5."""

from __future__ import annotations

import re
from pathlib import Path
from typing import cast

import yaml

JUSTIFICATIONS_PATH = Path("design") / "justifications.yaml"
GATE_SECTIONS = {"G3": "erc", "G5": "drc"}
SECTIONS = frozenset(GATE_SECTIONS.values())

_TYPE = re.compile(r"^[a-z][a-z0-9_]*$")


class JustificationsError(Exception):
    """design/justifications.yaml is missing a section or malformed."""


def _validate_section(section: str, value: object) -> None:
    if not isinstance(value, dict):
        raise JustificationsError(
            f"design/justifications.yaml: '{section}' must be a mapping of type to reason"
        )
    for kind, reason in cast(dict[object, object], value).items():
        if not isinstance(kind, str) or not _TYPE.match(kind):
            raise JustificationsError(
                f"design/justifications.yaml: '{section}' has invalid warning type {kind!r}"
            )
        if not isinstance(reason, str) or not reason.strip():
            raise JustificationsError(
                f"design/justifications.yaml: '{section}.{kind}' needs a non-empty reason"
            )


def _document(board_root: Path) -> dict[str, object]:
    path = board_root / JUSTIFICATIONS_PATH
    if not path.is_file():
        return {}
    try:
        raw = cast(object, yaml.safe_load(path.read_text(encoding="utf-8")))
    except yaml.YAMLError as exc:
        raise JustificationsError(f"design/justifications.yaml is not valid YAML: {exc}") from exc
    except OSError as exc:
        raise JustificationsError(f"design/justifications.yaml cannot be read: {exc}") from exc
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise JustificationsError("design/justifications.yaml must be a mapping")
    document = cast(dict[str, object], raw)
    unknown = sorted(set(document) - SECTIONS)
    if unknown:
        raise JustificationsError(
            "design/justifications.yaml has unknown section(s) "
            f"{', '.join(unknown)}; allowed: {', '.join(sorted(SECTIONS))}"
        )
    for section, value in document.items():
        _validate_section(section, value)
    return document


def for_gate(board_root: Path, gate: str) -> dict[str, str]:
    section = GATE_SECTIONS.get(gate)
    if section is None:
        raise JustificationsError(f"no justification section is defined for gate {gate!r}")
    document = _document(board_root)
    values = cast(dict[str, object], document.get(section, {}))
    return {kind: cast(str, reason).strip() for kind, reason in values.items()}


__all__ = [
    "GATE_SECTIONS",
    "JUSTIFICATIONS_PATH",
    "JustificationsError",
    "for_gate",
]
