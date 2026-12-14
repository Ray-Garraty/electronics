from __future__ import annotations

from pathlib import Path

import pytest

from harness.gates.gcode import GcodeExpectation, GcodeLimits, lint_gcode, load_dialect
from harness.render.drill import DrillRenderError, render_drill_files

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


def _render(**overrides: object) -> tuple:
    return render_drill_files(
        SOURCE,
        z_safe_mm=LIMITS.z_safe_mm,
        z_change_mm=LIMITS.z_change_mm,
        feed_mm_min=50.0,
        max_peck_mm=0.5,
        **overrides,
    )


def test_splits_one_program_per_diameter() -> None:
    programs = _render()
    assert [program.diameter_mm for program in programs] == [1.8, 0.4]
    assert [program.token for program in programs] == ["1p8", "0p4"]


def test_each_program_declares_only_its_diameter() -> None:
    programs = _render()
    assert "( Bit sizes: [1.8mm] )" in programs[0].text
    assert "( Bit sizes: [0.4mm] )" in programs[1].text
    assert "0.4mm" not in programs[0].text
    assert "1.8mm" not in programs[1].text


def test_programs_have_no_in_file_pauses() -> None:
    for program in _render():
        assert "M0" not in program.text
        assert "Z-probe" not in program.text
        assert "M2      (Program end.)" in program.text


def test_program_retracts_to_safe_z_before_holes() -> None:
    program = _render()[0]
    retract = program.text.index("Retract to safe Z")
    first_hole = program.text.index("G0 X5.00000 Y5.00000")
    assert retract < first_hole


def test_peck_caps_thick_drill() -> None:
    small, large = _render()[1], _render()[0]
    for level in ("-0.40000", "-0.80000", "-1.20000", "-1.60000"):
        assert f"G1 Z{level}" in small.text
    assert "G1 Z-1.60000" in large.text
    for level in ("-0.50000", "-1.00000", "-1.50000"):
        assert f"G1 Z{level}" in large.text
    assert "G1 Z-1.60000\n" in large.text


def test_registration_diameter_uses_deep_depth() -> None:
    programs = _render(
        registration_drill_diameters_mm=(1.8,),
        registration_depth_mm=-6.5,
    )
    large, small = programs[0], programs[1]
    assert large.depth_mm == pytest.approx(-6.5)
    assert small.depth_mm == pytest.approx(-1.6)
    assert "G1 Z-6.50000" in large.text
    assert "G1 Z-6.50000" not in small.text
    for level in ("-0.50000", "-1.00000", "-6.00000"):
        assert f"G1 Z{level}" in large.text
    deep_limits = GcodeLimits(
        max_z_cut_mm=-6.5,
        z_safe_mm=LIMITS.z_safe_mm,
        z_change_mm=LIMITS.z_change_mm,
        max_feed_xy_mm_min=LIMITS.max_feed_xy_mm_min,
        max_feed_z_mm_min=LIMITS.max_feed_z_mm_min,
        max_spindle_rpm=LIMITS.max_spindle_rpm,
    )
    deep_expected = GcodeExpectation(
        kind="drill",
        depth_mm=-6.5,
        drill_diameters_mm=(0.4, 1.8),
        max_stepdown_mm=0.5,
    )
    assert lint_gcode(large.text, deep_limits, deep_expected, DIALECT).min_z_mm == pytest.approx(
        -6.5
    )


def test_each_program_passes_gcode_lint() -> None:
    for program in _render():
        result = lint_gcode(program.text, LIMITS, DRILL, DIALECT)
        assert result.min_z_mm == pytest.approx(-1.6)


def test_missing_diameter_is_rejected() -> None:
    broken = SOURCE.replace("(MSG, Change tool bit to drill size 0.4mm)\n", "")
    with pytest.raises(DrillRenderError, match="diameter"):
        render_drill_files(
            broken,
            z_safe_mm=LIMITS.z_safe_mm,
            z_change_mm=LIMITS.z_change_mm,
            feed_mm_min=50.0,
            max_peck_mm=0.5,
        )


def test_registration_diameter_requires_depth() -> None:
    with pytest.raises(DrillRenderError, match="registration"):
        render_drill_files(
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
        render_drill_files(
            text,
            z_safe_mm=LIMITS.z_safe_mm,
            z_change_mm=LIMITS.z_change_mm,
            feed_mm_min=50.0,
            max_peck_mm=0.5,
        )
        == ()
    )
