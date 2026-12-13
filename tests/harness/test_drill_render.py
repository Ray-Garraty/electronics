from __future__ import annotations

from pathlib import Path

import pytest

from harness.gates.gcode import GcodeExpectation, GcodeLimits, lint_gcode, load_dialect
from harness.render.drill import DrillRenderError, render_safe_drill

REPO_ROOT = Path(__file__).parents[2]
DIALECT = load_dialect(REPO_ROOT, "grbl_1_1")

LIMITS = GcodeLimits(
    max_z_cut_mm=-1.6,
    z_safe_mm=3.0,
    z_change_mm=25.0,
    max_feed_xy_mm_min=350.0,
    max_feed_z_mm_min=200.0,
    max_spindle_rpm=12000,
)

DRILL = GcodeExpectation(
    kind="drill",
    depth_mm=-1.6,
    drill_diameters_mm=(0.4, 1.8),
)

SOURCE = (
    "( pcb2gcode 3.3.0 )\n"
    "( Software-independent Gcode )\n"
    "\n"
    "( This file uses 2 drill bit sizes. )\n"
    "( Bit sizes: [0.4mm] [1.8mm] )\n"
    "\n"
    "G94       (Millimeters per minute feed rate.)\n"
    "G21       (Units == Millimeters.)\n"
    "G90       (Absolute coordinates.)\n"
    "G00 S12000     (RPM spindle speed.)\n"
    "\n"
    "G00 Z25.00000 (Retract)\n"
    "T1\n"
    "M5      (Spindle stop.)\n"
    "G04 P1.00000\n"
    "(MSG, Change tool bit to drill size 0.4mm)\n"
    "M0      (Temporary machine stop.)\n"
    "M3      (Spindle on clockwise.)\n"
    "G0 Z3.00000\n"
    "G04 P1.00000\n"
    "\n"
    "G1 F50.00000\n"
    "G0 X10.00000 Y10.00000\n"
    "G1 Z-1.60000\n"
    "G1 Z3.00000\n"
    "G0 X20.00000 Y10.00000\n"
    "G1 Z-1.60000\n"
    "G1 Z3.00000\n"
    "\n"
    "G00 Z25.00000 (Retract)\n"
    "T2\n"
    "M5      (Spindle stop.)\n"
    "G04 P1.00000\n"
    "(MSG, Change tool bit to drill size 1.8mm)\n"
    "M0      (Temporary machine stop.)\n"
    "M3      (Spindle on clockwise.)\n"
    "G0 Z3.00000\n"
    "G04 P1.00000\n"
    "\n"
    "G1 F50.00000\n"
    "G0 X5.00000 Y5.00000\n"
    "G1 Z-1.60000\n"
    "G1 Z3.00000\n"
    "\n"
    "G00 Z25.000 ( All done -- retract )\n"
    "\n"
    "M5      (Spindle off.)\n"
    "G04 P1.000000\n"
    "M9      (Coolant off.)\n"
    "M2      (Program end.)\n"
)


def _render() -> str:
    return render_safe_drill(
        SOURCE,
        z_safe_mm=LIMITS.z_safe_mm,
        z_change_mm=LIMITS.z_change_mm,
        feed_mm_min=50.0,
    )


def test_reorders_tools_largest_first() -> None:
    text = _render()
    assert text.index("drill size 1.8mm") < text.index("drill size 0.4mm")


def test_each_tool_has_install_and_probe_pauses() -> None:
    text = _render()
    assert text.count("M0      (Temporary machine stop.)") == 4
    assert text.count("Change tool bit to drill size") == 2
    assert text.count("Z-probe: touch off on copper, set Z0") == 2


def test_probe_precedes_safe_retract_and_drill() -> None:
    text = _render()
    probe = text.index("Z-probe: touch off on copper, set Z0")
    retract = text.index("G0 Z3.00000", probe)
    first_cut = text.index("G1 Z-1.60000", retract)
    assert probe < retract < first_cut


def test_moves_to_work_xy_before_probe() -> None:
    text = _render()
    tool = text.index("drill size 1.8mm")
    move = text.index("G0 X5.00000 Y5.00000", tool)
    probe = text.index("Z-probe: touch off on copper, set Z0", move)
    assert text.index("M0      (Temporary machine stop.)", tool) < move < probe


def test_peck_retracts_between_steps() -> None:
    text = _render()
    for level in ("-0.40000", "-0.80000", "-1.20000", "-1.60000"):
        assert f"G1 Z{level}" in text
    assert text.count("G0 Z3.00000") > 0


def test_output_passes_gcode_lint() -> None:
    result = lint_gcode(_render(), LIMITS, DRILL, DIALECT)
    assert result.min_z_mm == pytest.approx(-1.6)
    assert result.tool_diameters_mm == (0.4, 1.8)


def test_missing_diameter_is_rejected() -> None:
    broken = SOURCE.replace("(MSG, Change tool bit to drill size 0.4mm)\n", "")
    with pytest.raises(DrillRenderError, match="diameter"):
        render_safe_drill(
            broken,
            z_safe_mm=LIMITS.z_safe_mm,
            z_change_mm=LIMITS.z_change_mm,
            feed_mm_min=50.0,
        )


def test_file_without_tools_is_returned_unchanged() -> None:
    text = "( no drills )\nG21\nG90\nM2\n"
    assert (
        render_safe_drill(
            text,
            z_safe_mm=LIMITS.z_safe_mm,
            z_change_mm=LIMITS.z_change_mm,
            feed_mm_min=50.0,
        )
        == text
    )
