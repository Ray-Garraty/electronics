from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

_VIA_DRILL_MM = 0.4
_TEMPLATE_PATH = Path(__file__).with_name("board_project.template.json")


def _round(value: float) -> float:
    return round(value, 6)


def _mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return cast(dict[str, Any], value)


def _default_netclass(document: dict[str, Any]) -> dict[str, Any]:
    net_settings = _mapping(document.get("net_settings"), "net_settings")
    classes = net_settings.get("classes")
    if not isinstance(classes, list):
        raise ValueError("net_settings.classes must be a list")
    for entry in cast(list[object], classes):
        record = _mapping(entry, "net_settings.classes entry")
        if record.get("name") == "Default":
            return record
    raise ValueError("net_settings.classes has no Default netclass")


def render_project(
    *,
    min_clearance_mm: float,
    min_track_width_mm: float,
    min_annular_ring_mm: float,
) -> str:
    raw = cast(object, json.loads(_TEMPLATE_PATH.read_text(encoding="utf-8")))
    document = _mapping(raw, "board project template")
    board = _mapping(document.get("board"), "board")
    settings = _mapping(board.get("design_settings"), "board.design_settings")
    rules = _mapping(settings.get("rules"), "board.design_settings.rules")
    via_drill = _VIA_DRILL_MM
    via_diameter = _round(via_drill + 2.0 * min_annular_ring_mm)
    rules["min_clearance"] = _round(min_clearance_mm)
    rules["min_track_width"] = _round(min_track_width_mm)
    rules["min_via_annular_width"] = _round(min_annular_ring_mm)
    netclass = _default_netclass(document)
    netclass["clearance"] = _round(min_clearance_mm)
    netclass["track_width"] = _round(min_track_width_mm)
    netclass["via_diameter"] = via_diameter
    netclass["via_drill"] = via_drill
    return json.dumps(document, indent=2, sort_keys=True) + "\n"
