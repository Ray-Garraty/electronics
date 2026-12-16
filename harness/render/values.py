"""Value formatting for the readable schematic renderer.

The single source of truth is ``lib/components/visual_rules.yaml``; this module
only applies the named format. Unknown values pass through unchanged.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import cast

import yaml

VISUAL_RULES_PATH = Path(__file__).resolve().parents[2] / "lib" / "components" / "visual_rules.yaml"

_RESISTANCE_PREFIX = re.compile(r"^(\d+)([kKmMrR])(\d+)$")
_RESISTANCE_SUFFIX = re.compile(r"^(\d+(?:\.\d+)?)([kKmMrR])$")
_CAPACITANCE_PREFIX = re.compile(r"^(\d+)([pnumµ])(\d+)$")
_CAPACITANCE_SUFFIX = re.compile(r"^(\d+(?:\.\d+)?)([pnumµ])(?:F)?$")

_UNIT_SUFFIX = {"p": "pF", "n": "nF", "u": "uF", "µ": "uF", "m": "mF"}


@lru_cache(maxsize=1)
def visual_rules() -> dict[str, object]:
    """Load ``lib/components/visual_rules.yaml`` once; a read error yields no rules."""
    try:
        with VISUAL_RULES_PATH.open(encoding="utf-8") as stream:
            data = yaml.safe_load(stream)
    except (OSError, yaml.YAMLError):
        return {}
    return cast(dict[str, object], data) if isinstance(data, dict) else {}


def format_value(raw: str, kind: str) -> str:
    """Format a component value using the SSOT rule for ``kind``.

    ``kind`` is ``resistance`` or ``capacitance`` (or the visual-rules key). Any
    other kind, or a value that does not match the expected shape, is returned
    unchanged.
    """
    value = raw.strip()
    if not value:
        return raw
    formats = visual_rules().get("value_format")
    rule = cast(dict[str, object], formats).get(kind) if isinstance(formats, dict) else None
    if rule == "plain_prefix":
        return _plain_prefix(value)
    if rule == "unit_suffix":
        return _unit_suffix(value)
    return raw


def _plain_prefix(value: str) -> str:
    match = _RESISTANCE_PREFIX.match(value)
    if match is not None:
        whole, suffix, fraction = match.groups()
        return f"{whole}.{fraction}{suffix}"
    if _RESISTANCE_SUFFIX.match(value) or value.endswith(("R", "r")):
        return value
    return value


def _unit_suffix(value: str) -> str:
    match = _CAPACITANCE_PREFIX.match(value)
    if match is not None:
        whole, suffix, fraction = match.groups()
        return f"{whole}.{fraction} {_UNIT_SUFFIX[suffix.lower()]}"
    match = _CAPACITANCE_SUFFIX.match(value)
    if match is not None:
        number, suffix = match.groups()
        return f"{number} {_UNIT_SUFFIX[suffix.lower()]}"
    return value


@lru_cache(maxsize=1)
def ground_glyphs() -> dict[str, str]:
    """Map ground net name -> glyph name from the visual-rules SSOT."""
    rules = visual_rules().get("ground_glyphs")
    if not isinstance(rules, dict):
        return {}
    mapping = cast(dict[str, object], rules)
    return {str(net): str(glyph) for net, glyph in mapping.items()}


__all__ = ["format_value", "ground_glyphs", "visual_rules"]
