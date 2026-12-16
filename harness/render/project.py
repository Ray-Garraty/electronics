from __future__ import annotations

import json

_VIA_DRILL_MM = 0.4


def _round(value: float) -> float:
    return round(value, 6)


def render_project(
    *,
    min_clearance_mm: float,
    min_track_width_mm: float,
    min_annular_ring_mm: float,
) -> str:
    via_drill = _VIA_DRILL_MM
    via_diameter = _round(via_drill + 2.0 * min_annular_ring_mm)
    document = {
        "board": {
            "design_settings": {
                "rules": {
                    "min_clearance": _round(min_clearance_mm),
                    "min_track_width": _round(min_track_width_mm),
                    "min_via_annular_width": _round(min_annular_ring_mm),
                }
            }
        },
        "meta": {"filename": "board.kicad_pro", "version": 3},
        "net_settings": {
            "classes": [
                {
                    "clearance": _round(min_clearance_mm),
                    "name": "Default",
                    "track_width": _round(min_track_width_mm),
                    "via_diameter": via_diameter,
                    "via_drill": via_drill,
                }
            ],
            "meta": {"version": 3},
        },
    }
    return json.dumps(document, indent=2, sort_keys=True) + "\n"
