from __future__ import annotations

from pathlib import Path

import pytest

from harness.common.gcode_contract import drill_change_message
from harness.gates.gcode import GcodeError, GcodeExpectation, GcodeLimits, lint_gcode, load_dialect
from harness.render.drill import DrillRenderError, render_drill_program

REPO_ROOT = Path(__file__).parents[2]
DIALECT = load_dialect(REPO_ROOT, "grbl_1_1")

LIMITS = GcodeLimits(
    max_z_cut_mm=-1.6,
    z_safe_mm=3.0,
    z_change_mm=25.0,
    max_feed_xy_mm_min=200.0,
    max_feed_z_mm_min=200.0,
    max_spindle_rpm=12000,
)

MIXED_DRILL = GcodeExpectation(
    kind="drill",
    depth_mm=-1.6,
    drill_diameters_mm=(0.4, 1.8),
    max_stepdown_mm=0.5,
    drill_depths_mm=((1.8, -1.6), (0.4, -1.6)),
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


def _render(**overrides: object):
    return render_drill_program(
        SOURCE,
        z_safe_mm=LIMITS.z_safe_mm,
        z_change_mm=LIMITS.z_change_mm,
        feed_mm_min=50.0,
        max_peck_mm=0.5,
        **overrides,
    )


def test_renders_one_program_with_all_diameters_largest_first() -> None:
    program = _render()
    assert program is not None
    assert [tool.diameter_mm for tool in program.tools] == [1.8, 0.4]
    assert [tool.hole_count for tool in program.tools] == [1, 2]
    assert "( This file uses 2 drill bit sizes. )" in program.text
    assert "( Bit sizes: [1.8mm] [0.4mm] )" in program.text
    assert program.text.count("M2      (Program end.)") == 1


def test_one_pause_and_prompt_before_each_drill_bit() -> None:
    program = _render()
    assert program is not None
    text = program.text
    assert text.count("M0      (Temporary machine stop.)") == 2
    large = drill_change_message(1.8)
    small = drill_change_message(0.4)
    assert f"(MSG, {large})" in text
    assert f"(MSG, {small})" in text
    assert text.index(large) < text.index("G0 X5.00000 Y5.00000")
    assert text.index(small) < text.index("G0 X10.00000 Y10.00000")
    assert text.index("(MSG, ", text.index(large) + 1) == text.index(f"(MSG, {small})")


def test_first_tool_pauses_before_any_motion() -> None:
    program = _render()
    assert program is not None
    first_motion = program.text.index("G00 Z3.00000")
    first_pause = program.text.index("M0")
    assert first_pause < first_motion


def test_program_retracts_to_safe_z_before_holes() -> None:
    program = _render()
    assert program is not None
    retract = program.text.index("Retract to safe Z")
    first_hole = program.text.index("G0 X5.00000 Y5.00000")
    assert retract < first_hole


def test_peck_caps_thick_drill() -> None:
    program = _render()
    assert program is not None
    for level in ("-0.40000", "-0.80000", "-1.20000", "-1.60000"):
        assert f"G1 Z{level}" in program.text
    for level in ("-0.50000", "-1.00000", "-1.50000"):
        assert f"G1 Z{level}" in program.text
    assert program.text.count("G1 Z-1.60000") == 3


def test_registration_diameter_uses_deep_depth_only_for_its_tool() -> None:
    program = _render(
        registration_drill_diameters_mm=(1.8,),
        registration_depth_mm=-6.5,
    )
    assert program is not None
    large, small = program.tools
    assert large.depth_mm == pytest.approx(-6.5)
    assert small.depth_mm == pytest.approx(-1.6)
    assert "G1 Z-6.50000" in program.text
    for level in ("-0.50000", "-1.00000", "-6.00000"):
        assert f"G1 Z{level}" in program.text
    deep_limits = GcodeLimits(
        max_z_cut_mm=-6.5,
        z_safe_mm=LIMITS.z_safe_mm,
        z_change_mm=LIMITS.z_change_mm,
        max_feed_xy_mm_min=LIMITS.max_feed_xy_mm_min,
        max_feed_z_mm_min=LIMITS.max_feed_z_mm_min,
        max_spindle_rpm=LIMITS.max_spindle_rpm,
    )
    expected = GcodeExpectation(
        kind="drill",
        depth_mm=-6.5,
        drill_diameters_mm=(0.4, 1.8),
        max_stepdown_mm=0.5,
        drill_depths_mm=((1.8, -6.5), (0.4, -1.6)),
    )
    assert lint_gcode(program.text, deep_limits, expected, DIALECT).min_z_mm == pytest.approx(-6.5)


def test_program_passes_mixed_depth_gcode_lint() -> None:
    program = _render()
    assert program is not None
    result = lint_gcode(program.text, LIMITS, MIXED_DRILL, DIALECT)
    assert result.min_z_mm == pytest.approx(-1.6)
    assert result.tool_diameters_mm == (1.8, 0.4)


def test_linter_rejects_a_shallow_tool_descending_past_its_depth() -> None:
    program = _render(
        registration_drill_diameters_mm=(1.8,),
        registration_depth_mm=-6.5,
    )
    assert program is not None
    small_start = program.text.index(drill_change_message(0.4))
    broken = program.text[:small_start] + program.text[small_start:].replace(
        "G1 Z-1.60000", "G1 Z-6.50000", 1
    )
    deep_limits = GcodeLimits(
        max_z_cut_mm=-6.5,
        z_safe_mm=LIMITS.z_safe_mm,
        z_change_mm=LIMITS.z_change_mm,
        max_feed_xy_mm_min=LIMITS.max_feed_xy_mm_min,
        max_feed_z_mm_min=LIMITS.max_feed_z_mm_min,
        max_spindle_rpm=LIMITS.max_spindle_rpm,
    )
    expected = GcodeExpectation(
        kind="drill",
        depth_mm=-6.5,
        drill_diameters_mm=(0.4, 1.8),
        max_stepdown_mm=0.5,
        drill_depths_mm=((1.8, -6.5), (0.4, -1.6)),
    )
    with pytest.raises(GcodeError, match=r"4 mm|0\.4 mm.*below"):
        lint_gcode(broken, deep_limits, expected, DIALECT)


def test_missing_diameter_is_rejected() -> None:
    broken = SOURCE.replace("(MSG, Change tool bit to drill size 0.4mm)\n", "")
    with pytest.raises(DrillRenderError, match="diameter"):
        render_drill_program(
            broken,
            z_safe_mm=LIMITS.z_safe_mm,
            z_change_mm=LIMITS.z_change_mm,
            feed_mm_min=50.0,
            max_peck_mm=0.5,
        )


def test_registration_diameter_requires_depth() -> None:
    with pytest.raises(DrillRenderError, match="registration"):
        render_drill_program(
            SOURCE,
            z_safe_mm=LIMITS.z_safe_mm,
            z_change_mm=LIMITS.z_change_mm,
            feed_mm_min=50.0,
            max_peck_mm=0.5,
            registration_drill_diameters_mm=(1.8,),
        )


def test_file_without_tools_returns_nothing() -> None:
    text = "( no drills )\nG21\nG90\nM2\n"
    assert (
        render_drill_program(
            text,
            z_safe_mm=LIMITS.z_safe_mm,
            z_change_mm=LIMITS.z_change_mm,
            feed_mm_min=50.0,
            max_peck_mm=0.5,
        )
        is None
    )
