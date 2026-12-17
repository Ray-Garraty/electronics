"""Value formatting for the readable schematic renderer.

The single source of truth is ``lib/components/visual_rules.yaml``; this module
only applies the named format. Unknown values pass through unchanged.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import cast

from harness.common.visual_rules import load_visual_rules

_RESISTANCE_PREFIX = re.compile(r"^(\d+)([kKmMrR])(\d+)$")
_RESISTANCE_SUFFIX = re.compile(r"^(\d+(?:\.\d+)?)\s*([kKmMrR])(?:\s*(?:ohms?|Ω))?$", re.IGNORECASE)
_CAPACITANCE_PREFIX = re.compile(r"^(\d+)([pnumµ])(\d+)$")
_CAPACITANCE_SUFFIX = re.compile(r"^(\d+(?:\.\d+)?)([pnumµ])(?:F)?$")

_UNIT_SUFFIX = {"p": "pF", "n": "nF", "u": "uF", "µ": "uF", "m": "mF"}


def visual_rules() -> dict[str, object]:
    """Return the shared visual-rules table loaded once from its SSOT."""
    return load_visual_rules()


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
    match = _RESISTANCE_SUFFIX.match(value)
    if match is not None:
        number, suffix = match.groups()
        prefix = "k" if suffix.lower() == "k" else suffix
        return f"{number}{prefix}"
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
