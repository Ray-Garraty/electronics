from __future__ import annotations

from scripts.postprocessing.gcode_soft_plunge import soft_plunge

RAW = (
    "G21\n"
    "G90\n"
    "G00 Z3.00000 ( retract )\n"
    "G00 X1.00000 Y1.00000\n"
    "G01 F80.00000\n"
    "G01 Z-0.06000\n"
    "G01 F200.00000\n"
    "G01 X2.00000 Y1.00000\n"
    "G00 Z3.00000 ( retract )\n"
    "M2\n"
)


def test_splits_negative_plunge() -> None:
    out = soft_plunge(RAW)
    assert "G01 Z1.00000" in out
    assert "G01 F50.00000" in out
    assert out.count("G01 Z-0.06000") == 1
    assert "G01 F80.00000" in out


def test_orders_fast_approach_then_slow_entry() -> None:
    out = soft_plunge(RAW)
    assert out.index("Z1.00000") < out.index("F50.00000") < out.index("Z-0.06000")


def test_ignores_positive_z_moves() -> None:
    assert soft_plunge("G00 Z3.00000\nM2\n") == "G00 Z3.00000\nM2\n"
