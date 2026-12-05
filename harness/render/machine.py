from __future__ import annotations


def _mm(value: float) -> str:
    return f"{value:.6f}mm"


def render_rules(
    *,
    min_clearance_mm: float,
    min_width_mm: float,
    min_annular_ring_mm: float,
) -> str:
    return (
        "(version 1)\n"
        "\n"
        '(rule "machine_min_clearance"\n'
        f"  (constraint clearance (min {_mm(min_clearance_mm)}))\n"
        ")\n"
        "\n"
        '(rule "machine_min_track_width"\n'
        f"  (constraint track_width (min {_mm(min_width_mm)}))\n"
        ")\n"
        "\n"
        '(rule "machine_min_annular_width"\n'
        f"  (constraint annular_width (min {_mm(min_annular_ring_mm)}))\n"
        ")\n"
    )
